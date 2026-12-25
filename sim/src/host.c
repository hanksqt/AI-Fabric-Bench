/* GPU hosts: transfers, Go-Back-N, DCQCN end points and receiver-driven admission.
 * The rules are those of afb/transport and afb/dcqcn (spec Sections 3.9 and 3.10). */
#include "afbsim.h"

/* Control packets leave after the host's software latency, on the path the QP uses. */
static void send_control(Sim *s, Qp *q, PacketType type, int64_t value, int size, bool back) {
    Packet *k = packet_new(s, type, q, value, size, back);
    at(s, s->now + s->host_latency_ps, EV_CONTROL, back ? q->rpath[0] : q->path[0], 0, k);
}

/* Requester */

static bool sendable(const Qp *q) {
    return q->next_psn < q->end_psn && q->next_psn - q->acked_psn < WINDOW &&
           q->next_psn < q->psn_limit;
}

static Packet *raw_next(Sim *s, Port *p, Qp *q) {
    if (s->now >= q->raw_start) return packet_new(s, PK_DATA, q, 0, FRAME, false);
    port_kick_at(s, p, q->raw_start);
    return NULL;
}

static void watch_timeout(Sim *s, Qp *q) {
    if (q->rto_pending || q->acked_psn >= q->next_psn) return;
    q->rto_pending = true;
    at(s, q->last_progress + s->rto_ps, EV_RTO, q, 0, NULL);
}

void host_rto(Sim *s, Qp *q) {
    q->rto_pending = false;
    if (q->acked_psn < q->next_psn && s->now - q->last_progress >= s->rto_ps) {
        q->rto_events++;
        q->retx_packets += q->next_psn - q->acked_psn;
        q->next_psn = q->acked_psn;
        q->last_progress = s->now;
        port_send(s, q->path[0]);
    }
    watch_timeout(s, q);
}

static Packet *build(Sim *s, Qp *q) {
    int64_t psn = q->next_psn;
    while (q->messages[q->sending].last < psn) q->sending++;
    while (q->messages[q->sending].first > psn) q->sending--;
    const Message *m = &q->messages[q->sending];
    bool first = psn == m->first, last = psn == m->last;
    int payload = last ? (int)(m->nbytes - (psn - m->first) * PAYLOAD) : PAYLOAD;
    Packet *k = packet_new(s, PK_DATA, q, psn, HEADERS + payload, false);
    k->payload = payload;
    k->ack_req = last || psn % ACK_EVERY == 0;
    if (first) {
        k->size += RETH; /* a one-packet message is WRITE_ONLY, which has no immediate */
    } else if (last) {
        k->size += IMM;
    }
    return k;
}

static Packet *next_packet(Sim *s, Qp *q) {
    Packet *k = build(s, q);
    if (q->acked_psn == q->next_psn) q->last_progress = s->now; /* the timeout starts here */
    q->next_psn++;
    if (q->next_psn > q->sent_psn) q->sent_psn = q->next_psn;
    q->tx_packets++;
    double rate = (double)q->path[0]->rate_bps;
    if (s->dcqcn.enabled) {
        rp_on_sent(&q->rp, k->size, s->now);
        double rc = rp_rate(&q->rp, s->now);
        if (rc < rate) rate = rc;
    }
    ps_t gap = (ps_t)(k->size * 8e12 / rate);
    ps_t oldest = s->now - LAG_FRAMES * gap;
    q->next_tx = (q->next_tx > oldest ? q->next_tx : oldest) + gap;
    watch_timeout(s, q);
    return k;
}

/* The next data packet of a host port: its QPs take turns, each at its own rate. */
Packet *host_next(Sim *s, Port *p) {
    ps_t soonest = -1;
    for (int i = 0; i < p->n_qps; i++) {
        int turn = (p->turn + i) % p->n_qps;
        Qp *q = p->qps[turn];
        if (q->raw) {
            Packet *k = raw_next(s, p, q);
            if (k) return k;
            continue;
        }
        if (!sendable(q)) continue;
        if (q->next_tx > s->now) {
            if (soonest < 0 || q->next_tx < soonest) soonest = q->next_tx;
            continue;
        }
        p->turn = (turn + 1) % p->n_qps;
        return next_packet(s, q);
    }
    if (soonest >= 0) port_kick_at(s, p, soonest);
    return NULL;
}

/* Transfers */

static void satisfied(Sim *s, int transfer, const Node *where) {
    Transfer *done = &s->transfers[transfer];
    for (int i = 0; i < done->n_next; i++) {
        Transfer *t = &s->transfers[done->next[i]];
        if (t->qp->src == where && --t->waiting == 0)
            at(s, s->now + t->compute_ps, EV_POST, NULL, done->next[i], NULL);
    }
}

static void arrived(Sim *s, int transfer) {
    Transfer *t = &s->transfers[transfer];
    t->end_ps = s->now;
    s->open_transfers--;
    satisfied(s, transfer, t->qp->dst);
}

void host_post(Sim *s, int transfer) {
    Transfer *t = &s->transfers[transfer];
    Qp *q = t->qp;
    t->start_ps = s->now;
    if (!t->nbytes) {
        send_control(s, q, PK_TOKEN, transfer, IMM_BYTES, false);
        return;
    }
    int64_t packets = (t->nbytes + PAYLOAD - 1) / PAYLOAD;
    q->messages = grow(q->messages, q->n_messages, &q->cap_messages, sizeof *q->messages);
    q->messages[q->n_messages++] =
        (Message){q->end_psn, q->end_psn + packets - 1, t->nbytes, transfer};
    q->end_psn += packets;
    if (s->admission_window) send_control(s, q, PK_RTS, packets, IMM_BYTES, false);
    port_send(s, q->path[0]);
}

void host_begin(Sim *s) {
    for (int i = 0; i < s->n_qps; i++) {
        Qp *q = s->qps[i];
        rp_init(&q->rp, &s->dcqcn, (double)q->path[0]->rate_bps);
        q->psn_limit = s->admission_window ? 0 : INT64_MAX;
        q->last_nak = q->nak_sent_for = -1;
        if (q->raw) port_kick_at(s, q->path[0], q->raw_start);
    }
    for (int i = 0; i < s->n_transfers; i++)
        if (!s->transfers[i].waiting) at(s, s->transfers[i].compute_ps, EV_POST, NULL, i, NULL);
}

/* Admission, on the receiving host */

/* One round per QP in turn, starting after the last one served, while the window has room. */
static void give_grants(Sim *s, Node *host) {
    for (int i = 0; i < host->n_in_qps;) {
        int turn = (host->grant_turn + i) % host->n_in_qps;
        Qp *q = host->in_qps[turn];
        int64_t n = q->demand_psn - q->granted_psn;
        if (!n) {
            i++;
            continue;
        }
        if (n > s->admission_round) n = s->admission_round;
        if (host->granted_out + n > s->admission_window) return; /* it stays next in line */
        host->grant_turn = (turn + 1) % host->n_in_qps;
        i = 0;
        q->granted_psn += n;
        host->granted_out += n;
        send_control(s, q, PK_GRANT, q->granted_psn, IMM_BYTES, true);
    }
}

/* Responder */

static void on_data(Sim *s, Qp *q, const Packet *k) {
    if (k->ce) {
        q->ce_seen++;
        if (s->dcqcn.enabled && (!q->cnp_sent || s->now - q->last_cnp >= s->dcqcn.cnp_ps)) {
            q->cnp_sent = true;
            q->last_cnp = s->now;
            send_control(s, q, PK_CNP, 0, CNP_BYTES, true);
        }
    }
    if (q->raw) {
        q->rx_bytes += k->size;
        return;
    }
    int64_t psn = k->value;
    if (psn == q->expected_psn) {
        q->expected_psn++;
        q->rx_bytes += k->payload;
        const Message *m = &q->messages[q->receiving];
        if (psn == m->last) {
            q->receiving++;
            arrived(s, (int)m->transfer);
        }
        if (k->ack_req) send_control(s, q, PK_ACK, psn, ACK_BYTES, true);
        if (s->admission_window) {
            q->dst->granted_out--;
            give_grants(s, q->dst);
        }
    } else if (psn > q->expected_psn) {
        q->ooo_drops++;
        if (q->nak_sent_for != q->expected_psn) {
            q->nak_sent_for = q->expected_psn;
            send_control(s, q, PK_NAK, q->expected_psn, ACK_BYTES, true);
        }
    } else {
        q->dup_drops++;
        send_control(s, q, PK_ACK, q->expected_psn - 1, ACK_BYTES, true);
    }
}

static void on_ack(Sim *s, Qp *q, int64_t psn) {
    if (psn < q->acked_psn || psn >= q->sent_psn) return;
    q->acked_psn = psn + 1;
    q->last_progress = s->now;
    if (q->next_psn < q->acked_psn) q->next_psn = q->acked_psn;
    while (q->unacked < q->n_messages && q->messages[q->unacked].last < q->acked_psn)
        satisfied(s, (int)q->messages[q->unacked++].transfer, q->src);
}

static void on_nak(Qp *q, int64_t psn) {
    if (psn < q->acked_psn || psn >= q->next_psn || psn == q->last_nak) return;
    q->last_nak = psn;
    q->naks_rx++;
    q->retx_packets += q->next_psn - psn;
    q->next_psn = psn;
}

void host_receive(Sim *s, Packet *k) {
    Qp *q = k->qp;
    switch (k->type) {
    case PK_DATA: on_data(s, q, k); break;
    case PK_ACK: on_ack(s, q, k->value); break;
    case PK_NAK: on_nak(q, k->value); break;
    case PK_CNP:
        q->cnps_rx++;
        rp_on_cnp(&q->rp, s->now);
        break;
    case PK_TOKEN: arrived(s, (int)k->value); break;
    case PK_RTS:
        q->demand_psn += k->value;
        give_grants(s, q->dst);
        break;
    case PK_GRANT:
        if (k->value > q->psn_limit) q->psn_limit = k->value;
        break;
    }
    if (k->back) port_send(s, q->path[0]); /* a reply may let the QP send again */
    packet_free(s, k);
}

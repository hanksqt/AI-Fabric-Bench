/* Links, switch queues, ECN marking and priority flow control. */
#include "afbsim.h"

static void push(Fifo *f, Packet *k) {
    k->next = NULL;
    if (f->tail) {
        f->tail->next = k;
    } else {
        f->head = k;
    }
    f->tail = k;
}

static Packet *shift(Fifo *f) {
    Packet *k = f->head;
    if (k && !(f->head = k->next)) f->tail = NULL;
    return k;
}

void port_kick_at(Sim *s, Port *p, ps_t when) {
    if (p->kick_at >= 0 && p->kick_at <= when) return;
    p->kick_at = when; /* an older, later wake-up is ignored when it fires */
    at(s, when, EV_KICK, p, 0, NULL);
}

static void end_pause(Port *p, ps_t when) {
    if (p->paused_since < 0) return;
    p->paused_ps += when - p->paused_since;
    p->paused_since = -1;
}

void port_close(Sim *s, Port *p) {
    end_pause(p, p->paused_until < s->now ? p->paused_until : s->now);
}

static bool is_paused(Sim *s, Port *p) {
    if (p->paused_until > s->now) {
        port_kick_at(s, p, p->paused_until);
        return true;
    }
    end_pause(p, p->paused_until);
    return false;
}

/* Start the next frame if the port is idle: PAUSE, then control, then data unless paused. */
void port_send(Sim *s, Port *p) {
    if (p->busy) return;
    int size;
    if (p->pause_pending != PAUSE_NONE) {
        p->tx_pause = p->pause_pending;
        p->pause_pending = PAUSE_NONE;
        size = PAUSE_BYTES;
        if (p->tx_pause == PAUSE_XOFF) {
            p->pause_tx++;
            if (p->first_xoff_tx < 0) p->first_xoff_tx = s->now;
        } else if (p->first_xon_tx < 0) {
            p->first_xon_tx = s->now;
        }
    } else {
        Packet *k = shift(&p->control);
        if (!k && !is_paused(s, p)) {
            k = p->node->is_switch ? shift(&p->data) : host_next(s, p);
            if (k && p->node->is_switch) p->data_bytes -= k->size;
            if (k) p->data_frames++;
        }
        if (!k) return;
        p->tx = k;
        size = k->size;
    }
    p->busy = true;
    p->tx_bytes += size;
    at(s, s->now + size * 8 * p->bit_ps, EV_TX_DONE, p, 0, NULL);
}

static void leave_switch(Sim *s, Packet *k) {
    Port *in = k->in;
    k->in = NULL;
    in->in_bytes -= k->size;
    if (in->xoff_sent && in->in_bytes <= in->xon) {
        in->xoff_sent = false;
        in->pause_pending = PAUSE_XON;
        port_send(s, in);
    }
}

/* When a frame that left port p reaches the other end. A host is a program on a busy computer, so
 * its frames come up to jitter_ps late. Without that, equal senders stay in step for ever and a
 * full queue always drops the same ones. */
static ps_t arrival(Sim *s, Port *p) {
    ps_t t = s->now + p->prop_ps;
    if (!s->jitter_ps || p->node->is_switch) return t;
    t += (ps_t)(rng_unit(&s->jitter) * (double)s->jitter_ps);
    if (t <= p->last_arrival) t = p->last_arrival + 1;
    return p->last_arrival = t;
}

void port_tx_done(Sim *s, Port *p) {
    p->busy = false;
    if (p->tx_pause != PAUSE_NONE) {
        at(s, s->now + p->prop_ps, EV_PAUSE, p->peer, p->tx_pause, NULL);
        p->tx_pause = PAUSE_NONE;
    } else {
        Packet *k = p->tx;
        p->tx = NULL;
        if (k->in) leave_switch(s, k);
        at(s, arrival(s, p), EV_ARRIVE, p->peer, 0, k);
    }
    port_send(s, p);
}

/* A PAUSE frame reached port p: its data class stops or goes on. */
void port_paused(Sim *s, Port *p, Pause kind) {
    if (kind == PAUSE_XOFF) {
        p->pause_rx++;
        if (p->first_xoff_rx < 0) {
            p->first_xoff_rx = s->now;
            p->frames_at_xoff_rx = p->data_frames;
        }
        is_paused(s, p); /* closes an interval that has run out */
        if (p->paused_since < 0) p->paused_since = s->now;
        p->paused_until = s->now + PAUSE_QUANTA_BITS * p->bit_ps;
    } else {
        if (p->first_xon_rx < 0) p->first_xon_rx = s->now;
        end_pause(p, p->paused_until < s->now ? p->paused_until : s->now);
        p->paused_until = s->now;
    }
    port_send(s, p);
}

static void ask_to_pause(Sim *s, Port *in) {
    in->pause_pending = PAUSE_XOFF;
    in->refresh_at = s->now + PAUSE_QUANTA_BITS / 2 * in->bit_ps;
    at(s, in->refresh_at, EV_REFRESH, in, 0, NULL);
    port_send(s, in);
}

void port_refresh(Sim *s, Port *p, ps_t when) {
    if (p->xoff_sent && p->refresh_at == when) ask_to_pause(s, p);
}

static bool marks(Sim *s, const Port *out) {
    if (!out->red || out->data_bytes <= out->kmin) return false;
    if (out->data_bytes > out->kmax) return true;
    double share = (double)(out->data_bytes - out->kmin) / (double)(out->kmax - out->kmin);
    return rng_unit(&s->red) < out->pmax * share;
}

/* Count a data frame in on its ingress port. False if the lossless buffer is full. */
static bool enter_switch(Sim *s, Port *in, Packet *k) {
    if (in->in_bytes + k->size > in->xoff + in->headroom) return false;
    in->in_bytes += k->size;
    k->in = in;
    if (in->in_bytes > in->max_in_bytes) in->max_in_bytes = in->in_bytes;
    if (in->xoff_sent) {
        in->since_xoff += k->size;
        if (in->since_xoff > in->max_since_xoff) in->max_since_xoff = in->since_xoff;
    } else if (in->in_bytes > in->xoff) {
        in->xoff_sent = true;
        in->since_xoff = 0;
        ask_to_pause(s, in);
    }
    return true;
}

/* The last bit of a packet reached port `in`. */
void port_arrive(Sim *s, Port *in, Packet *k) {
    Qp *q = k->qp;
    if (!in->node->is_switch) {
        host_receive(s, k);
        return;
    }
    Port *out = (k->back ? q->rpath : q->path)[++k->hop];
    if (k->type != PK_DATA) {
        push(&out->control, k);
        port_send(s, out);
        return;
    }
    /* With PFC the ingress buffer is the limit, without it the egress queue is. */
    if (in->pfc ? !enter_switch(s, in, k) : out->data_bytes + k->size > out->limit) {
        (in->pfc ? in : out)->drops++;
        packet_free(s, k);
        return;
    }
    if (marks(s, out)) {
        out->marks++;
        k->ce = true;
    }
    push(&out->data, k);
    out->data_bytes += k->size;
    if (out->data_bytes > out->max_backlog) out->max_backlog = out->data_bytes;
    port_send(s, out);
}

void port_control(Sim *s, Port *p, Packet *k) {
    push(&p->control, k);
    port_send(s, p);
}

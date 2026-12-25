/* Packet-level simulator of a lossy or lossless (PFC) RoCEv2 fabric. Spec Section 3.11.
 *
 * Time is an integer count of picoseconds. Events run in order of (time, sequence number), so a
 * run is a pure function of its input file. */
#ifndef AFBSIM_H
#define AFBSIM_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef int64_t ps_t;
#define SECOND 1000000000000LL

enum {
    PAYLOAD = 1024,
    HEADERS = 58, /* Ethernet 14, IPv4 20, UDP 8, BTH 12, ICRC 4 */
    RETH = 16,
    IMM = 4,
    FRAME = PAYLOAD + HEADERS,
    ACK_BYTES = HEADERS + 4,
    CNP_BYTES = HEADERS + 16,
    IMM_BYTES = HEADERS + RETH + IMM, /* token, RTS and grant: WRITE_ONLY_IMM without payload */
    PAUSE_BYTES = 64,
    PAUSE_QUANTA_BITS = 65535 * 512,
    ACK_EVERY = 32,
    WINDOW = 4096, /* unacknowledged packets per QP */
    LAG_FRAMES = 8,
    MAX_PATH = 8
};

/* Random streams, one per purpose, so using one more often never shifts another. */
typedef struct {
    uint64_t state;
} Rng;
Rng rng_for(uint64_t seed, const char *purpose);
uint64_t rng_next(Rng *r);
double rng_unit(Rng *r); /* [0, 1) */

typedef struct {
    bool enabled;
    double g, rai_bps, rhai_bps, min_bps, alpha0;
    ps_t k_ps, t_ps, cnp_ps;
    int64_t bc_bytes;
    int f;
} Dcqcn;

/* DCQCN reaction point. Same operations in the same order as afb/dcqcn/rp.py. */
typedef struct {
    const Dcqcn *p;
    double line, rc, rt, alpha;
    int64_t t_count, b_count, bytes_since;
    bool cut; /* a CNP has arrived, timers run */
    ps_t next_k, next_t;
} Rp;
void rp_init(Rp *r, const Dcqcn *p, double line_bps);
void rp_on_cnp(Rp *r, ps_t now);
void rp_on_sent(Rp *r, int64_t nbytes, ps_t now);
double rp_rate(Rp *r, ps_t now);

typedef struct Port Port;
typedef struct Qp Qp;
typedef struct Sim Sim;

typedef enum { PK_DATA, PK_ACK, PK_NAK, PK_CNP, PK_TOKEN, PK_RTS, PK_GRANT } PacketType;

typedef struct Packet {
    struct Packet *next;
    PacketType type;
    Qp *qp;
    int64_t value; /* PSN, transfer id (token), packets (RTS) or PSN limit (grant) */
    int size, payload;
    bool back; /* travels from the QP's destination to its source */
    bool ce, ack_req;
    int hop;
    Port *in; /* switch port it came in on, while PFC counts it */
} Packet;

typedef struct {
    Packet *head, *tail;
} Fifo;

typedef struct {
    char name[16];
    bool is_switch;
    /* Receiver-driven admission: packets granted to senders and not yet received. */
    int64_t granted_out;
    Qp **in_qps;
    int n_in_qps, grant_turn;
} Node;

typedef enum { PAUSE_NONE, PAUSE_XOFF, PAUSE_XON } Pause;

struct Port {
    char name[16];
    Node *node;
    Port *peer; /* the other end of the cable */
    int64_t rate_bps;
    ps_t bit_ps, prop_ps;
    ps_t last_arrival; /* of a frame at the peer: jitter never changes the order */

    /* settings of the data class */
    int64_t limit, kmin, kmax, xoff, xon, headroom;
    double pmax;
    bool red, pfc;

    /* sending */
    Fifo control, data;
    int64_t data_bytes; /* waiting, without the frame on the wire */
    bool busy;
    Packet *tx;
    Pause tx_pause, pause_pending;
    ps_t paused_until, paused_since; /* paused_since is -1 when not paused */
    ps_t kick_at;                    /* time of the pending wake-up, -1 if none */
    Qp **qps;                        /* host ports: the QPs that send here take turns */
    int n_qps, turn;

    /* receiving, for PFC */
    int64_t in_bytes; /* came in here and are still inside the switch */
    bool xoff_sent;
    ps_t refresh_at;

    /* results */
    int64_t tx_bytes, data_frames, drops, marks, pause_tx, pause_rx, max_backlog, max_in_bytes;
    ps_t paused_ps;
    ps_t first_xoff_tx, first_xoff_rx, first_xon_tx, first_xon_rx; /* -1 until seen */
    int64_t frames_at_xoff_rx;
    int64_t since_xoff, max_since_xoff; /* data bytes that arrived after the one that crossed */
};

typedef struct {
    int64_t first, last, nbytes, transfer;
} Message;

struct Qp {
    int64_t id;
    Node *src, *dst;
    Port *path[MAX_PATH], *rpath[MAX_PATH]; /* egress ports, the host's own first */
    int n_path, n_rpath;
    bool raw; /* self tests: endless equal frames, no transport */
    ps_t raw_start;

    /* requester */
    Message *messages;
    int n_messages, cap_messages, sending, unacked;
    int64_t next_psn, acked_psn, end_psn, sent_psn, last_nak, psn_limit;
    ps_t last_progress, next_tx;
    bool rto_pending;
    Rp rp;

    /* responder */
    int64_t expected_psn, nak_sent_for;
    int receiving; /* index of the message that is arriving */
    bool cnp_sent;
    ps_t last_cnp;
    int64_t demand_psn, granted_psn; /* admission */

    /* results */
    int64_t tx_packets, retx_packets, naks_rx, cnps_rx, rto_events;
    int64_t rx_bytes, ce_seen, ooo_drops, dup_drops;
};

typedef struct {
    Qp *qp;
    int64_t nbytes; /* 0 is a token: one control packet */
    ps_t compute_ps, start_ps, end_ps;
    int waiting; /* dependencies not met yet */
    int *next, n_next, cap_next;
} Transfer;

typedef enum {
    EV_TX_DONE,
    EV_ARRIVE,
    EV_PAUSE,
    EV_REFRESH,
    EV_KICK,
    EV_CONTROL,
    EV_RTO,
    EV_POST
} EventType;

typedef struct {
    ps_t at;
    uint64_t seq;
    EventType type;
    int64_t value;
    void *obj;
    Packet *packet;
} Event;

struct Sim {
    ps_t now, duration_ps, host_latency_ps, jitter_ps, rto_ps;
    uint64_t seed, seq, n_events;
    int64_t admission_window, admission_round;
    Dcqcn dcqcn;
    Rng red, jitter;
    Event *heap;
    size_t n_heap, cap_heap;
    Node **nodes;
    Port **ports;
    Qp **qps;
    Transfer *transfers;
    int n_nodes, n_ports, n_qps, n_transfers, cap_transfers, open_transfers;
    Packet *spare;
};

void *grow(void *array, int n, int *cap, size_t item);
void *zalloc(size_t n);
_Noreturn void die(const char *format, ...);

/* engine.c */
Sim *sim_new(void);
void sim_free(Sim *s);
void at(Sim *s, ps_t when, EventType type, void *obj, int64_t value, Packet *packet);
void sim_run(Sim *s);
Packet *packet_new(Sim *s, PacketType type, Qp *qp, int64_t value, int size, bool back);
void packet_free(Sim *s, Packet *k);

/* net.c */
void port_send(Sim *s, Port *p);
void port_kick_at(Sim *s, Port *p, ps_t when);
void port_tx_done(Sim *s, Port *p);
void port_paused(Sim *s, Port *p, Pause kind);
void port_refresh(Sim *s, Port *p, ps_t when);
void port_arrive(Sim *s, Port *in, Packet *k);
void port_control(Sim *s, Port *p, Packet *k);
void port_close(Sim *s, Port *p); /* end of the run: account an open pause */

/* host.c */
Packet *host_next(Sim *s, Port *p);
void host_receive(Sim *s, Packet *k);
void host_rto(Sim *s, Qp *q);
void host_post(Sim *s, int transfer);
void host_begin(Sim *s);

/* input.c */
Sim *sim_parse(FILE *in, const char *name);
Port *port_find(Sim *s, const char *node, const char *port);

/* selftest.c */
int selftest(const char *name);

#endif

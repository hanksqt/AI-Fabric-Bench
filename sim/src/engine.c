/* Event queue, random numbers, memory. */
#include "afbsim.h"

#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

void die(const char *format, ...) {
    va_list args;
    va_start(args, format);
    fputs("afbsim: ", stderr);
    vfprintf(stderr, format, args);
    fputc('\n', stderr);
    va_end(args);
    exit(2);
}

void *zalloc(size_t n) {
    void *p = calloc(1, n);
    if (!p) die("out of memory");
    return p;
}

void *grow(void *array, int n, int *cap, size_t item) {
    if (n < *cap) return array;
    *cap = *cap ? 2 * *cap : 8;
    array = realloc(array, (size_t)*cap * item);
    if (!array) die("out of memory");
    return array;
}

/* xorshift64*, seeded through FNV-1a of the purpose and one splitmix64 step */
Rng rng_for(uint64_t seed, const char *purpose) {
    uint64_t h = 0xcbf29ce484222325ULL;
    for (; *purpose; purpose++) h = (h ^ (unsigned char)*purpose) * 0x100000001b3ULL;
    uint64_t z = (h ^ seed) + 0x9e3779b97f4a7c15ULL;
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    z ^= z >> 31;
    return (Rng){z ? z : 1};
}

uint64_t rng_next(Rng *r) {
    uint64_t x = r->state;
    x ^= x >> 12;
    x ^= x << 25;
    x ^= x >> 27;
    r->state = x;
    return x * 0x2545f4914f6cdd1dULL;
}

double rng_unit(Rng *r) {
    return (double)(rng_next(r) >> 11) * 0x1.0p-53;
}

static bool before(const Event *a, const Event *b) {
    return a->at != b->at ? a->at < b->at : a->seq < b->seq;
}

void at(Sim *s, ps_t when, EventType type, void *obj, int64_t value, Packet *packet) {
    if (when < s->now) die("event in the past: %lld < %lld", (long long)when, (long long)s->now);
    if (s->n_heap == s->cap_heap) {
        s->cap_heap = s->cap_heap ? 2 * s->cap_heap : 1024;
        s->heap = realloc(s->heap, s->cap_heap * sizeof *s->heap);
        if (!s->heap) die("out of memory");
    }
    Event e = {when, s->seq++, type, value, obj, packet};
    size_t i = s->n_heap++;
    for (; i && before(&e, &s->heap[(i - 1) / 2]); i = (i - 1) / 2) s->heap[i] = s->heap[(i - 1) / 2];
    s->heap[i] = e;
}

static Event pop(Sim *s) {
    Event top = s->heap[0], last = s->heap[--s->n_heap];
    size_t i = 0;
    for (;;) {
        size_t child = 2 * i + 1;
        if (child >= s->n_heap) break;
        if (child + 1 < s->n_heap && before(&s->heap[child + 1], &s->heap[child])) child++;
        if (!before(&s->heap[child], &last)) break;
        s->heap[i] = s->heap[child];
        i = child;
    }
    s->heap[i] = last;
    return top;
}

Packet *packet_new(Sim *s, PacketType type, Qp *qp, int64_t value, int size, bool back) {
    Packet *k = s->spare;
    if (k) {
        s->spare = k->next;
    } else {
        k = zalloc(sizeof *k);
    }
    *k = (Packet){.type = type, .qp = qp, .value = value, .size = size, .back = back};
    return k;
}

void packet_free(Sim *s, Packet *k) {
    k->next = s->spare;
    s->spare = k;
}

/* Runs to duration_ps, or without one until every transfer is complete. */
void sim_run(Sim *s) {
    s->red = rng_for(s->seed, "red");
    s->jitter = rng_for(s->seed, "jitter");
    host_begin(s);
    while (s->n_heap && (s->duration_ps || s->open_transfers)) {
        if (s->duration_ps && s->heap[0].at > s->duration_ps) break;
        Event e = pop(s);
        s->now = e.at;
        s->n_events++;
        switch (e.type) {
        case EV_TX_DONE: port_tx_done(s, e.obj); break;
        case EV_ARRIVE: port_arrive(s, e.obj, e.packet); break;
        case EV_PAUSE: port_paused(s, e.obj, (Pause)e.value); break;
        case EV_REFRESH: port_refresh(s, e.obj, e.at); break;
        case EV_KICK:
            if (((Port *)e.obj)->kick_at == e.at) {
                ((Port *)e.obj)->kick_at = -1;
                port_send(s, e.obj);
            }
            break;
        case EV_CONTROL: port_control(s, e.obj, e.packet); break;
        case EV_RTO: host_rto(s, e.obj); break;
        case EV_POST: host_post(s, (int)e.value); break;
        }
    }
    if (s->duration_ps) s->now = s->duration_ps;
    for (int i = 0; i < s->n_ports; i++) port_close(s, s->ports[i]);
}

Sim *sim_new(void) {
    Sim *s = zalloc(sizeof *s);
    s->rto_ps = SECOND / 10;
    return s;
}

static void free_list(Packet *k) {
    while (k) {
        Packet *next = k->next;
        free(k);
        k = next;
    }
}

void sim_free(Sim *s) {
    for (size_t i = 0; i < s->n_heap; i++) free(s->heap[i].packet);
    for (int i = 0; i < s->n_ports; i++) {
        Port *p = s->ports[i];
        free(p->tx);
        free_list(p->control.head);
        free_list(p->data.head);
        free(p->qps);
        free(p);
    }
    for (int i = 0; i < s->n_nodes; i++) {
        free(s->nodes[i]->in_qps);
        free(s->nodes[i]);
    }
    for (int i = 0; i < s->n_qps; i++) {
        free(s->qps[i]->messages);
        free(s->qps[i]);
    }
    for (int i = 0; i < s->n_transfers; i++) free(s->transfers[i].next);
    free_list(s->spare);
    free(s->transfers);
    free(s->qps);
    free(s->nodes);
    free(s->ports);
    free(s->heap);
    free(s);
}

/* The input format of spec Section 3.11 item 9: one record per line, # starts a comment. */
#define _POSIX_C_SOURCE 200809L /* getline, strtok_r */
#include "afbsim.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const char *file;
    int line;
    char *rest; /* strtok_r state */
} Reader;

_Noreturn static void bad(const Reader *r, const char *what, const char *word) {
    die("%s line %d: %s%s%s", r->file, r->line, what, word ? ": " : "", word ? word : "");
}

static char *word(Reader *r) {
    char *w = strtok_r(NULL, " \t\r\n", &r->rest);
    if (!w) bad(r, "a value is missing", NULL);
    return w;
}

static int64_t integer(Reader *r) {
    char *w = word(r), *end;
    errno = 0;
    long long v = strtoll(w, &end, 10);
    if (*end || errno || v < 0) bad(r, "not a whole number", w);
    return v;
}

static double real(Reader *r) {
    char *w = word(r), *end;
    errno = 0;
    double v = strtod(w, &end);
    if (*end || errno || !(v >= 0)) bad(r, "not a number", w);
    return v;
}

static void key(Reader *r, const char *want) {
    char *w = word(r);
    if (strcmp(w, want)) bad(r, want, w);
}

static Node *node_find(Sim *s, const char *name) {
    for (int i = 0; i < s->n_nodes; i++)
        if (!strcmp(s->nodes[i]->name, name)) return s->nodes[i];
    return NULL;
}

static Node *node(Sim *s, Reader *r) {
    char *w = word(r);
    Node *n = node_find(s, w);
    if (!n) bad(r, "unknown node", w);
    return n;
}

Port *port_find(Sim *s, const char *node_name, const char *port) {
    for (int i = 0; i < s->n_ports; i++)
        if (!strcmp(s->ports[i]->name, port) && !strcmp(s->ports[i]->node->name, node_name))
            return s->ports[i];
    return NULL;
}

static void copy_name(Reader *r, char *to, const char *from) {
    if (strlen(from) >= 16) bad(r, "name longer than 15 characters", from);
    strcpy(to, from);
}

/* Growing by one is fine for the few hundred nodes, ports and QPs of a file. */
static void *add(void *list, int *n, void *item) {
    void **out = realloc(list, (size_t)(*n + 1) * sizeof *out);
    if (!out) die("out of memory");
    out[(*n)++] = item;
    return out;
}

static Port *port_new(Sim *s, Reader *r, Node *owner, const char *name) {
    if (port_find(s, owner->name, name)) bad(r, "this port already has a link", name);
    Port *p = zalloc(sizeof *p);
    copy_name(r, p->name, name);
    p->node = owner;
    p->limit = INT64_MAX;
    p->paused_since = p->kick_at = -1;
    p->first_xoff_tx = p->first_xoff_rx = p->first_xon_tx = p->first_xon_rx = -1;
    s->ports = add(s->ports, &s->n_ports, p);
    return p;
}

static void read_param(Sim *s, Reader *r) {
    char *name = word(r);
    int64_t v = integer(r);
    if (!strcmp(name, "seed")) s->seed = (uint64_t)v;
    else if (!strcmp(name, "duration_ps")) s->duration_ps = v;
    else if (!strcmp(name, "host_ctrl_latency_ps")) s->host_latency_ps = v;
    else if (!strcmp(name, "jitter_ps")) s->jitter_ps = v;
    else if (!strcmp(name, "rto_ps")) s->rto_ps = v;
    else if (!strcmp(name, "admission_window")) s->admission_window = v;
    else if (!strcmp(name, "admission_round")) s->admission_round = v;
    else bad(r, "unknown param", name);
}

static void read_node(Sim *s, Reader *r) {
    Node *n = zalloc(sizeof *n);
    s->nodes = add(s->nodes, &s->n_nodes, n);
    char *kind = word(r);
    n->is_switch = !strcmp(kind, "switch");
    if (!n->is_switch && strcmp(kind, "host")) bad(r, "a node is a host or a switch, not", kind);
    char *name = word(r);
    if (node_find(s, name)) bad(r, "node defined twice", name);
    copy_name(r, n->name, name);
}

static void read_link(Sim *s, Reader *r) {
    Node *a = node(s, r);
    Port *p = port_new(s, r, a, word(r));
    Node *b = node(s, r);
    Port *q = port_new(s, r, b, word(r));
    key(r, "rate_bps");
    int64_t rate = integer(r);
    if (rate < 1 || SECOND % rate) bad(r, "one bit must take a whole number of ps", NULL);
    key(r, "prop_ps");
    p->prop_ps = q->prop_ps = integer(r);
    p->rate_bps = q->rate_bps = rate;
    p->bit_ps = q->bit_ps = SECOND / rate;
    p->peer = q;
    q->peer = p;
}

static Port *port(Sim *s, Reader *r) {
    Node *n = node(s, r);
    char *w = word(r);
    Port *p = port_find(s, n->name, w);
    if (!p) bad(r, "unknown port", w);
    return p;
}

static void read_port(Sim *s, Reader *r) {
    Port *p = port(s, r);
    if (!p->node->is_switch) bad(r, "only switch ports have queue settings", p->name);
    key(r, "limit");
    p->limit = integer(r);
    key(r, "red");
    p->kmin = integer(r);
    p->kmax = integer(r);
    p->pmax = real(r);
    p->red = p->kmax > 0;
    if (p->red && p->kmax <= p->kmin) bad(r, "red needs kmin < kmax", NULL);
    key(r, "pfc");
    p->pfc = integer(r) != 0;
    key(r, "xoff");
    p->xoff = integer(r);
    key(r, "xon");
    p->xon = integer(r);
    key(r, "headroom");
    p->headroom = integer(r);
}

static void read_dcqcn(Sim *s, Reader *r) {
    Dcqcn *d = &s->dcqcn;
    key(r, "enabled"), d->enabled = integer(r) != 0;
    key(r, "g"), d->g = real(r);
    key(r, "k_ps"), d->k_ps = integer(r);
    key(r, "t_ps"), d->t_ps = integer(r);
    key(r, "bc"), d->bc_bytes = integer(r);
    key(r, "f"), d->f = (int)integer(r);
    key(r, "rai_bps"), d->rai_bps = real(r);
    key(r, "rhai_bps"), d->rhai_bps = real(r);
    key(r, "cnp_ps"), d->cnp_ps = integer(r);
    key(r, "min_bps"), d->min_bps = real(r);
    key(r, "alpha0"), d->alpha0 = real(r);
    if (d->enabled && (!d->k_ps || !d->t_ps || !d->bc_bytes || !(d->min_bps > 0)))
        bad(r, "dcqcn timers, byte counter and minimum rate must be above 0", NULL);
}

/* Turn "leaf1:eth2,spine2:eth1" into egress ports, the sending host's own port first. */
static int read_path(Sim *s, Reader *r, Node *from, Node *to, Port **out) {
    char *text = word(r), *save, *hop;
    int n = 1;
    if (strcmp(text, "-")) {
        for (hop = strtok_r(text, ",", &save); hop; hop = strtok_r(NULL, ",", &save)) {
            char *colon = strchr(hop, ':');
            if (!colon || n == MAX_PATH) bad(r, "bad path", hop);
            *colon = 0;
            if (!(out[n++] = port_find(s, hop, colon + 1))) bad(r, "unknown port in path", hop);
        }
    }
    const Node *second = n > 1 ? out[1]->node : to;
    out[0] = NULL;
    for (int i = 0; i < s->n_ports; i++)
        if (s->ports[i]->node == from && s->ports[i]->peer->node == second) out[0] = s->ports[i];
    if (!out[0]) bad(r, "no link from the host to the start of the path", from->name);
    for (int i = 0; i < n; i++)
        if (out[i]->peer->node != (i + 1 < n ? out[i + 1]->node : to))
            bad(r, "the path is not connected after", out[i]->name);
    return n;
}

static void read_qp(Sim *s, Reader *r) {
    Qp *q = zalloc(sizeof *q);
    s->qps = add(s->qps, &s->n_qps, q);
    q->id = integer(r);
    key(r, "src");
    q->src = node(s, r);
    key(r, "dst");
    q->dst = node(s, r);
    if (q->src->is_switch || q->dst->is_switch || q->src == q->dst)
        bad(r, "a qp connects two hosts", NULL);
    key(r, "path");
    q->n_path = read_path(s, r, q->src, q->dst, q->path);
    key(r, "rpath");
    q->n_rpath = read_path(s, r, q->dst, q->src, q->rpath);
    char *extra = strtok_r(NULL, " \t\r\n", &r->rest);
    if (extra) { /* self tests only: endless frames from this time on */
        if (strcmp(extra, "raw_start_ps")) bad(r, "unknown qp field", extra);
        q->raw = true;
        q->raw_start = integer(r);
    }
    Port *p = q->path[0];
    p->qps = add(p->qps, &p->n_qps, q);
    q->dst->in_qps = add(q->dst->in_qps, &q->dst->n_in_qps, q);
}

static void read_transfer(Sim *s, Reader *r) {
    int64_t id = integer(r);
    if (id != s->n_transfers) bad(r, "transfers must be numbered 0, 1, 2 and so on", NULL);
    s->transfers = grow(s->transfers, s->n_transfers, &s->cap_transfers, sizeof *s->transfers);
    Transfer t = {.start_ps = -1, .end_ps = -1};
    key(r, "qp");
    int64_t qp = integer(r);
    for (int i = 0; i < s->n_qps && !t.qp; i++)
        if (s->qps[i]->id == qp) t.qp = s->qps[i];
    if (!t.qp) bad(r, "a transfer names a qp that does not exist", NULL);
    key(r, "bytes");
    t.nbytes = integer(r);
    key(r, "deps");
    char *deps = word(r), *save;
    if (strcmp(deps, "-")) {
        for (char *d = strtok_r(deps, ",", &save); d; d = strtok_r(NULL, ",", &save)) {
            char *end;
            long long on = strtoll(d, &end, 10);
            if (*end || on < 0 || on >= id) bad(r, "a dependency must be an earlier transfer", d);
            Transfer *before = &s->transfers[on];
            if (before->qp->dst != t.qp->src && before->qp->src != t.qp->src)
                bad(r, "a transfer waits for one its source never sees", d);
            before->next = grow(before->next, before->n_next, &before->cap_next, sizeof(int));
            before->next[before->n_next++] = (int)id;
            t.waiting++;
        }
    }
    key(r, "compute_ps");
    t.compute_ps = integer(r);
    s->transfers[s->n_transfers++] = t;
    s->open_transfers++;
}

/* Hold the data class of a port until a time. The self tests use it to build up a queue. */
static void read_block(Sim *s, Reader *r) {
    Port *p = port(s, r);
    key(r, "until_ps");
    p->paused_until = integer(r);
}

Sim *sim_parse(FILE *in, const char *name) {
    Sim *s = sim_new();
    Reader r = {.file = name};
    char *line = NULL;
    size_t size = 0;
    bool header = false, end = false;
    while (getline(&line, &size, in) != -1) {
        r.line++;
        line[strcspn(line, "#")] = 0;
        char *w = strtok_r(line, " \t\r\n", &r.rest);
        if (!w) continue;
        if (end) bad(&r, "text after end", w);
        if (!header) {
            if (strcmp(w, "afbsim") || integer(&r) != 1) bad(&r, "expected: afbsim 1", NULL);
            header = true;
        } else if (!strcmp(w, "param")) read_param(s, &r);
        else if (!strcmp(w, "node")) read_node(s, &r);
        else if (!strcmp(w, "link")) read_link(s, &r);
        else if (!strcmp(w, "port")) read_port(s, &r);
        else if (!strcmp(w, "dcqcn")) read_dcqcn(s, &r);
        else if (!strcmp(w, "qp")) read_qp(s, &r);
        else if (!strcmp(w, "transfer")) read_transfer(s, &r);
        else if (!strcmp(w, "block")) read_block(s, &r);
        else if (!strcmp(w, "end")) end = true;
        else bad(&r, "unknown record", w);
        char *more = strtok_r(NULL, " \t\r\n", &r.rest);
        if (more) bad(&r, "unexpected text", more);
    }
    free(line);
    if (!end) die("%s: no end record, the file is cut short", name);
    if (s->admission_window && s->admission_round < 1) die("%s: admission_round is missing", name);
    if (s->admission_round > s->admission_window) die("%s: round larger than window", name);
    if (!s->duration_ps && !s->n_transfers) die("%s: nothing to do", name);
    return s;
}

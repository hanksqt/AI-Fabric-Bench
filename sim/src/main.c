/* afbsim [--selftest name | file]: run a scenario file and print one JSON object per line. */
#include "afbsim.h"

#include <string.h>
#include <time.h>

static void report(Sim *s, double wall_s) {
    for (int i = 0; i < s->n_transfers; i++) {
        const Transfer *t = &s->transfers[i];
        printf("{\"type\":\"transfer\",\"id\":%d,\"start_ps\":%lld,\"end_ps\":%lld}\n", i,
               (long long)t->start_ps, (long long)t->end_ps);
    }
    for (int i = 0; i < s->n_ports; i++) {
        const Port *p = s->ports[i];
        printf("{\"type\":\"port\",\"node\":\"%s\",\"port\":\"%s\",\"tx_bytes\":%lld,"
               "\"drops\":%lld,\"marks\":%lld,\"pause_tx\":%lld,\"pause_rx\":%lld,"
               "\"paused_ps\":%lld,\"max_backlog\":%lld,\"max_ingress\":%lld}\n",
               p->node->name, p->name, (long long)p->tx_bytes, (long long)p->drops,
               (long long)p->marks, (long long)p->pause_tx, (long long)p->pause_rx,
               (long long)p->paused_ps, (long long)p->max_backlog, (long long)p->max_in_bytes);
    }
    for (int i = 0; i < s->n_qps; i++) {
        const Qp *q = s->qps[i];
        printf("{\"type\":\"qp\",\"id\":%lld,\"tx_packets\":%lld,\"rx_bytes\":%lld,"
               "\"retx_packets\":%lld,\"naks_rx\":%lld,\"rto_events\":%lld,\"cnps_rx\":%lld,"
               "\"ce_seen\":%lld,\"ooo_drops\":%lld,\"dup_drops\":%lld}\n",
               (long long)q->id, (long long)q->tx_packets, (long long)q->rx_bytes,
               (long long)q->retx_packets, (long long)q->naks_rx, (long long)q->rto_events,
               (long long)q->cnps_rx, (long long)q->ce_seen, (long long)q->ooo_drops,
               (long long)q->dup_drops);
    }
    printf("{\"type\":\"summary\",\"end_ps\":%lld,\"open_transfers\":%d,\"events\":%llu,"
           "\"wall_s\":%.3f}\n",
           (long long)s->now, s->open_transfers, (unsigned long long)s->n_events, wall_s);
}

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--selftest")) return selftest(argv[2]);
    if (argc != 2) {
        fputs("usage: afbsim <file>\n       afbsim --selftest <name | all>\n", stderr);
        return 2;
    }
    FILE *in = fopen(argv[1], "r");
    if (!in) die("cannot read %s", argv[1]);
    Sim *s = sim_parse(in, argv[1]);
    fclose(in);
    clock_t start = clock();
    sim_run(s);
    report(s, (double)(clock() - start) / CLOCKS_PER_SEC);
    sim_free(s);
    return 0;
}

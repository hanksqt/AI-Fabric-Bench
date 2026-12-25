/* Self tests against numbers worked out by hand (spec Section 3.11 item 8). */
#include "afbsim.h"

#include <math.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

#define GOLDEN "tests/golden/dcqcn_trace.txt"

static bool result(bool ok, const char *name, const char *format, ...) {
    va_list args;
    va_start(args, format);
    printf("%s %s: ", ok ? "PASS" : "FAIL", name);
    vprintf(format, args);
    putchar('\n');
    va_end(args);
    return ok;
}

/* Build the scenario from text, the way a file is read, and run it. */
static Sim *run(const char *format, ...) {
    FILE *f = tmpfile();
    if (!f) die("cannot open a temporary file");
    va_list args;
    va_start(args, format);
    vfprintf(f, format, args);
    va_end(args);
    rewind(f);
    Sim *s = sim_parse(f, "self test");
    fclose(f);
    sim_run(s);
    return s;
}

/* One upstream at line rate into a switch whose egress is blocked at first. */
static Sim *single_link(ps_t prop, int64_t xoff, int64_t headroom, ps_t blocked, ps_t end,
                        ps_t start, ps_t reverse) {
    return run("afbsim 1\nparam duration_ps %lld\n"
               "node host H\nnode switch S\nnode host R\n"
               "link H e S a rate_bps 100000000 prop_ps %lld\n"
               "link S b R e rate_bps 100000000 prop_ps %lld\n"
               "port S a limit 100000000 red 0 0 0 pfc 1 xoff %lld xon 5410 headroom %lld\n"
               "block S b until_ps %lld\n"
               "qp 1 src H dst R path S:b rpath S:a raw_start_ps %lld\n"
               "qp 2 src R dst H path S:a rpath S:b raw_start_ps %lld\nend\n",
               (long long)end, (long long)prop, (long long)prop, (long long)xoff,
               (long long)headroom, (long long)blocked, (long long)start, (long long)reverse);
}

static bool pfc_single_link(void) {
    const ps_t end = 3000000000, never = end + 1;
    int64_t drops[2];
    Sim *s = single_link(10000000, 10820, 12984 - 10820, 2000000000, end, 0, never);
    const Port in = *port_find(s, "S", "a"), up = *port_find(s, "H", "e");
    drops[0] = in.drops;
    sim_free(s);
    s = single_link(10000000, 10820, 12983 - 10820, 2000000000, end, 0, never);
    drops[1] = port_find(s, "S", "a")->drops;
    sim_free(s);
    bool ok = in.first_xoff_tx == 962160000 && up.first_xoff_rx == 977280000 &&
              up.frames_at_xoff_rx == 12 && in.max_in_bytes == 12984 &&
              in.first_xon_tx == 2605920000 && up.first_xon_rx == 2621040000 && drops[0] == 0 &&
              drops[1] == 1;
    return result(ok, "pfc_single_link",
                  "XOFF %lld ps, PAUSE at upstream %lld ps, %lld frames, peak %lld B, XON %lld ps, "
                  "resume %lld ps, %lld drops at 12984 B, %lld drop at 12983 B",
                  (long long)in.first_xoff_tx, (long long)up.first_xoff_rx,
                  (long long)up.frames_at_xoff_rx, (long long)in.max_in_bytes,
                  (long long)in.first_xon_tx, (long long)up.first_xon_rx, (long long)drops[0],
                  (long long)drops[1]);
}

/* Pauses run out after 65535 quanta (335 ms here), so a longer block needs refreshes. */
static bool pfc_refresh(void) {
    Sim *s = single_link(10000000, 10820, 2478, SECOND, SECOND, 0, SECOND + 1);
    const Port in = *port_find(s, "S", "a"), up = *port_find(s, "H", "e");
    sim_free(s);
    bool ok = in.drops == 0 && in.pause_tx == 6 && up.data_frames == 12 && in.first_xon_tx < 0;
    return result(ok, "pfc_refresh",
                  "1 s block: %lld PAUSE frames, %lld data frames sent, %lld drops",
                  (long long)in.pause_tx, (long long)up.data_frames, (long long)in.drops);
}

static int64_t total(const Sim *s, char what) {
    int64_t sum = 0;
    for (int i = 0; i < s->n_ports; i++)
        sum += what == 'd' ? s->ports[i]->drops : s->ports[i]->pause_tx;
    return sum;
}

/* Data a host sent, in percent of its line rate. */
static double sent(Sim *s, const char *host) {
    const Port *p = port_find(s, host, "e");
    return 100.0 * (double)p->data_frames * FRAME * 8 * (double)p->bit_ps / (double)s->now;
}

static bool pfc_incast_2to1(void) {
    Sim *s = run("afbsim 1\nparam duration_ps 2000000000000\n"
                 "node host H1\nnode host H2\nnode switch S\nnode host R\n"
                 "link H1 e S a rate_bps 100000000 prop_ps 10000000\n"
                 "link H2 e S b rate_bps 100000000 prop_ps 10000000\n"
                 "link S c R e rate_bps 100000000 prop_ps 10000000\n"
                 "port S a limit 1000000 red 0 0 0 pfc 1 xoff 20000 xon 10000 headroom 100000\n"
                 "port S b limit 1000000 red 0 0 0 pfc 1 xoff 20000 xon 10000 headroom 100000\n"
                 "qp 1 src H1 dst R path S:c rpath S:a\nqp 2 src H2 dst R path S:c rpath S:b\n"
                 "transfer 0 qp 1 bytes 67108864 deps - compute_ps 0\n"
                 "transfer 1 qp 2 bytes 67108864 deps - compute_ps 0\nend\n");
    double rate[2] = {sent(s, "H1"), sent(s, "H2")}, paused[2];
    bool ok = total(s, 'd') == 0 && total(s, 'p') > 0;
    for (int i = 0; i < 2; i++) {
        paused[i] = 100.0 * (double)port_find(s, i ? "H2" : "H1", "e")->paused_ps / (double)s->now;
        ok = ok && fabs(rate[i] - 50) <= 1 && fabs(paused[i] - 50) <= 3;
    }
    ok = result(ok, "pfc_incast_2to1",
                "senders %.1f%% and %.1f%% of line rate, paused %.1f%% and %.1f%% of the time, "
                "%lld drops, %lld PAUSE frames",
                rate[0], rate[1], paused[0], paused[1], (long long)total(s, 'd'),
                (long long)total(s, 'p'));
    sim_free(s);
    return ok;
}

/* DCQCN paper Figure 3: three senders behind one switch port, a fourth with a port of its own. */
static bool pfc_parking_lot(void) {
#define PFC " limit 1000000 red 0 0 0 pfc 1 xoff 20000 xon 10000 headroom 12228\n"
#define LINK " rate_bps 40000000000 prop_ps 1000000\n"
#define ENDLESS " bytes 1073741824 deps - compute_ps 0\n"
    Sim *s = run("afbsim 1\nparam duration_ps 20000000000\nparam rto_ps 250000000\n"
                 "node host H1\nnode host H2\nnode host H3\nnode host H4\nnode host R\n"
                 "node switch S1\nnode switch S2\n"
                 "link H1 e S1 a" LINK "link H2 e S1 b" LINK "link H3 e S1 c" LINK
                 "link S1 d S2 a" LINK "link H4 e S2 b" LINK "link S2 c R e" LINK
                 "port S1 a" PFC "port S1 b" PFC "port S1 c" PFC "port S1 d" PFC
                 "port S2 a" PFC "port S2 b" PFC "port S2 c" PFC
                 "qp 1 src H1 dst R path S1:d,S2:c rpath S2:a,S1:a\n"
                 "qp 2 src H2 dst R path S1:d,S2:c rpath S2:a,S1:b\n"
                 "qp 3 src H3 dst R path S1:d,S2:c rpath S2:a,S1:c\n"
                 "qp 4 src H4 dst R path S2:c rpath S2:b\n"
                 "transfer 0 qp 1" ENDLESS "transfer 1 qp 2" ENDLESS "transfer 2 qp 3" ENDLESS
                 "transfer 3 qp 4" ENDLESS "end\n");
    double h[4] = {sent(s, "H1"), sent(s, "H2"), sent(s, "H3"), sent(s, "H4")};
    bool ok = total(s, 'd') == 0 && fabs(h[3] - 50) <= 5;
    for (int i = 0; i < 3; i++) ok = ok && fabs(h[i] - 100.0 / 6) <= 5;
    ok = result(ok, "pfc_parking_lot",
                "H4 %.1f%% of line rate (paper about 50%%), H1 to H3 %.1f%% %.1f%% %.1f%%, "
                "%lld drops",
                h[3], h[0], h[1], h[2], (long long)total(s, 'd'));
    sim_free(s);
    return ok;
}

/* Bytes that still arrive after the frame that crossed Xoff, with traffic in the other direction
 * delaying the PAUSE by a random part of a frame. */
static bool headroom_bound(void) {
    enum { RUNS = 1000 };
    int inside = 0, reached = 0;
    double most = 0, over_xoff = 0; /* share of the bound */
    Rng r = rng_for(1, "headroom");
    for (int i = 0; i < RUNS; i++) {
        ps_t prop = 1000000 + (ps_t)(rng_next(&r) % 49000001);
        int64_t xoff = 6000 + (int64_t)(rng_next(&r) % 6000);
        ps_t start = (ps_t)(rng_next(&r) % 100000000);
        ps_t reverse = rng_next(&r) % 4 ? (ps_t)(rng_next(&r) % 100000000) : SECOND;
        Sim *s = single_link(prop, xoff, 1000000, SECOND, 3000000000, start, reverse);
        const Port *in = port_find(s, "S", "a");
        double wire = 2.0 * (double)prop / (8.0 * (double)in->bit_ps); /* 2Cd in bytes */
        double bound = wire + 2 * FRAME + PAUSE_BYTES;
        inside += (double)in->max_since_xoff <= bound;
        reached += (double)in->max_since_xoff >= wire;
        most = fmax(most, (double)in->max_since_xoff / bound);
        over_xoff = fmax(over_xoff, (double)(in->max_in_bytes - xoff) - bound);
        sim_free(s);
    }
    return result(inside == RUNS && reached > 0, "headroom_bound",
                  "%d/%d runs within 2Cd + 2 MTU + 64 bytes, %d at or above 2Cd, highest %.1f%% of "
                  "the bound; counted from Xoff itself up to %.0f bytes more",
                  inside, RUNS, reached, 100 * most, fmax(over_xoff, 0));
}

static bool close_to(double got, double want) {
    return fabs(got - want) <= 1e-12 * fabs(want);
}

static bool dcqcn_golden(void) {
    /* the paper profile at 100 Mbit/s */
    const Dcqcn paper = {.enabled = true, .g = 1.0 / 256, .rai_bps = 1e5, .rhai_bps = 1e6,
                         .min_bps = 2500, .alpha0 = 1, .k_ps = 22000000000, .t_ps = 22000000000,
                         .cnp_ps = 20000000000, .bc_bytes = 10000000, .f = 5};
    FILE *f = fopen(GOLDEN, "r");
    if (!f) return result(false, "dcqcn_golden", "cannot read %s", GOLDEN);
    Rp r;
    rp_init(&r, &paper, 1e8);
    char line[256], event[16];
    int rows = 0, good = 0;
    while (fgets(line, sizeof line, f)) {
        long long t_ns, count;
        double rc, rt, alpha;
        if (line[0] == '#' || line[0] == '\n') continue;
        rows++;
        if (sscanf(line, "%15s %lld %lf %lf %lf %lld", event, &t_ns, &rc, &rt, &alpha, &count) != 6)
            continue;
        if (!strcmp(event, "cnp")) {
            rp_on_cnp(&r, t_ns * 1000);
        } else {
            rp_rate(&r, t_ns * 1000);
        }
        good += close_to(r.rc, rc) && close_to(r.rt, rt) && close_to(r.alpha, alpha) &&
                r.t_count == count;
    }
    fclose(f);
    return result(rows >= 7 && good == rows, "dcqcn_golden",
                  "%d/%d trace rows match the Python values to 1e-12", good, rows);
}

static const struct {
    const char *name;
    bool (*test)(void);
} TESTS[] = {
    {"pfc_single_link", pfc_single_link}, {"pfc_refresh", pfc_refresh},
    {"pfc_incast_2to1", pfc_incast_2to1}, {"pfc_parking_lot", pfc_parking_lot},
    {"headroom_bound", headroom_bound},   {"dcqcn_golden", dcqcn_golden},
};

int selftest(const char *name) {
    int ran = 0, failed = 0;
    for (size_t i = 0; i < sizeof TESTS / sizeof *TESTS; i++) {
        if (strcmp(name, "all") && strcmp(name, TESTS[i].name)) continue;
        ran++;
        failed += !TESTS[i].test();
    }
    if (!ran) die("no self test named %s", name);
    return failed ? 1 : 0;
}

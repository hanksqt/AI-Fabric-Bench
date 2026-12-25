/* DCQCN reaction point (spec Section 3.10). The order of the floating point operations is part of
 * the contract with afb/dcqcn/rp.py: both must reproduce tests/golden/dcqcn_trace.txt. */
#include "afbsim.h"

static double smaller(double a, double b) {
    return b < a ? b : a;
}

void rp_init(Rp *r, const Dcqcn *p, double line_bps) {
    *r = (Rp){.p = p, .line = line_bps, .rc = line_bps, .rt = line_bps, .alpha = p->alpha0};
}

static void increase(Rp *r) {
    const Dcqcn *p = r->p;
    if (r->t_count < p->f && r->b_count < p->f) {
        /* fast recovery: halve the distance to the old rate */
    } else if (r->t_count > p->f && r->b_count > p->f) {
        int64_t steps = (r->t_count < r->b_count ? r->t_count : r->b_count) - p->f;
        r->rt = smaller(r->line, r->rt + (double)steps * p->rhai_bps);
    } else {
        r->rt = smaller(r->line, r->rt + p->rai_bps);
    }
    r->rc = smaller(r->line, (r->rt + r->rc) / 2);
}

/* Apply every timer that expired strictly before now, alpha first on a tie. */
static void advance(Rp *r, ps_t now) {
    if (!r->cut) return;
    while ((r->next_k < r->next_t ? r->next_k : r->next_t) < now) {
        if (r->next_k <= r->next_t) {
            r->alpha *= 1 - r->p->g;
            r->next_k += r->p->k_ps;
        } else {
            r->t_count++;
            increase(r);
            r->next_t += r->p->t_ps;
        }
    }
}

void rp_on_cnp(Rp *r, ps_t now) {
    const Dcqcn *p = r->p;
    advance(r, now);
    r->rt = r->rc;
    double lower = r->rc * (1 - r->alpha / 2);
    r->rc = lower > p->min_bps ? lower : p->min_bps;
    r->alpha = (1 - p->g) * r->alpha + p->g;
    r->t_count = r->b_count = 0;
    r->bytes_since = 0;
    r->cut = true;
    r->next_k = now + p->k_ps;
    r->next_t = now + p->t_ps;
}

void rp_on_sent(Rp *r, int64_t nbytes, ps_t now) {
    if (!r->cut) return;
    advance(r, now);
    r->bytes_since += nbytes;
    while (r->bytes_since >= r->p->bc_bytes) {
        r->bytes_since -= r->p->bc_bytes;
        r->b_count++;
        increase(r);
    }
}

double rp_rate(Rp *r, ps_t now) {
    advance(r, now);
    return r->rc;
}

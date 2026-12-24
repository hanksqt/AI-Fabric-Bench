"""DCQCN against the spec's hand trace and against a second, event by event implementation."""

import heapq
import json
import random
from pathlib import Path

import pytest

from afb.dcqcn.np import DcqcnNp
from afb.dcqcn.profiles import PROFILES, scaled
from afb.dcqcn.rp import DcqcnRp

GOLDEN = Path(__file__).parents[1] / "golden"
TRACE = json.loads((GOLDEN / "dcqcn_trace.json").read_text())
LINE = 100_000_000


def test_the_hand_trace_is_reproduced_to_the_last_bit():
    rp = DcqcnRp(scaled(PROFILES[TRACE["profile"]], TRACE["rate_bps"]), TRACE["rate_bps"])
    rows = 0
    for row in TRACE["rows"]:
        if row["event"] == "cnp":
            rp.on_cnp(row["t_ns"])
        assert rp.rate_bps(row["t_ns"]) == row["rc"]
        assert rp.state() == (row["rc"], row["rt"], row["alpha"], row["t_count"])
        rows += 1
    assert rows == 7


def test_the_text_trace_for_the_c_simulator_holds_the_same_rows():
    lines = (GOLDEN / "dcqcn_trace.txt").read_text().splitlines()
    rows = [line.split() for line in lines if not line.startswith("#")]
    keys = ("event", "t_ns", "rc", "rt", "alpha", "t_count")
    assert rows == [[str(row[k]) for k in keys] for row in TRACE["rows"]]


def test_paper_profile_scaled_to_100_mbit():
    p = scaled(PROFILES["paper"], LINE)
    assert (p.k_ns, p.t_ns, p.cnp_interval_ns) == (22_000_000, 22_000_000, 20_000_000)
    assert (p.rai_bps, p.rhai_bps, p.min_rate_bps) == (100_000, 1_000_000, 2_500)
    assert (p.g, p.bc_bytes, p.f, p.alpha0) == (1 / 256, 10_000_000, 5, 1.0)


def test_tuned_and_late_profiles_scaled_to_100_mbit():
    p = scaled(PROFILES["tuned"], LINE)
    assert (p.g, p.k_ns, p.t_ns, p.cnp_interval_ns) == (1 / 16, 400_000, 5_500_000, 4_000_000)
    assert (p.rai_bps, p.rhai_bps) == (1_000_000, 10_000_000)
    # late differs from paper only in where the switch starts marking
    assert scaled(PROFILES["late"], LINE) == scaled(PROFILES["paper"], LINE)


def test_line_rate_until_the_first_cnp():
    rp = DcqcnRp(scaled(PROFILES["paper"], LINE), LINE)
    rp.on_sent(50_000_000, 10**12)
    assert rp.rate_bps(10**13) == LINE
    assert rp.state() == (LINE, LINE, 1.0, 0)


class EagerRp:
    """Section 3.10 with every timer expiry as its own event in a queue, and no shared code."""

    def __init__(self, p, line):
        self.p, self.line = p, float(line)
        self.rc = self.rt = float(line)
        self.alpha, self.t_count, self.b_count, self.sent = p.alpha0, 0, 0, 0
        self.events = []  # (time, 0 for the alpha timer or 1 for the rate timer)

    def run_until(self, now):
        while self.events and self.events[0][0] < now:
            at, kind = heapq.heappop(self.events)
            if kind == 0:
                self.alpha = self.alpha * (1 - self.p.g)
                heapq.heappush(self.events, (at + self.p.k_ns, 0))
            else:
                self.t_count += 1
                self.increase()
                heapq.heappush(self.events, (at + self.p.t_ns, 1))

    def increase(self):
        low, high = sorted((self.t_count, self.b_count))
        if low > self.p.f:
            self.rt = min(self.line, self.rt + (low - self.p.f) * self.p.rhai_bps)
        elif high >= self.p.f:
            self.rt = min(self.line, self.rt + self.p.rai_bps)
        self.rc = min(self.line, (self.rt + self.rc) / 2)

    def cnp(self, now):
        self.run_until(now)
        self.rt = self.rc
        self.rc = max(self.rc * (1 - self.alpha / 2), self.p.min_rate_bps)
        self.alpha = (1 - self.p.g) * self.alpha + self.p.g
        self.t_count = self.b_count = self.sent = 0
        self.events = [(now + self.p.k_ns, 0), (now + self.p.t_ns, 1)]
        heapq.heapify(self.events)

    def send(self, nbytes, now):
        self.run_until(now)
        if not self.events:
            return  # before the first CNP nothing is counted
        self.sent += nbytes
        while self.sent >= self.p.bc_bytes:
            self.sent -= self.p.bc_bytes
            self.b_count += 1
            self.increase()


def test_lazy_rp_equals_the_eager_reference_on_2000_random_streams():
    phases = set()
    for seed in range(2000):
        rng = random.Random(seed)
        profile = scaled(PROFILES[("paper", "tuned", "late")[seed % 3]], LINE)
        lazy, eager, now = DcqcnRp(profile, LINE), EagerRp(profile, LINE), 0
        for _ in range(60):
            # Landing exactly on a timer is the interesting case, so do it often.
            if eager.events and rng.random() < 0.3:
                now = max(now, rng.choice(eager.events)[0])
            else:
                now += int(rng.expovariate(1 / (3 * profile.t_ns)))
            what = rng.choices(("cnp", "send", "query"), (1, 6, 3))[0]
            if what == "cnp":
                lazy.on_cnp(now)
                eager.cnp(now)
            elif what == "send":
                nbytes = rng.choice((1082, 1_000_000, 9_999_999, 10_000_000, 25_000_000))
                lazy.on_sent(nbytes, now)
                eager.send(nbytes, now)
            eager.run_until(now)
            got = (lazy.rate_bps(now), *lazy.state())
            want = (eager.rc, eager.rc, eager.rt, eager.alpha, eager.t_count)
            assert got == pytest.approx(want, rel=1e-12, abs=0), f"seed {seed} at {now}"
            low, high = sorted((eager.t_count, eager.b_count))
            phases.add("hyper" if low > 5 else "additive" if high >= 5 else "recovery")
    assert phases == {"recovery", "additive", "hyper"}


def test_one_cnp_per_interval():
    np = DcqcnNp(20_000_000)
    times = [5, 6, 20_000_004, 20_000_005, 30_000_000, 40_000_005]
    assert [np.on_ce(t) for t in times] == [True, False, False, True, False, True]


def test_the_rate_never_falls_below_the_minimum():
    rp = DcqcnRp(scaled(PROFILES["paper"], LINE), LINE)
    for i in range(100):
        rp.on_cnp(i * 1000)
    assert rp.state()[0] == 2_500

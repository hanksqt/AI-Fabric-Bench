"""Phase 9, outside check 3: the simulator meets hand calculations, a paper and the emulator."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping, Sequence
from itertools import combinations
from statistics import fmean

from afb import ROOT
from afb.checks.p1 import fabric
from afb.checks.p3 import pytest_passes
from afb.checks.report import Check
from afb.sim import whatif

FLAGS = "-std=c11 -O2 -Wall -Wextra -Werror"
ECMP = "ecmp-random-q1"
INCASTS = ("nocc", "paper", "tuned")
PFC_INCASTS = [f"sim-pfc-incast{n}-{p}" for n in (2, 4, 7) for p in ("nodcqcn", "paper", "tuned")]
STAR = (2, 4, 8, 16, 32, 64)

type Kpis = dict[str, float]
type Pair = tuple[Kpis, Kpis]  # of the simulator, of the emulator


def pairs(name: str) -> list[Pair]:
    """One pair per seed: a lab run and its replay on the simulator."""
    runs = whatif.lab(name)
    replays = whatif.run_sim(f"sim-xval-{name}", fabric())
    return [(r["kpi"], runs[s]["kpi"]) for s, r in replays.items()]


def slowness(k: Kpis) -> float:
    """The JCT ratio, or what it is at least when the run did not finish."""
    return k["jct_ratio"] if "jct_ratio" in k else k["jct_ratio_above"]


def build() -> tuple[bool, str]:
    made = subprocess.run(["make", "-B", "-s", "sim"], cwd=ROOT, capture_output=True, text=True)
    recipe = subprocess.run(["make", "-Bn", "sim"], cwd=ROOT, capture_output=True, text=True)
    ok = made.returncode == 0 and FLAGS in recipe.stdout
    ok = ok and pytest_passes("tests/unit/test_sim_export.py", 7)
    return ok, f"build/afbsim compiled with {FLAGS}" if ok else f"failed: {made.stderr[-300:]}"


def selftest(*names: str) -> Callable[[], tuple[bool, str]]:
    def check() -> tuple[bool, str]:
        ok, details = True, []
        for name in names:
            run = subprocess.run(
                ["build/afbsim", "--selftest", name], cwd=ROOT, capture_output=True, text=True
            )
            ok = ok and run.returncode == 0 and run.stdout.startswith(f"PASS {name}: ")
            details.append(run.stdout.strip().partition(": ")[2] or run.stderr.strip())
        return ok, "; ".join(details)

    return check


def xval_ecmp() -> tuple[bool, str]:
    gaps = [sim["jct_ratio"] / emu["jct_ratio"] - 1 for sim, emu in pairs(ECMP)]
    good = sum(abs(gap) <= 0.10 for gap in gaps)
    return good == 5, (
        f"{good}/5 {ECMP} runs within 10% of the emulator "
        f"(largest gap {100 * max(gaps, key=abs):+.1f}%)"
    )


def compare(profiles: Mapping[str, tuple[Sequence[Kpis], Sequence[Kpis]]]) -> tuple[bool, str]:
    """Do simulator and lab agree on these {profile: (simulator runs, lab runs)}?

    Runs without an end agree when neither side has one: there is no mean to compare. The order of
    two profiles is only compared when the lab can tell them apart, that is when no seed of one
    lies among the seeds of the other.
    """
    ok, shown = True, []
    ratios = {
        p: tuple([slowness(k) for k in side] for side in both) for p, both in profiles.items()
    }
    for profile, both in profiles.items():
        sim, lab = map(fmean, ratios[profile])
        cut = ["jct_ratio" not in k for side in both for k in side]
        if any(cut):
            ok = ok and all(cut)
            finished = "no run finished" if all(cut) else f"{cut.count(False)} runs finished"
            shown.append(f"{profile} above {sim:.0f} vs above {lab:.0f}, {finished}")
        else:
            ok = ok and abs(sim / lab - 1) <= 0.20
            shown.append(f"{profile} {sim:.3f} vs {lab:.3f}")
    for a, b in combinations(ratios, 2):
        (sim_a, lab_a), (sim_b, lab_b) = ratios[a], ratios[b]
        if max(lab_a) < min(lab_b) or max(lab_b) < min(lab_a):
            ok = ok and (fmean(sim_a) < fmean(sim_b)) == (fmean(lab_a) < fmean(lab_b))
        else:
            shown.append(
                f"{a} and {b} tie in the lab, seeds {min(lab_a):.3f} to {max(lab_a):.3f} and "
                f"{min(lab_b):.3f} to {max(lab_b):.3f}"
            )
    return ok, "; ".join(shown)


def xval_incast() -> tuple[bool, str]:
    profiles = {}
    for profile in INCASTS:
        sim, lab = zip(*pairs(f"incast4-{profile}"), strict=True)
        profiles[profile] = (sim, lab)
    ok, shown = compare(profiles)
    return ok, (
        f"nocc, paper, tuned 4:1 {'' if ok else 'NOT '}within 20% of the emulator and in the same "
        f"order where the lab can tell them apart ({shown})"
    )


def lossless() -> tuple[bool, str]:
    runs = {name: whatif.run_sim(name, fabric()).values() for name in PFC_INCASTS}
    kpis = {name: [r["kpi"] for r in group] for name, group in runs.items()}
    everywhere = sum(k["drops"] for group in kpis.values() for k in group)
    seven = kpis["sim-pfc-incast7-nodcqcn"]
    frames = fmean(k["pause_frames"] for k in seven)
    return everywhere == 0 and frames > 0, (
        f"7:1 with PFC at lab rate: {sum(k['drops'] for k in seven)} drops, "
        f"{frames:.0f} PAUSE frames per run; {everywhere} drops in all "
        f"{sum(map(len, kpis.values()))} PFC incasts"
    )


def victim() -> tuple[None, str]:
    k = whatif.run_sim("sim-victim", fabric())[1]["kpi"]
    v = {label: f"{100 * result['victim_share']:.0f}%" for label, result in k.items()}
    return None, (
        f"victim at {v['nodcqcn-pfc']} of R with PFC, {v['nodcqcn-lossy']} without (Go-Back-N "
        f"under loss); with tuned DCQCN {v['tuned-pfc']} with PFC, {v['tuned-lossy']} without"
    )


def star() -> tuple[None, str]:
    k = [whatif.run_sim(f"sim-star-{n}", fabric())[1]["kpi"] for n in STAR]
    return None, (
        f"PAUSE/s per hop at 40 Gbps for N = {', '.join(map(str, STAR))}: "
        f"{', '.join(f'{x["pause_per_s"]:.0f}' for x in k)} "
        f"(paused {', '.join(f'{100 * x["paused_share"]:.0f}%' for x in k)}, "
        f"{sum(x['drops'] for x in k)} drops)"
    )


CHECKS: list[Check] = [
    ("sim.build", build),
    ("outside.pfc_single_link", selftest("pfc_single_link")),
    ("sim.pfc_incast_2to1", selftest("pfc_incast_2to1", "pfc_refresh")),
    ("outside.parking_lot", selftest("pfc_parking_lot")),
    ("sim.headroom_bound", selftest("headroom_bound")),
    ("sim.dcqcn_golden", selftest("dcqcn_golden")),
    ("xval.ecmp", xval_ecmp),
    ("xval.incast", xval_incast),
    ("pfc.lossless", lossless),
    ("pfc.victim", victim),
    ("pfc.star", star),
]

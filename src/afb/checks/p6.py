"""Phase 6, outside check 2: an uncongested ring takes the time the theory gives it."""

from __future__ import annotations

from typing import Any

from afb.checks.p1 import fabric
from afb.checks.p3 import pytest_passes
from afb.checks.report import Check
from afb.kpi.stats import spread
from afb.lab.tc import FRAME
from afb.orchestrate.run import ensure, load_scenario, reused


def unit_schedule() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_schedule.py", 16)
    return ok, (
        f"ring-rail 0, ring-flat 4, alltoall 24 spine flows{'' if ok else ' NOT confirmed'} "
        "(Section 2.2 tables)"
    )


def unit_kpi() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_kpi.py tests/unit/test_validate.py", 34)
    return ok, (
        f"4 MiB ring roofline 0.6216 s at 100 Mbit/s{'' if ok else ' NOT confirmed'} "
        "(0.6205 s when ACKs leave on the other port, as here); JFI, MMR, busbw examples"
    )


def baseline() -> dict[int, dict[str, Any]]:
    return ensure(load_scenario("ring-rail", fabric()))


def kpis() -> list[dict[str, Any]]:
    return [r["kpi"] for r in baseline().values() if r["valid"]]


def runs_valid() -> tuple[bool, str]:
    runs = baseline()
    bad = [f"seed {s}: {'; '.join(r['reasons'])}" for s, r in runs.items() if not r["valid"]]
    detail = f"{len(runs) - len(bad)}/{len(runs)} ring-rail runs passed every validity gate"
    detail += reused(runs.values())
    return not bad, " ".join([detail, *bad])


def ring_theory() -> tuple[bool, str]:
    ratios = [k["jct_ratio"] for k in kpis()]
    mean = spread(ratios)["mean"]
    n = len(kpis()[0]["jct_s"])
    # Three decimals, as printed: links and clocks agree to about 0.01%, no better.
    return len(ratios) == 5 and n == 100 and 1.0 <= round(mean, 3) <= 1.05, (
        f"JCT ratio mean {mean:.3f} over seeds 1 to 5 x {n} iterations (window 1.00 to 1.05)"
    )


def ring_tail() -> tuple[bool, str]:
    worst = max(max(k["jct_s"]) / k["roofline_s"] for k in kpis())
    return worst <= 1.08, f"largest single iteration ratio {worst:.3f} (limit 1.08)"


def no_spine() -> tuple[bool, str]:
    uplinks = [n for k in kpis() for leaf in k["uplinks"].values() for n in leaf["bytes"]]
    data = sum(n // FRAME * FRAME for n in uplinks)
    return data == 0, (
        f"{data} data bytes crossed any spine during ring-rail "
        f"({sum(uplinks)} bytes of neighbour discovery in 5 runs)"
    )


def clean() -> tuple[bool, str]:
    marks, drops = (sum(sum(k[name].values()) for k in kpis()) for name in ("ecn_marks", "drops"))
    resent = sum(k["agents"]["retx_packets"] for k in kpis())
    return marks == drops == resent == 0, (
        f"{marks} ECN marks, {drops} drops, {resent} retransmits in ring-rail"
    )


def variation() -> tuple[None, str]:
    s = spread([k["jct"]["mean"] for k in kpis()])
    return None, f"CV of mean JCT across seeds {100 * s['cv']:.2f}%"


CHECKS: list[Check] = [
    ("unit.schedule", unit_schedule),
    ("unit.kpi", unit_kpi),
    ("runs.valid", runs_valid),
    ("outside.ring_theory", ring_theory),
    ("outside.ring_tail", ring_tail),
    ("rail.no_spine", no_spine),
    ("rail.clean", clean),
    ("spread", variation),
]

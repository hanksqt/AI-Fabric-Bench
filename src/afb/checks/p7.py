"""Phase 7: ECMP collisions cost what the fluid model says for the paths each run really took."""

from __future__ import annotations

import random
from collections import defaultdict
from functools import cache
from statistics import fmean
from typing import Any

from afb.checks.p1 import fabric
from afb.checks.p6 import kpis as baseline_kpis
from afb.checks.report import Check
from afb.lab.probe import FIRST_SPORT, SPORTS, probe
from afb.orchestrate.run import ensure, load_scenario, reused

PORTS_PER_GPU = 80
QPS = {1: "ecmp-random-q1", **{q: f"ecmp-random-q{q}" for q in (2, 4, 8, 16)}}
WITH_CC = ("ecmp-random-q1-paper", "ecmp-random-q1-tuned")
ALL_TO_ALL = ("a2a-1to1-random", "a2a-2to1-random", "a2a-2to1-aware")
SCENARIOS = (*QPS.values(), "ecmp-worst", "ecmp-aware", *WITH_CC, *ALL_TO_ALL)

type Record = dict[str, Any]


@cache
def runs() -> dict[str, list[Record]]:
    return {name: list(ensure(load_scenario(name, fabric())).values()) for name in SCENARIOS}


def valid(name: str) -> list[Record]:
    return [r["kpi"] for r in runs()[name] if r["valid"]]


def ratios(name: str) -> list[float]:
    return [k["jct_ratio"] for k in valid(name)]


def probe_map() -> tuple[bool, str]:
    f, rng = fabric(), random.Random(7)
    wanted = []
    for gpu in f.gpus:
        far = [g.rank for g in f.gpus if f.path(gpu.rank, g.rank) == "spine"]
        ports = rng.sample(range(FIRST_SPORT, FIRST_SPORT + SPORTS), PORTS_PER_GPU)
        wanted += [(gpu.rank, far[i % len(far)], port) for i, port in enumerate(ports)]
    first, second = probe(f, wanted), probe(f, wanted)
    seen = defaultdict(set)
    for (src, _, _), spine in first.items():
        seen[f.gpus[src].leaf].add(spine)
    fewest = min(len(seen[leaf.name]) for leaf in f.leaves)
    same = sum(second.get(key) == spine for key, spine in first.items())
    return len(first) == len(wanted) == same and fewest == 4, (
        f"{len(first)} source ports probed, {fewest}/4 spines seen from each leaf, "
        f"a second probe agrees {100 * same / len(wanted):.4g}%"
    )


def runs_valid() -> tuple[bool, str]:
    records = [r for group in runs().values() for r in group]
    bad = [f"{r['run_id']}: {'; '.join(r['reasons'][:2])}" for r in records if not r["valid"]]
    detail = f"{len(records) - len(bad)}/{len(records)} ECMP runs valid{reused(records)}"
    return len(records) == 123 and not bad, " ".join([detail, *bad])


def fluid_match() -> tuple[bool, str]:
    off = [abs(k["jct_ratio"] / k["fluid_ratio"] - 1) for k in valid(QPS[1])]
    good = sum(x <= 0.10 for x in off)
    return good == 20, (
        f"{good}/20 ecmp-random-q1 runs within 10% of their own fluid prediction "
        f"(largest gap {100 * max(off):.1f}%)"
    )


def worst() -> tuple[bool, str]:
    mean = fmean(ratios("ecmp-worst"))
    return 3.6 <= mean <= 4.4, f"ratio {mean:.2f} (window 3.6 to 4.4)"


def aware() -> tuple[bool, str]:
    mean, rail = fmean(ratios("ecmp-aware")), fmean(k["jct_ratio"] for k in baseline_kpis())
    return abs(mean / rail - 1) <= 0.03, f"ratio {mean:.3f}, within 3% of ring-rail {rail:.3f}"


def qp_scaling() -> tuple[bool, str]:
    means = [fmean(ratios(name)) for name in QPS.values()]
    falls = all(b <= a + 0.05 for a, b in zip(means, means[1:], strict=False))
    return falls and means[-1] < means[0], (
        f"mean ratio falls with Q, {' '.join(f'{m:.2f}' for m in means)} for Q = "
        f"{' '.join(map(str, QPS))} (each at most the previous + 0.05)"
    )


def counters() -> tuple[bool, str]:
    def agrees(kpi: Record) -> bool:
        used = [u for u in kpi["uplinks"].values() if u["planned_mmr"]]
        return bool(used) and all(
            abs(u[name] / u[f"planned_{name}"] - 1) <= 0.02 for u in used for name in ("mmr", "jfi")
        )

    all_kpis = [k for name in SCENARIOS for k in valid(name)]
    good = sum(map(agrees, all_kpis))
    return good == 123, (
        f"uplink MMR and JFI from byte counters within 2% of the probe map prediction "
        f"in {good}/123 runs"
    )


def random_hashing() -> tuple[None, str]:
    k1 = valid(QPS[1])
    clean = sum(k["fluid_ratio"] == 1 for k in k1)
    return None, (
        f"mean ratio {fmean(ratios(QPS[1])):.2f} over {len(k1)} seeds (predicted 2.125; "
        f"{fmean(k['fluid_ratio'] for k in k1):.2f} for the paths these seeds drew), "
        f"no collision in {clean}/{len(k1)} seeds (predicted 9.4%)"
    )


def all_to_all() -> tuple[None, str]:
    one, two, even = (f"{fmean(ratios(name)):.2f}" for name in ALL_TO_ALL)
    return None, (
        f"1:1 random {one}, 2:1 random {two}, 2:1 aware {even} (predicted 1.023, 1.80, 1.00; "
        "the spec's 1.333 needs 4 flows on one uplink, a balanced leaf has 3)"
    )


def with_cc() -> tuple[None, str]:
    plain, paper, tuned = (f"{fmean(ratios(name)):.2f}" for name in (QPS[1], *WITH_CC))
    return None, f"ring-flat random mean ratio nocc-deep {plain}, paper {paper}, tuned {tuned}"


CHECKS: list[Check] = [
    ("probe.map", probe_map),
    ("runs.valid", runs_valid),
    ("ecmp.fluid_match", fluid_match),
    ("ecmp.worst", worst),
    ("ecmp.aware", aware),
    ("ecmp.qp_scaling", qp_scaling),
    ("ecmp.counters", counters),
    ("ecmp.random", random_hashing),
    ("a2a", all_to_all),
    ("ecmp.with_cc", with_cc),
]

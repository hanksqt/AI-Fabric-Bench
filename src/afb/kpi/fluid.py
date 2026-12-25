"""How much longer a step takes when its flows share links, by max-min fair sharing."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from itertools import product
from operator import itemgetter
from statistics import fmean

from afb.collectives.schedule import RANKS, Scenario, ring_order
from afb.lab.gen import Fabric
from afb.lab.probe import Qp

type Link = Hashable
type Flow = tuple[float, tuple[Link, ...]]  # (bytes, links it crosses)


def fair_rates(flows: Sequence[tuple[Link, ...]], caps: Mapping[Link, float]) -> list[float]:
    """Max-min fair rate per flow: fill all equally, freeze those on the first full link."""
    rates = [0.0] * len(flows)
    left = {link: caps[link] for path in flows for link in path}
    active = set(range(len(flows)))
    while active:
        users = {link: [i for i in active if link in flows[i]] for link in left}
        share, full = min(((left[k] / len(u), k) for k, u in users.items() if u), key=itemgetter(0))
        for i in users[full]:
            rates[i] = share
            active.remove(i)
            for used in flows[i]:
                left[used] -= share
        del left[full]
    return rates


def finish_time(flows: Sequence[Flow], caps: Mapping[Link, float]) -> float:
    """When the last flow ends if all start at 0 and shares are redrawn at every finish."""
    todo = [(float(size), path) for size, path in flows]
    now = 0.0
    while todo:
        rates = fair_rates([path for _, path in todo], caps)
        step = min(size / rate for (size, _), rate in zip(todo, rates, strict=True))
        now += step
        rest = [(size - rate * step, path) for (size, path), rate in zip(todo, rates, strict=True)]
        todo = [(size, path) for size, path in rest if size > 1e-9]
    return now


def step_flows(scn: Scenario) -> list[Qp]:
    """The (src, dst, q) subflows that are on the wire together."""
    ranks = range(RANKS)
    if scn.collective == "ring_allreduce":
        ring = ring_order(scn.order, ranks)
        pairs = [(r, ring[(i + 1) % RANKS]) for i, r in enumerate(ring)]
    elif scn.collective == "alltoall":
        pairs = [(a, b) for a in ranks for b in ranks if a != b]
    else:
        raise ValueError(f"no fluid model for {scn.collective}")
    return [(a, b, q) for a, b in pairs for q in range(scn.qps_per_flow)]


def predict_ratio(scn: Scenario, spines: Mapping[Qp, tuple[str, ...]], fabric: Fabric) -> float:
    """Step time over the time the NICs alone would need, given the spines of every subflow."""
    caps: dict[Link, float] = {}
    flows: list[Flow] = []
    nics: list[Flow] = []  # the same flows in a fabric without inner bottlenecks
    for src, dst, q in step_flows(scn):
        kind = fabric.path(src, dst)
        if kind == "nvlink":
            ends: tuple[Link, ...] = (("nvlink", src),)
            caps[ends[0]] = float(fabric.nvlink_factor)
        else:
            ends = (("tx", src), ("rx", dst))
            caps |= dict.fromkeys(ends, 1.0)
        nics.append((1.0, ends))
        if kind != "spine":
            flows.append((1.0, ends))
            continue
        used = spines[src, dst, q]
        for spine in used:  # a sprayed subflow is one equal part per spine
            inner = (
                ("up", fabric.gpus[src].leaf, spine),
                ("down", spine, fabric.gpus[dst].leaf),
            )
            caps |= dict.fromkeys(inner, 1.0 / scn.oversub)
            flows.append((1.0 / len(used), ends + inner))
    return finish_time(flows, caps) / finish_time(nics, caps)


DRAWS = 1000


def expected_ratio(scn: Scenario, fabric: Fabric) -> tuple[float, str]:
    """What the model expects before anybody knows the paths, and how that was worked out."""
    crossing = [qp for qp in step_flows(scn) if fabric.path(*qp[:2]) == "spine"]
    names = [s.name for s in fabric.spines]
    if scn.sport_mode == "spray":
        return predict_ratio(scn, dict.fromkeys(crossing, tuple(names)), fabric), "exact"
    if scn.sport_mode != "random" or not crossing:
        turn: Counter[str] = Counter()  # aware: every leaf deals its flows out one by one
        spines = {}
        for qp in crossing:
            leaf = fabric.gpus[qp[0]].leaf
            spines[qp] = (names[turn[leaf] % len(names) if scn.sport_mode == "aware" else 0],)
            turn[leaf] += 1
        return predict_ratio(scn, spines, fabric), "exact"
    paths = [(name,) for name in names]
    if len(names) ** len(crossing) <= DRAWS:
        draws, source = list(product(paths, repeat=len(crossing))), "exact, all outcomes"
    else:
        rng = random.Random(0)
        draws = [tuple(rng.choices(paths, k=len(crossing))) for _ in range(DRAWS)]
        source = f"Monte Carlo, {DRAWS} draws"
    ratios = [predict_ratio(scn, dict(zip(crossing, d, strict=True)), fabric) for d in draws]
    return fmean(ratios), source

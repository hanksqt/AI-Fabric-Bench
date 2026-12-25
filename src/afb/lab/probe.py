"""Source ports for the QPs, and the spines they hash to (spec Section 3.5)."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor

from afb.lab.calibrate import finish, start_module
from afb.lab.gen import Fabric

type Qp = tuple[int, int, int]  # (source rank, destination rank, QP index)
type ProbeMap = dict[tuple[int, int, int], str]  # (source rank, destination rank, port): spine

FIRST_SPORT = 49152
SPORTS = 16384
CANDIDATES = 32
UPLINKS = 4


def probe(fabric: Fabric, wanted: Iterable[tuple[int, int, int]]) -> ProbeMap:
    """Send a TTL 2 probe for every (src, dst, source port); the spine it dies at answers."""
    spine_of = {k.spine_ip: k.spine for k in fabric.fabric_links}
    rank_of = {g.ip: g.rank for g in fabric.gpus}
    by_src: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for src, dst, port in wanted:
        by_src[src].append((fabric.gpus[dst].ip, port))

    def one(src: int) -> ProbeMap:
        gpu = fabric.gpus[src]
        proc = start_module(gpu.name, "afb.agent.probe", gpu.ip, stdin=True)
        out = finish(gpu.name, proc, 60, json.dumps(by_src[src]))
        return {(src, rank_of[dst], port): spine_of[ip] for dst, port, ip in json.loads(out)}

    found: ProbeMap = {}
    with ThreadPoolExecutor(max(1, len(by_src))) as pool:
        for part in pool.map(one, by_src):
            found |= part
    return found


def draw(qps: Sequence[Qp], count: int, seed: int) -> dict[Qp, list[int]]:
    """count seeded source ports per QP; no port appears twice on one GPU."""
    rng = random.Random(seed)
    used: dict[int, set[int]] = defaultdict(set)
    drawn: dict[Qp, list[int]] = {}
    for qp in qps:
        drawn[qp] = []
        while len(drawn[qp]) < count:
            port = FIRST_SPORT + rng.randrange(SPORTS)
            if port not in used[qp[0]]:
                used[qp[0]].add(port)
                drawn[qp].append(port)
    return drawn


def candidates(mode: str, qps: Sequence[Qp], seed: int) -> dict[Qp, list[int]]:
    """The ports to probe before choose_sports can decide."""
    return draw(qps, 1 if mode == "random" else CANDIDATES, seed)


def spray_sports(ports: Mapping[Qp, Sequence[int]], probe_map: ProbeMap) -> dict[Qp, list[int]]:
    """One source port per spine for every QP, or the first drawn if it crosses no spine."""
    chosen = {}
    for qp, drawn in ports.items():
        found: dict[str, int] = {}
        for port in drawn:
            if spine := probe_map.get((qp[0], qp[1], port)):
                found.setdefault(spine, port)
        if found and len(found) < UPLINKS:
            raise RuntimeError(f"QP {qp} only reaches {', '.join(sorted(found))}")
        chosen[qp] = [found[k] for k in sorted(found)] or [drawn[0]]
    return chosen


def choose_sports(
    mode: str, ports: Mapping[Qp, Sequence[int]], probe_map: ProbeMap, fabric: Fabric
) -> dict[Qp, int]:
    """One source port per QP. QPs that cross no spine are not in the probe map.

    random: the first drawn port, wherever it goes.
    aware: spread the QPs of a leaf evenly over its uplinks.
    worst: put all QPs of a leaf on one spine, the lowest numbered one they can all reach.
    """
    reach: dict[Qp, dict[str, int]] = {}  # spine: first port that leads there
    for qp, drawn in ports.items():
        reach[qp] = {}
        for port in drawn:
            spine = probe_map.get((qp[0], qp[1], port))
            if spine is not None:
                reach[qp].setdefault(spine, port)
    if mode == "random":
        return {qp: drawn[0] for qp, drawn in ports.items()}

    crossing: dict[str, list[Qp]] = defaultdict(list)
    for qp in ports:
        if reach[qp]:
            crossing[fabric.gpus[qp[0]].leaf].append(qp)
    chosen = {qp: drawn[0] for qp, drawn in ports.items()}
    for leaf, qps in crossing.items():
        if mode == "worst":
            common = set.intersection(*(set(reach[qp]) for qp in qps))
            if not common:
                raise RuntimeError(f"{leaf}: no spine that all {len(qps)} QPs can reach")
            chosen |= {qp: reach[qp][min(common)] for qp in qps}
            continue
        if mode != "aware":
            raise ValueError(f"unknown source port mode {mode!r}")
        load = {k.spine: 0 for k in fabric.leaf_ports(leaf)[0]}
        limit = -(-len(qps) // UPLINKS)
        for qp in qps:
            spine = min(reach[qp], key=lambda s: (load[s], s))
            if load[spine] >= limit:
                raise RuntimeError(f"{leaf}: QP {qp} only reaches spines that are full")
            load[spine] += 1
            chosen[qp] = reach[qp][spine]
    return chosen

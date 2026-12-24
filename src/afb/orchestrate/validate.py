"""Was this run spoiled by the CPU or by the emulator? Such a run never enters a KPI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

MAX_LAG_NS = 5_000_000
MIN_IDLE = 0.15


class Verdict(NamedTuple):
    valid: bool
    reasons: list[str]


def load_run(folder: Path) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """(run.json, {rank: result}) of a run."""
    ranks = (json.loads(p.read_text()) for p in sorted(folder.glob("rank*.json")))
    return json.loads((folder / "run.json").read_text()), {r["rank"]: r for r in ranks}


def validate(folder: Path) -> Verdict:
    run, ranks = load_run(folder)
    reasons = []
    for r, result in ranks.items():
        reasons += [f"rank {r}: {error}" for error in result["errors"]]
        if (lag := result.get("max_loop_lag_ns", 0)) > MAX_LAG_NS:
            reasons.append(f"rank {r} loop lag {lag / 1e6:.1f} ms, limit {MAX_LAG_NS / 1e6:g}")
        if n := result.get("icrc_errors", 0):
            reasons.append(f"rank {r}: {n} ICRC errors")
        if n := result.get("malformed", 0):
            reasons.append(f"rank {r}: {n} malformed packets")

    before, after = run["counters_before"], run["counters_after"]
    for node, ports in after["queues"].items():
        for dev, queues in ports.items():
            for name, queue in queues.items():
                lost = queue["drops"] - before["queues"][node][dev][name]["drops"]
                if lost and (name == "control" or node.startswith("gpu")):
                    reasons.append(f"{node} {dev} dropped {lost} {name} packets")
    for node, udp in after["udp"].items():
        for key in ("RcvbufErrors", "SndbufErrors"):
            if n := udp[key] - before["udp"][node][key]:
                reasons.append(f"{node} {key} rose by {n}")
    if run["host_cpu_idle"] < MIN_IDLE:
        reasons.append(f"host CPU idle {run['host_cpu_idle']:.0%}, need {MIN_IDLE:.0%}")
    for leaf, width in run["ecmp_width"].items():
        if width != 4:
            reasons.append(f"{leaf} has {width} ECMP next hops after the run, not 4")
    return Verdict(not reasons, reasons)

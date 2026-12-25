"""Was this run spoiled by the CPU or by the emulator? Such a run never enters a KPI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

from afb.kpi.metrics import uplink_plan
from afb.lab.gen import load_fabric
from afb.lab.tc import FRAME

MAX_LAG_NS = 5_000_000
MIN_IDLE = 0.15
MAX_STRAY = 0.02  # of what the busiest leaf sends up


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
    reasons += stray_uplinks(run, ranks)
    return Verdict(not reasons, reasons)


def did_not_finish(run: dict[str, Any], reasons: list[str]) -> bool:
    """Every other gate passed, but the senders were still resending when the time limit came.

    Without congestion control that is a result: the incast collapsed. Such a run has no completion
    time and enters no mean. With any other profile, or without drops, a hung run is a fault.
    """
    if run["scenario"]["cc_profile"] != "nocc" or not reasons:
        return False
    before, after = run["counters_before"]["queues"], run["counters_after"]["queues"]
    dropped = any(
        ports[dev]["data"]["drops"] > before[node][dev]["data"]["drops"]
        for node, ports in after.items()
        for dev in ports
    )
    return dropped and all(": timed out: " in reason for reason in reasons)


def stray_uplinks(run: dict[str, Any], ranks: dict[int, dict[str, Any]]) -> list[str]:
    """Uplinks whose data bytes are not what the probe map says, so probes and data differ."""
    fabric = load_fabric()
    plan = uplink_plan(run, ranks, fabric)
    total = max(sum(n for (up, _), n in plan.items() if up == leaf.name) for leaf in fabric.leaves)
    if not total:
        return []
    reasons = []
    for k in fabric.fabric_links:
        then, now = (
            run[when]["queues"][k.leaf][k.leaf_if]["data"]
            for when in ("counters_before", "counters_after")
        )
        # What the full uplink queue dropped was sent there too.
        came = now["bytes"] - then["bytes"] + (now["drops"] - then["drops"]) * FRAME
        want = plan[k.leaf, k.spine]
        if abs(came - want) > MAX_STRAY * total:
            reasons.append(f"{k.leaf} to {k.spine} got {came} data bytes, the probes say {want}")
    return reasons

"""Phase 5: DCQCN follows the spec to the last operation, and switch and receivers agree."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from afb.checks.p1 import fabric
from afb.checks.p3 import pytest_passes
from afb.checks.report import Check
from afb.kpi.metrics import per_qp
from afb.lab.frrjson import require_nodes
from afb.orchestrate.run import load_scenario, run
from afb.orchestrate.validate import load_run

TESTS = "tests/unit/test_dcqcn.py"


def unit_golden() -> tuple[bool, str]:
    ok = pytest_passes(f"{TESTS} -k trace", 2)
    return ok, f"{'7/7' if ok else 'not all'} rows of the Phase 5 hand trace"


def unit_eager() -> tuple[bool, str]:
    ok = pytest_passes(f"{TESTS} -k eager", 1)
    count = "2000/2000" if ok else "not all of 2000"
    return ok, f"lazy RP equals the eager reference on {count} seeded streams"


def unit_scaling() -> tuple[bool, str]:
    ok = pytest_passes(f"{TESTS} -k scaled", 2)
    return ok, (
        f"paper at 100 Mbit/s {'gives' if ok else 'does NOT give'} K = T = 22 ms, N = 20 ms, "
        "R_AI = 100 kbit/s, R_HAI = 1 Mbit/s"
    )


type Run = tuple[dict[str, Any], dict[int, dict[str, Any]]]


def one_run(name: str, seed: int) -> Run:
    require_nodes(fabric().nodes)
    # A name of its own, because this check measures every time and the report must not change.
    folder: Path = run(load_scenario(name, fabric()), seed, prefix="check-")
    record, results = load_run(folder)
    if not record["valid"]:
        raise RuntimeError("; ".join(record["reasons"]))
    return record, results


@cache
def check_run() -> Run:
    return one_run("dcqcn-check-2to1", 1)


def ecn_accounting() -> tuple[bool, str]:
    record, results = check_run()
    before, after = (
        record[k]["queues"]["leaf0"]["eth5"]["data"] for k in ("counters_before", "counters_after")
    )
    marked = after["marked"] - before["marked"]
    ce = sum(r["ce_seen"] for _, r in per_qp(results))
    lost = sum(
        record["counters_after"]["udp"]["gpu00"][k] - record["counters_before"]["udp"]["gpu00"][k]
        for k in ("RcvbufErrors", "InErrors")
    )
    return marked == ce > 0 and lost == 0, f"leaf0 eth5 marked {marked}, CE seen by gpu00 {ce}"


def cnp_accounting() -> tuple[bool, str]:
    _, results = check_run()
    pairs = list(per_qp(results))
    sent, received = sum(r["cnps_sent"] for _, r in pairs), sum(q["cnps_rx"] for q, _ in pairs)
    spacing = min(
        b - a for _, r in pairs for a, b in zip(r["cnp_times"], r["cnp_times"][1:], strict=False)
    )
    interval = 20_000_000 * 100_000_000 // check_run()[0]["rate_bps"]
    return sent == received > 0 and spacing >= interval, (
        f"{sent} CNPs sent, {received} received, smallest spacing per QP {spacing / 1e6:.1f} ms "
        f"(at least {interval / 1e6:g} ms)"
    )


def rp_reaction() -> tuple[bool, str]:
    record, results = check_run()
    logs = [q["cnp_log"] for q, _ in per_qp(results)]
    good = sum(bool(log) and all(after < before for _, before, after in log) for log in logs)
    median = record["kpi"]["ce_to_rate_cut_median_ns"]
    return good == len(logs) == 2, (
        f"{good}/{len(logs)} senders cut their rate after every CNP; "
        f"CE-to-rate-cut median {(median or 0) / 1e6:.2f} ms recorded in run.json"
    )


def converge(profile: str) -> tuple[None, str]:
    name = f"converge-{profile}"
    scn = load_scenario(name, fabric())
    times = [one_run(name, seed)[0]["kpi"]["convergence_s"] for seed in scn.seeds]
    limit = (scn.duration_ms - scn.join_ms) / 1000
    shown = ", ".join("never" if t is None else f"{t:.1f} s" for t in times)
    return None, f"{shown} to within 10% of fair share (seeds 1 to 3, watched for {limit:g} s)"


CHECKS: list[Check] = [
    ("unit.golden", unit_golden),
    ("unit.eager", unit_eager),
    ("unit.scaling", unit_scaling),
    ("ecn.accounting", ecn_accounting),
    ("cnp.accounting", cnp_accounting),
    ("rp.reaction", rp_reaction),
    ("converge.paper", lambda: converge("paper")),
    ("converge.tuned", lambda: converge("tuned")),
]

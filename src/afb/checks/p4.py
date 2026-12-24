"""Phase 4: messages move at line rate, and Go-Back-N repairs a lossy queue."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from typing import Any

from afb.checks.p1 import fabric
from afb.checks.p3 import pytest_passes
from afb.checks.report import Check
from afb.collectives.schedule import Transfer
from afb.lab import counters, tc
from afb.lab.calibrate import current_rate, nic_drops, socket_errors
from afb.lab.frrjson import NodeCommandError, docker_exec, require_nodes
from afb.orchestrate.run import execute, make_job, qp_table

MIB = 1 << 20
SPORT = 50_000
TRANSPORT_TESTS = 24
SMALL_QUEUE = 20_000
MESSAGES = 8


def unit_transport() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_transport.py", TRANSPORT_TESTS)
    return ok, f"{TRANSPORT_TESTS if ok else 'not all'} transport tests passed"


def unit_stdlib_only() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_stdlib_only.py -k agent", 1)
    only = "only the standard library" if ok else "something outside the standard library"
    return ok, f"agent imports {only} (sampler joins in Phase 6)"


type Results = dict[int, dict[str, Any]]


def errors(results: Results) -> list[str]:
    return [f"rank{r}: {e}" for r, result in results.items() for e in result["errors"]]


@dataclass(frozen=True)
class Transfer32:
    ratio: float
    retransmits: str  # "0", or the count with its cause
    spines: str
    results: Results


@dataclass(frozen=True)
class Lossy:
    drops: int
    results: Results


@dataclass(frozen=True)
class Lab:
    transfers: dict[tuple[str, str], Transfer32]
    lossy: Lossy
    socket_errors: int
    nic_drops: int


def one_transfer(src: str, dst: str) -> Transfer32:
    f, rate = fabric(), current_rate()
    a, b = f.gpu(src), f.gpu(dst)
    transfers = [Transfer(0, a.rank, b.rank, 32 * MIB)]
    qps = qp_table(f, transfers, rate, lambda s, d, q: SPORT)
    uplinks = f.leaf_ports(a.leaf)[0]
    before = counters.link_stats(a.leaf)
    results = execute(f, make_job(f"p4-{src}-{dst}", transfers, qps, rate, 30))
    after = counters.link_stats(a.leaf)
    if errors(results):
        raise RuntimeError("; ".join(errors(results)))
    sent = {
        k.spine: after[k.leaf_if]["tx"]["bytes"] - before[k.leaf_if]["tx"]["bytes"] for k in uplinks
    }
    start, end = results[a.rank]["sent"][0][1], results[b.rank]["received"][0][1]
    wire_bytes = 32768 * tc.FRAME + 16 + 4
    ((sender, receiver),) = per_qp(results)
    retransmits = str(sender["retx_packets"])
    if sender["retx_packets"]:
        lost = sender["tx_packets"] - receiver["rx_packets"]
        retransmits += f" ({lost} lost, {receiver['ooo_drops']} out of order)"
    return Transfer32(
        ratio=(end - start) / (wire_bytes * 8e9 / qps[0]["line_bps"]),
        retransmits=retransmits,
        spines=" ".join(spine for spine, n in sent.items() if n > 16 * MIB),
        results=results,
    )


def two_into_a_small_buffer() -> Lossy:
    """gpu20 and gpu30 send to gpu10 at once, through a 20,000 byte queue at leaf0."""
    f, rate = fabric(), current_rate()
    target = f.gpu("gpu10")
    queue = f"dev {target.leaf_if} parent 1:20 handle 20: bfifo limit {SMALL_QUEUE}"
    out = docker_exec(target.leaf, ["tc", "qdisc", "replace", *queue.split()])
    if out.returncode != 0:
        raise NodeCommandError(f"{target.leaf}: {out.stderr.strip()}")

    def dropped() -> int:
        stats = counters.qdisc_stats(target.leaf)
        port = [q for q in stats if q["dev"] == target.leaf_if and q.get("parent") == "1:20"]
        if len(port) != 1 or port[0]["options"].get("limit") != SMALL_QUEUE:
            raise RuntimeError(f"{target.leaf} {target.leaf_if} has no {SMALL_QUEUE} byte queue")
        return int(port[0]["drops"])

    senders = [f.gpu("gpu20").rank, f.gpu("gpu30").rank]
    transfers = [
        Transfer(i * MESSAGES + n, rank, target.rank, MIB, iteration=n)
        for i, rank in enumerate(senders)
        for n in range(MESSAGES)
    ]
    qps = qp_table(f, transfers, rate, lambda s, d, q: SPORT + s)
    before = dropped()
    results = execute(f, make_job("p4-loss", transfers, qps, rate, 60))
    return Lossy(dropped() - before, results)


@cache
def lab() -> Lab:
    f = fabric()
    require_nodes(f.nodes)
    tc.apply(f, "nocc", current_rate())  # also zeroes the NIC drop counters
    errors_before = socket_errors(f)
    try:
        transfers = {
            pair: one_transfer(*pair)
            for pair in (("gpu00", "gpu10"), ("gpu01", "gpu10"), ("gpu00", "gpu01"))
        }
        lossy = two_into_a_small_buffer()
        return Lab(transfers, lossy, socket_errors(f) - errors_before, nic_drops(f))
    finally:
        tc.apply(f, "nocc", current_rate())


def same_leaf() -> tuple[bool, str]:
    x = lab().transfers["gpu00", "gpu10"]
    ok = x.ratio <= 1.02 and x.retransmits == "0" and not x.spines
    return ok, (
        f"32 MiB gpu00 to gpu10, time ratio {x.ratio:.4f} (limit 1.02), {x.retransmits} retransmits"
    )


def spine() -> tuple[bool, str]:
    x = lab().transfers["gpu01", "gpu10"]
    ok = x.ratio <= 1.02 and x.retransmits == "0" and len(x.spines.split()) == 1
    return ok, (
        f"32 MiB gpu01 to gpu10 via {x.spines or 'no spine'}, time ratio {x.ratio:.4f} "
        f"(limit 1.02), {x.retransmits} retransmits"
    )


def nvlink() -> tuple[bool, str]:
    x = lab().transfers["gpu00", "gpu01"]
    ok = x.ratio <= 1.03 and x.retransmits == "0" and not x.spines
    return ok, f"32 MiB gpu00 to gpu01, time ratio {x.ratio:.4f} against 2 x R (limit 1.03)"


def per_qp(results: Results) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
    """(requester, responder) counters of every QP."""
    responders = {
        (q["src"], q["dst"], q["q"]): q for r in results.values() for q in r.get("responders", [])
    }
    for result in results.values():
        for q in result.get("requesters", []):
            yield q, responders[q["src"], q["dst"], q["q"]]


def recovery() -> tuple[bool, str]:
    x = lab().lossy
    wanted = 2 * MESSAGES
    done = sum(len(r.get("received", [])) for r in x.results.values())
    naks = sum(q["naks_rx"] for q, _ in per_qp(x.results))
    problems = errors(x.results)
    ok = x.drops > 0 and naks > 0 and done == wanted and not problems
    return ok, (
        f"2:1 into a {SMALL_QUEUE} byte buffer: {x.drops} drops, {naks} NAKs, "
        f"{done}/{wanted} messages complete and {problems[0] if problems else 'correct'}"
    )


def accounting() -> tuple[bool, str]:
    x = lab().lossy
    lost = [(q["tx_packets"] - r["rx_packets"], q["retx_packets"]) for q, r in per_qp(x.results)]
    icrc = sum(r.get("icrc_errors", 0) + r.get("malformed", 0) for r in x.results.values())
    missing = sum(n for n, _ in lost)
    ok = len(lost) == 2 and all(retx >= n for n, retx in lost) and icrc == 0 and missing == x.drops
    if ok:
        return True, "retransmitted packets >= drops on every QP, 0 ICRC errors"
    return False, f"(lost, retransmitted) per QP {lost}, tc drops {x.drops}, {icrc} ICRC errors"


def health() -> tuple[bool, str]:
    x = lab()
    results = [t.results for t in x.transfers.values()] + [x.lossy.results]
    lag = max(r["max_loop_lag_ns"] for run in results for r in run.values()) / 1e6
    ok = lag <= 5 and x.socket_errors == 0 and x.nic_drops == 0
    return ok, (
        f"max loop lag {lag:.1f} ms (limit 5), {x.socket_errors} socket buffer errors, "
        f"{x.nic_drops} NIC drops"
    )


CHECKS: list[Check] = [
    ("unit.transport", unit_transport),
    ("unit.stdlib_only", unit_stdlib_only),
    ("xfer.same_leaf", same_leaf),
    ("xfer.spine", spine),
    ("xfer.nvlink", nvlink),
    ("loss.recovery", recovery),
    ("loss.accounting", accounting),
    ("health", health),
]

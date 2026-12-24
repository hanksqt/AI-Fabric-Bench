"""KPIs computed from what the agents and the kernel counted (spec Section 6.2)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from statistics import median
from typing import Any

from afb.collectives.schedule import MS, Scenario
from afb.kpi.roofline import HEADERS
from afb.wire.bth import PAYLOAD

BIN_NS = 100_000_000
FAIR_WINDOW = 0.10
FAIR_BINS = 3


def convergence_ns(
    flows: Sequence[Mapping[int, float]], fair: float, t0_ns: int, end_ns: int
) -> int | None:
    """Time from t0 to the start of the first 3 bins in a row in which every flow is fair.

    flows holds one {100 ms bin: amount} per flow. Fair means within 10% of `fair`. None if the
    flows never get there before end_ns.
    """
    run = 0
    for i in range(t0_ns // BIN_NS, end_ns // BIN_NS):
        good = all(abs(flow.get(i, 0) - fair) <= FAIR_WINDOW * fair for flow in flows)
        run = run + 1 if good else 0
        if run == FAIR_BINS:
            return (i - FAIR_BINS + 1) * BIN_NS - t0_ns
    return None


type Results = Mapping[int, Mapping[str, Any]]


def per_qp(results: Results) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """(requester, responder) counters of every data QP of a run."""

    def key(q: dict[str, Any]) -> tuple[int, int, int]:
        return q["src"], q["dst"], q["q"]

    responders = {key(q): q for r in results.values() for q in r.get("responders", [])}
    for result in results.values():
        for q in result.get("requesters", []):
            yield q, responders[key(q)]


def ce_to_rate_cut_ns(results: Results) -> float | None:
    """Median time from a marked packet at the receiver to the rate cut its CNP caused.

    CNPs of a QP stay in order and are never dropped, so the n-th sent is the n-th received.
    """
    delays = [
        cut[0] - marked
        for requester, responder in per_qp(results)
        for marked, cut in zip(responder["cnp_times"], requester["cnp_log"], strict=False)
    ]
    return median(delays) if delays else None


def convergence_s(results: Results, scn: Scenario, rate_bps: int) -> float | None:
    """Seconds after the joiners start until all flows of a converge run share the link fairly."""
    frames = (PAYLOAD + HEADERS) / PAYLOAD
    flows = [
        {int(i): n * frames for i, n in responder["rx_bins"].items()}
        for _, responder in per_qp(results)
    ]
    fair = rate_bps / 8 * BIN_NS / 1e9 / len(flows)
    found = convergence_ns(flows, fair, scn.join_ms * MS, scn.duration_ms * MS)
    return None if found is None else found / 1e9

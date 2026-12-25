"""KPIs computed from what the agents and the kernel counted (spec Section 6.2)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from statistics import fmean, median
from typing import Any

from afb.collectives.schedule import MS, RANKS, Scenario
from afb.kpi.fluid import predict_ratio
from afb.kpi.roofline import HEADERS, roofline_s
from afb.kpi.stats import percentile, summary
from afb.lab.gen import Fabric
from afb.lab.probe import Qp
from afb.wire.bth import PAYLOAD

BIN_NS = 100_000_000
FAIR_WINDOW = 0.10
FAIR_BINS = 3
PERCENTILES = range(101)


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
type Link = tuple[str, str]  # (leaf, spine)


def iteration_times_ns(
    transfers: Sequence[Mapping[str, Any]], results: Results, t_start_ns: int
) -> list[int]:
    """Wall-clock time of every iteration, from last receive to last receive on any rank."""
    iteration_of = {t["id"]: t["iteration"] for t in transfers}
    ends = dict.fromkeys(iteration_of.values(), 0)
    arrived = {i: at for result in results.values() for i, at in result.get("received", [])}
    for i, iteration in iteration_of.items():
        if i not in arrived:
            raise ValueError(f"iteration {iteration} never finished: transfer {i} is missing")
        ends[iteration] = max(ends[iteration], arrived[i])
    marks = [t_start_ns, *(ends[i] for i in sorted(ends))]
    return [b - a for a, b in zip(marks, marks[1:], strict=False)]


def unfinished(
    transfers: Sequence[Mapping[str, Any]],
    results: Results,
    elapsed_s: float,
    best: float,
    compute: float,
) -> dict[str, float]:
    """What is known of a run that the time limit cut off: only how slow it was at least.

    The iteration under way had not ended, so the mean up to and including it is above this.
    """
    arrived = {i for result in results.values() for i, _ in result.get("received", [])}
    open_ones = {t["iteration"] for t in transfers if t["id"] not in arrived}
    done = len({t["iteration"] for t in transfers} - open_ones)
    mean = elapsed_s / (done + 1)
    return {
        "iterations_done": done,
        "jct_ratio_above": mean / (best + compute),
        "comm_ratio_above": (mean - compute) / best,
    }


def slowness(kpi: Mapping[str, Any], key: str = "jct_ratio") -> float:
    """The ratio of a run, or what it was at least if the run did not finish."""
    return float(kpi[key] if key in kpi else kpi[f"{key}_above"])


def busbw_factor(collective: str, n: int) -> float:
    """nccl-tests: bus bandwidth over S / t, the wire speed the algorithm needs per rank."""
    return {"ring_allreduce": 2 * (n - 1) / n, "alltoall": (n - 1) / n}[collective]


def jfi(loads: Sequence[float]) -> float | None:
    """Jain's fairness index: 1 when all links carry the same, 1/N when one carries all."""
    squares = sum(x * x for x in loads)
    return sum(loads) ** 2 / (len(loads) * squares) if squares else None


def mmr(loads: Sequence[float]) -> float | None:
    """Load of the busiest link over the mean load."""
    return max(loads) * len(loads) / sum(loads) if sum(loads) else None


def histogram_percentile(bins: Mapping[str, int], p: float, width: float) -> float | None:
    """Upper edge of the bin that holds the p-th percentile."""
    left = sum(bins.values()) * p / 100
    for i, n in sorted((int(i), n) for i, n in bins.items()):
        left -= n
        if left <= 0:
            return (i + 1) * width
    return None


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


def queue_samples(folder: Path, from_ns: int, to_ns: int) -> dict[str, list[int]]:
    """{switch port: bytes in its data queue every 20 ms}."""
    samples: dict[str, list[int]] = defaultdict(list)
    for path in sorted(folder.glob("queues-*.csv")):
        node = path.stem.removeprefix("queues-")
        with path.open() as lines:
            next(lines)
            for line in lines:
                at, dev, name, backlog, _ = line.split(",", 4)
                if name == "data" and from_ns <= int(at) <= to_ns:
                    samples[f"{node} {dev}"].append(int(backlog))
    return samples


def qp_spines(run: Mapping[str, Any]) -> dict[Qp, tuple[str, ...]]:
    """The spines every crossing QP uses, one or with spraying four, from this run's probes."""
    probed = {(src, dst, port): spine for src, dst, port, spine in run.get("probe_map", [])}
    spines: dict[Qp, tuple[str, ...]] = {}
    for src, dst, q, port in run["sports"]:
        if (src, dst, port) in probed:
            spines[src, dst, q] = (*spines.get((src, dst, q), ()), probed[src, dst, port])
    return spines


def uplink_plan(run: Mapping[str, Any], results: Results, fabric: Fabric) -> dict[Link, int]:
    """{(leaf, spine): data bytes}: what every QP sent, put on the paths its probes took."""
    plan = dict.fromkeys(((k.leaf, k.spine) for k in fabric.fabric_links), 0)
    spines = qp_spines(run)
    for result in results.values():
        for q in result.get("requesters", []):
            used = spines.get((q["src"], q["dst"], q["q"]), ())
            for spine in used:  # packets take turns, so every path gets the same share
                plan[fabric.gpus[q["src"]].leaf, spine] += q["tx_bytes"] // len(used)
    return plan


# What the numbers of a run are (spec Section 6.2). Every KPI below is in here.
LABELS = {
    "jct_s": "[REAL] clock, [EMULATED] traffic",
    "jct": "[REAL] clock, [EMULATED] traffic",
    "roofline_s": "[EMULATED]",
    "jct_ratio": "[EMULATED]",
    "comm_ratio": "[EMULATED]",
    "warmup_comm_ratios": "[EMULATED]",
    "algbw_bps": "[EMULATED]",
    "busbw_bps": "[EMULATED]",
    "busbw_over_line": "[EMULATED]",
    "busbw_over_b_eff": "[EMULATED]",
    "fluid_ratio": "prediction, not a measurement",
    "uplinks": "[REAL], plan from the probe map",
    "iterations_done": "[EMULATED]",
    "jct_ratio_above": "[EMULATED]",
    "comm_ratio_above": "[EMULATED]",
    "lost_data": "[EMULATED]",
    "drops": "[REAL]",
    "ecn_marks": "[REAL]",
    "queues": "[REAL]",
    "busiest_queue": "[REAL]",
    "ce_seen": "[REAL]",
    "agents": "[EMULATED]",
    "ooo_per_s": "[EMULATED]",
    "delay_us": "[REAL] clock",
    "delay_cdf_us": "[REAL] clock",
    "ce_to_rate_cut_median_ns": "[EMULATED]",
    "convergence_s": "[EMULATED]",
}


def run_kpis(
    folder: Path, run: Mapping[str, Any], job: Mapping[str, Any], results: Results, fabric: Fabric
) -> dict[str, Any]:
    """Every KPI of one run."""
    scn, rate, start = Scenario(**run["scenario"]), run["rate_bps"], job["t_start_ns"]
    end = max((at for r in results.values() for _, at in r["received"]), default=0)
    end = max(end, job["stop_ns"] or 0)
    kpi: dict[str, Any] = {}

    if scn.collective == "converge":
        kpi["convergence_s"] = convergence_s(results, scn, rate)
    elif run.get("did_not_finish"):
        end = job["deadline_ns"]
        kpi |= unfinished(
            job["transfers"],
            results,
            (end - start) / 1e9,
            roofline_s(scn, rate),
            scn.compute_ms / 1000,
        )
    else:
        times = [t / 1e9 for t in iteration_times_ns(job["transfers"], results, start)]
        measured = times[scn.warmup :]
        compute, best = scn.compute_ms / 1000, roofline_s(scn, rate)
        mean = fmean(measured)
        kpi |= {
            "jct_s": measured,
            "jct": summary(measured),
            "roofline_s": best,
            "jct_ratio": mean / (best + compute),  # compute on both sides, as the draft has it
            "comm_ratio": (mean - compute) / best,  # communication alone
            # What the warm-up hides: a new QP starts with alpha at 1. No compute before the first.
            "warmup_comm_ratios": [
                (t - (compute if i else 0)) / best for i, t in enumerate(times[: scn.warmup])
            ],
        }
        if scn.collective != "incast":
            algbw = scn.bytes * 8 / (mean - compute)
            busbw = algbw * busbw_factor(scn.collective, RANKS)
            kpi |= {
                "algbw_bps": algbw,
                "busbw_bps": busbw,
                "busbw_over_line": busbw / rate,
                # B_eff is the payload rate the roofline allows, so this is 1 / comm_ratio
                "busbw_over_b_eff": best / (mean - compute),
                "fluid_ratio": predict_ratio(scn, qp_spines(run), fabric),
            }

    before, after = run["counters_before"]["queues"], run["counters_after"]["queues"]

    def grew(node: str, dev: str, key: str) -> int:
        then, now = before[node][dev]["data"], after[node][dev]["data"]
        return int(now.get(key, 0) - then.get(key, 0))

    ports = [(node, dev) for node in fabric.switches for dev in after[node]]
    kpi["uplinks"] = {}
    plan, spines = uplink_plan(run, results, fabric), qp_spines(run)
    for leaf in fabric.leaves:
        links = fabric.leaf_ports(leaf.name)[0]
        loads = [grew(leaf.name, k.leaf_if, "bytes") for k in links]
        planned = [plan[leaf.name, k.spine] for k in links]
        mine = Counter(
            spine
            for qp, used in spines.items()
            if fabric.gpus[qp[0]].leaf == leaf.name
            for spine in used
        )
        kpi["uplinks"][leaf.name] = {
            "bytes": loads,
            "mmr": mmr(loads),
            "jfi": jfi(loads),
            "planned_bytes": planned,
            "planned_mmr": mmr(planned),
            "planned_jfi": jfi(planned),
            "subflows": [mine[k.spine] for k in links],
        }
    for name, key in (("drops", "drops"), ("ecn_marks", "marked")):
        kpi[name] = {f"{n} {d}": count for n, d in ports if (count := grew(n, d, key))}

    totals: Counter[str] = Counter()
    for requester, responder in per_qp(results):
        for q in (requester, responder):
            totals.update({k: v for k, v in q.items() if isinstance(v, int)})
    names = ("tx_packets", "retx_packets", "naks_rx", "rto_events", "cnps_sent", "cnps_rx")
    kpi["agents"] = {k: totals[k] for k in (*names, "ooo_drops", "ooo_packets", "dup_drops")}
    # The switches also drop ARP: it is not ECN-capable, so RED discards what it would mark.
    # In a run cut off by the time limit this includes what was still in a queue, about 0.02%.
    kpi["lost_data"] = totals["tx_packets"] - totals["rx_packets"]
    kpi["ce_seen"] = totals["ce_seen"]
    # Packets that overtook a missing one. Go-Back-N drops them, unordered delivery keeps them.
    early = totals["ooo_drops"] + totals["ooo_packets"]
    kpi["ooo_per_s"] = early / ((end - start) / 1e9)
    kpi["ce_to_rate_cut_median_ns"] = ce_to_rate_cut_ns(results)

    delays: Counter[str] = Counter()
    for r in results.values():
        delays.update(r["delay_bins_10us"])
    kpi["delay_us"] = {f"p{p}": histogram_percentile(delays, p, 10) for p in (50, 99)}
    kpi["delay_cdf_us"] = [histogram_percentile(delays, p, 10) for p in PERCENTILES]
    samples = queue_samples(folder, start, end)
    kpi["queues"] = {
        port: {"p99": percentile(v, 99), "peak": max(v)} for port, v in samples.items()
    }
    busiest = max(samples, key=lambda port: sum(samples[port]))
    kpi["busiest_queue"] = {
        "port": busiest,
        "cdf_bytes": [percentile(samples[busiest], p) for p in PERCENTILES],
    }
    return kpi

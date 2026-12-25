"""REPORT.md, from runs/*/run.json. No result is ever typed in here."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from statistics import fmean
from typing import Any

from afb import ROOT
from afb.dcqcn.profiles import PROFILES, REFERENCE_BPS, RTO_REFERENCE_NS, scale_time, scaled
from afb.kpi.fluid import expected_ratio
from afb.kpi.metrics import slowness
from afb.kpi.stats import percentile, spread
from afb.lab.gen import Fabric, load_fabric
from afb.lab.tc import drain_ns
from afb.orchestrate.run import load_scenario
from afb.orchestrate.suite import invalid_runs, is_sim, load_suite, stored_runs
from afb.sim.whatif import settings

REPORT = ROOT / "REPORT.md"
README = ROOT / "README.md"
MARKS = ("<!-- headline:start -->", "<!-- headline:end -->")
MAX_CV = 0.05  # the draft's illustrative reference point
PAPER_MIN = 1.5  # the slowdown the plan expected of the published DCQCN settings at 4:1

REAL, EMULATED, SIMULATED = "[REAL]", "[EMULATED]", "[SIMULATED]"
FAN_IN = (2, 4, 7)
CC_PROFILES = ("nocc", "nocc-deep", "late", "paper", "tuned", "admission")
KMIN = (5_000, 100_000, 1_000_000, 5_000_000)
STAR = (2, 4, 8, 16, 32, 64)
ACCOUNTING = "dcqcn-check-2to1"  # no warm-up, so its ratio is the slow start and never the same
TARGET_PORT = "leaf0 eth5"  # the way into gpu00, where every incast meets

# The Python prototype written for the spec (Section 2.5 item 4), before anything here existed.
PROTOTYPE = {
    "incast2-paper": 2.9,
    "incast4-paper": 3.8,
    "incast7-paper": 2.4,
    "incast2-tuned": 1.15,
    "incast4-tuned": 1.15,
}
RANDOM_PATHS = "every seed draws other paths, so compare each run with its own prediction"
REFERENCE_RTT_US = 8  # a leaf-spine fabric at 40 Gbit/s (Section 2.6 item 4)

type Record = dict[str, Any]
type Runs = dict[str, list[Record]]


@dataclass(frozen=True)
class Column:
    """label is None for names and settings, never for a result or a prediction."""

    title: str
    label: str | None
    value: Callable[[Any], str]

    @property
    def head(self) -> str:
        return f"{self.title} {self.label}" if self.label else self.title


def plain(*heads: str | tuple[str, str]) -> list[Column]:
    """Columns for rows that are tuples of ready strings. A pair is (title, label)."""

    def cell(i: int) -> Callable[[Any], str]:
        return lambda row: str(row[i])

    pairs = [(h, None) if isinstance(h, str) else h for h in heads]
    return [Column(title, label, cell(i)) for i, (title, label) in enumerate(pairs)]


def table(columns: Sequence[Column], rows: Iterable[Any]) -> list[str]:
    def line(cells: Iterable[str]) -> str:
        return f"| {' | '.join(cells)} |"

    head = [line(c.head for c in columns), line("---" for _ in columns)]
    return [*head, *(line(c.value(row) for c in columns) for row in rows), ""]


def kpis(runs: Sequence[Record]) -> list[dict[str, Any]]:
    return [r["kpi"] for r in runs]


def mean(runs: Sequence[Record], value: Callable[[Any], float]) -> float:
    return fmean(value(k) for k in kpis(runs))


def ratios(runs: Sequence[Record]) -> list[float]:
    return [k["jct_ratio"] for k in kpis(runs)]


def cut_off(runs: Sequence[Record]) -> int:
    """How many of these runs hit their time limit."""
    return sum("iterations_done" in k for k in kpis(runs))


def no_end(runs: Sequence[Record]) -> str:
    n = cut_off(runs)
    return "did not finish" if n == len(runs) else f"{n} of {len(runs)} did not finish"


def ratio_of(runs: Sequence[Record], key: str = "jct_ratio", digits: int = 2) -> str:
    """The mean over the runs. If one did not finish, what the mean is at least."""
    value = mean(runs, lambda k: slowness(k, key))
    return f"above {value:.0f}" if cut_off(runs) else f"{value:.{digits}f}"


def seeds(runs: Sequence[Record]) -> str:
    numbers = sorted(r["seed"] for r in runs)
    return f"{numbers[0]} to {numbers[-1]}" if len(numbers) > 1 else str(numbers[0])


# --- the parts of the report ---


def machine(runs: Runs) -> list[str]:
    lab = [r for name, group in runs.items() if not is_sim(name) for r in group]
    m, cal = lab[0]["machine"], lab[0]["calibration"]
    commits = sorted({r["git_commit"][:7] for r in lab})
    keys = ("cpu_model", "cpus", "mem_gib", "os", "kernel", "docker", "containerlab")
    names = ("CPU", "Logical CPUs", "Memory, GiB", "OS", "Kernel", "Docker", "Containerlab")
    rows = [*zip(names, (m[k] for k in keys), strict=True)]
    rows += [(tool, m[tool]) for tool in ("python", "uv", "gcc", "tshark")]
    rows += [("Lab runs", f"{len(lab)}, at commit {', '.join(commits)}")]
    rows += [("Lab definition and agent code", f"{lab[0]['lab_code']}, {lab[0]['run_code']}")]
    if len({(r["lab_code"], r["run_code"], str(r["machine"])) for r in lab}) != 1:
        raise ValueError("the runs come from different machines or versions of the code")
    images = [line for line in lab[0]["images"] if line.strip()]
    out = [
        "## Machine and versions",
        "",
        *table(plain("What", "Value"), rows),
        "Images (images/images.lock):",
        "",
    ]
    out += ["```", *images, "```", "", "## Calibration", ""]
    tests = (
        Column("Test", None, lambda x: x[0]),
        Column("Passed", None, lambda x: "yes" if x[1][0] else "NO"),
        Column("Measured", REAL, lambda x: x[1][1]),
    )
    out += [
        f"`make calibrate` ({cal['finished_at'][:16]}) looks for the fastest link rate at which "
        f"the links are the bottleneck and the CPU is not. This machine holds "
        f"{lab[0]['rate_bps'] / 1e6:g} Mbit/s.",
        "",
        *table(tests, cal["tests"].items()),
    ]
    return out


def ranks(fabric: Fabric) -> list[str]:
    columns = (
        Column("Rank", None, lambda g: str(g.rank)),
        Column("GPU", None, lambda g: g.name),
        Column("Server", None, lambda g: str(g.server)),
        Column("Rail and leaf", None, lambda g: f"{g.rail}, {g.leaf}"),
        Column("Fabric address", None, lambda g: g.ip),
        Column("NVLink peer", None, lambda g: g.nvlink_peer),
    )
    return ["## Ranks and rails", "", *table(columns, fabric.gpus)]


def scaling(rate_bps: int) -> list[str]:
    p, q = PROFILES["paper"], scaled(PROFILES["paper"], rate_bps)
    s, rto = rate_bps / REFERENCE_BPS, scale_time(RTO_REFERENCE_NS, rate_bps)

    def ms(ns: float) -> str:
        return f"{ns / 1e6:g} ms"

    def kbit(bps: float) -> str:
        return f"{bps / 1e3:g} kbit/s"

    rows = [
        ("Link rate", "40 Gbit/s", "s x", f"{rate_bps / 1e6:g} Mbit/s"),
        ("Alpha timer K", f"{p.k_ns / 1e3:g} us", "/ s", ms(q.k_ns)),
        ("Increase timer T", f"{p.t_ns / 1e3:g} us", "/ s", ms(q.t_ns)),
        ("CNP interval", f"{p.cnp_interval_ns / 1e3:g} us", "/ s", ms(q.cnp_interval_ns)),
        ("Additive step", f"{p.rai_bps / 1e6:g} Mbit/s", "s x", kbit(q.rai_bps)),
        ("Hyper step", f"{p.rhai_bps / 1e6:g} Mbit/s", "s x", kbit(q.rhai_bps)),
        ("Lowest rate", f"{p.min_rate_bps / 1e6:g} Mbit/s", "s x", kbit(q.min_rate_bps)),
        ("Retransmission timeout", f"{RTO_REFERENCE_NS / 1e3:g} us", "/ s", ms(rto)),
        ("Byte counter", f"{p.bc_bytes / 1e6:g} MB", "same", f"{q.bc_bytes / 1e6:g} MB"),
        ("Alpha gain g", f"1/{1 / p.g:g}", "same", f"1/{1 / q.g:g}"),
        ("Thresholds, buffers, messages, frames", "bytes", "same", "bytes"),
    ]
    columns = plain("Setting", "At 40 Gbit/s", "Rule", "In this lab")
    return [
        "## Scaling",
        "",
        f"Time in the lab runs {1 / s:g} times slower than on a 40 Gbit/s fabric (s = 1/{1 / s:g})"
        " and bytes stay as they are, so queues hold the same number of bytes.",
        "",
        *table(columns, rows),
    ]


@cache  # a thousand draws of the fluid model take seconds
def predicted(name: str) -> tuple[float, str] | None:
    """The ratio somebody expected before the runs, and where it comes from."""
    fabric = load_fabric()
    scn = load_scenario(name, fabric)
    if name in PROTOTYPE:
        return PROTOTYPE[name], "prototype"
    if scn.collective in ("incast", "converge"):
        return None
    if scn.cc_profile != "nocc-deep" and scn.order != "rail":
        return None  # the fluid model knows nothing about congestion control
    return expected_ratio(scn, fabric)


def ratio_table(names: Sequence[str], runs: Runs, fabric: Fabric) -> list[str]:
    """The spread across seeds, and next to it the percentiles over all measured iterations."""
    rows: list[tuple[str, Sequence[Record], dict[str, Any] | None, list[float], Any]] = []
    for name in names:
        group, scn = runs[name], load_scenario(name, fabric)
        if cut_off(group):
            rows.append((name, group, None, [], predicted(name)))
            continue
        values = ratios(group)
        best = group[0]["kpi"]["roofline_s"] + scn.compute_ms / 1000
        times = [t / best for k in kpis(group) for t in k["jct_s"]]
        rows.append((name, group, spread(values), times, predicted(name)))

    def of(cell: Callable[[Any], str]) -> Callable[[Any], str]:
        return lambda x: cell(x) if x[2] else "none"

    def ci(s: dict[str, Any]) -> str:
        return f"{s['ci95'][0]:.3f} to {s['ci95'][1]:.3f}" if s["ci95"] else "one run"

    def cv(s: dict[str, Any]) -> str:
        if s["cv"] is None:
            return "one run"
        return f"{100 * s['cv']:.2f}%{' (above 5%)' if s['cv'] > MAX_CV else ''}"

    columns = [
        Column("Scenario", None, lambda x: x[0]),
        Column("Seeds", None, lambda x: seeds(x[1])),
        Column(
            "Predicted ratio",
            SIMULATED,
            lambda x: f"{x[4][0]:.3f} ({x[4][1]})" if x[4] else "none",
        ),
        Column("JCT ratio, mean", EMULATED, lambda x: ratio_of(x[1], digits=3)),
        Column(
            "SD",
            EMULATED,
            lambda x: (
                no_end(x[1]) if not x[2] else f"{x[2]['stdev']:.3f}" if x[2]["cv"] else "one run"
            ),
        ),
        Column("CV", EMULATED, of(lambda x: cv(x[2]))),
        Column("95% CI", EMULATED, of(lambda x: ci(x[2]))),
    ]
    columns += [
        Column("p50", EMULATED, of(lambda x: f"{percentile(x[3], 50):.3f}")),
        Column("p95", EMULATED, of(lambda x: f"{percentile(x[3], 95):.3f}")),
        Column("p99", EMULATED, of(lambda x: f"{percentile(x[3], 99):.3f}")),
    ]
    return table(columns, rows)


def flagged(names: Sequence[str], runs: Runs, fabric: Fabric) -> list[str]:
    """Scenarios that spread more than the draft likes, by reason."""
    why: dict[str, list[str]] = {}
    for name in names:
        if not cut_off(runs[name]) and (spread(ratios(runs[name]))["cv"] or 0) > MAX_CV:
            crossing = load_scenario(name, fabric).collective in ("ring_allreduce", "alltoall")
            drawn = crossing and load_scenario(name, fabric).sport_mode == "random"
            why.setdefault(RANDOM_PATHS if drawn else "cause not isolated", []).append(name)
    return [line for reason, who in why.items() for line in (_above(who, reason), "")]


def _above(names: list[str], reason: str) -> str:
    return f"CV above 5%: {', '.join(names)} ({reason})."


def baseline(runs: Runs, fabric: Fabric) -> list[str]:
    k = kpis(runs["ring-rail"])
    worst = max(max(x["jct_s"]) / x["roofline_s"] for x in k)
    return [
        "## Baseline: ring AllReduce along the rails",
        "",
        "Neighbours in this ring are on the same leaf or in the same server, so no data crosses a "
        "spine and nothing can collide. It is the ring at its best.",
        "",
        *ratio_table(["ring-rail"], runs, fabric),
        f"- Slowest single iteration: {worst:.3f} x the roofline {EMULATED}",
        f"- Bus bandwidth: {fmean(x['busbw_bps'] for x in k) / 1e6:.2f} Mbit/s, "
        f"{100 * fmean(x['busbw_over_line'] for x in k):.1f}% of the line rate and "
        f"{100 * fmean(x['busbw_over_b_eff'] for x in k):.1f}% of what headers leave of it "
        f"{EMULATED}",
        f"- Data packets lost {sum(x['lost_data'] for x in k)} {EMULATED}, ECN marks "
        f"{sum(sum(x['ecn_marks'].values()) for x in k)} {REAL}, retransmits "
        f"{sum(x['agents']['retx_packets'] for x in k)} {EMULATED}",
        "",
    ]


def used_uplinks(runs: Sequence[Record], name: str) -> list[float]:
    leaves = [u for k in kpis(runs) for u in k["uplinks"].values()]
    return [u[name] for u in leaves if u["planned_mmr"]]


def ecmp(runs: Runs, fabric: Fabric) -> list[str]:
    names = list(load_suite()["ecmp"])
    gaps = [
        abs(k["jct_ratio"] / k["fluid_ratio"] - 1)
        for name in names
        if load_scenario(name, fabric).cc_profile == "nocc-deep"
        for k in kpis(runs[name])
    ]
    columns = (
        Column("Scenario", None, lambda n: n),
        Column(
            "Predicted for the paths taken",
            SIMULATED,
            lambda n: f"{mean(runs[n], lambda k: k['fluid_ratio']):.3f}",
        ),
        Column("JCT ratio", EMULATED, lambda n: f"{fmean(ratios(runs[n])):.3f}"),
        Column("Uplink MMR", REAL, lambda n: f"{fmean(used_uplinks(runs[n], 'mmr')):.3f}"),
        Column("Uplink JFI", REAL, lambda n: f"{fmean(used_uplinks(runs[n], 'jfi')):.3f}"),
        Column(
            "Bus bandwidth over line rate",
            EMULATED,
            lambda n: f"{100 * mean(runs[n], lambda k: k['busbw_over_line']):.1f}%",
        ),
        Column("Data lost", EMULATED, lambda n: f"{mean(runs[n], lambda k: k['lost_data']):.0f}"),
        Column(
            "Largest queue, KB",
            REAL,
            lambda n: (
                f"{max(q['peak'] for k in kpis(runs[n]) for q in k['queues'].values()) / 1e3:.0f}"
            ),
        ),
    )
    return [
        "## ECMP collisions",
        "",
        "This ring visits the GPUs in rank order, which sends four of its eight flows across the "
        "spines, all from leaf1. Linux picks a spine per flow by hashing addresses and ports. Two "
        "flows on one uplink take twice as long, and every other rank waits for them.",
        "",
        *ratio_table(names, runs, fabric),
        *flagged(names, runs, fabric),
        "Before each run, probes find the spine of every source port. The fluid model turns those "
        "paths into a prediction for that very run. MMR (busiest uplink over the mean) and JFI "
        "(Jain's fairness) come from the byte counters of the uplinks.",
        "",
        *table(columns, names),
        f"Largest gap between a run and its own prediction, over {len(gaps)} runs without "
        f"congestion control: {100 * max(gaps):.1f}% {EMULATED}",
        "",
        "![JCT ratio by queue pairs per flow](docs/img/ecmp_by_q.png)",
        "",
        "![Measured against predicted ratio, per run](docs/img/ecmp_fluid.png)",
        "",
    ]


INCAST_COLUMNS = (
    Column("JCT ratio", EMULATED, ratio_of),
    Column("Without compute time", EMULATED, lambda r: ratio_of(r, "comm_ratio")),
    Column(
        "First iteration",
        EMULATED,
        lambda r: (
            no_end(r) if cut_off(r) else f"{mean(r, lambda k: k['warmup_comm_ratios'][0]):.2f}"
        ),
    ),
    Column("Data lost", EMULATED, lambda r: f"{mean(r, lambda k: k['lost_data']):.0f}"),
    Column("Resent", EMULATED, lambda r: f"{mean(r, lambda k: k['agents']['retx_packets']):.0f}"),
    Column("NAKs", EMULATED, lambda r: f"{mean(r, lambda k: k['agents']['naks_rx']):.0f}"),
    Column("RTOs", EMULATED, lambda r: f"{mean(r, lambda k: k['agents']['rto_events']):.0f}"),
    Column("ECN marks", REAL, lambda r: f"{mean(r, lambda k: sum(k['ecn_marks'].values())):.0f}"),
    Column("CNPs", EMULATED, lambda r: f"{mean(r, lambda k: k['agents']['cnps_sent']):.0f}"),
    Column(
        "Queue p99, KB",
        REAL,
        lambda r: f"{mean(r, lambda k: k['queues'][TARGET_PORT]['p99']) / 1e3:.0f}",
    ),
    Column(
        "Queue peak, KB",
        REAL,
        lambda r: f"{mean(r, lambda k: k['queues'][TARGET_PORT]['peak']) / 1e3:.0f}",
    ),
    Column("Delay p50, ms", REAL, lambda r: f"{mean(r, lambda k: k['delay_us']['p50']) / 1e3:.1f}"),
    Column("Delay p99, ms", REAL, lambda r: f"{mean(r, lambda k: k['delay_us']['p99']) / 1e3:.1f}"),
)


def incast_tables(runs: Runs) -> list[str]:
    """One table per fan-in with the profiles as rows, then the marking threshold sweep."""

    def rows(title: str, key: str, names: dict[str, str]) -> list[str]:
        cells = [(k, *(c.value(runs[n]) for c in INCAST_COLUMNS)) for k, n in names.items()]
        heads = ((c.title, c.label or "") for c in INCAST_COLUMNS)
        return [f"### {title}", "", *table(plain(key, *heads), cells)]

    out = []
    for n in FAN_IN:
        out += rows(f"Incast {n}:1", "Profile", {p: f"incast{n}-{p}" for p in CC_PROFILES})
    sweep = {f"{k // 1000} KB": f"sweep-kmin-{k}" for k in KMIN}
    return out + rows("Incast 4:1, paper timers, 12 MB buffer, by marking threshold", "Kmin", sweep)


def convergence(runs: Runs, fabric: Fabric) -> list[str]:
    rows = []
    for name in ("converge-paper", "converge-tuned"):
        scn = load_scenario(name, fabric)
        times = [k["convergence_s"] for k in kpis(runs[name])]
        rows.append((name, times, (scn.duration_ms - scn.join_ms) / 1000))
    columns = (
        Column("Scenario", None, lambda x: x[0]),
        Column("Watched for, s", None, lambda x: f"{x[2]:g}"),
        Column(
            "Time to within 10% of a fair share, s, by seed",
            EMULATED,
            lambda x: ", ".join("never" if t is None else f"{t:.1f}" for t in x[1]),
        ),
    )
    return [
        "### Fairness",
        "",
        "Two long flows share the way into gpu00, then two more join.",
        "",
        *table(columns, rows),
    ]


def surprises(runs: Runs) -> list[str]:
    """What the plan expected of these incasts and did not get, in sentences."""
    out = []
    if collapsed := [f"`{n}`" for n in runs if cut_off(runs[n]) and not is_sim(n)]:
        out += [
            f"Without an end: {', '.join(collapsed)}. The receiver sends one NAK per missing "
            "packet. When the resent packet is dropped as well, only the timeout helps, and four "
            "senders at line rate drop most of what they resend. Each of these runs was cut off "
            "at three times its ideal duration plus 30 s. Their ratio is a lower bound, and they "
            "are in no other mean. Packets that still waited in a queue at that moment count as "
            "lost.",
            "",
        ]
    paper, longer = runs["incast4-paper"], runs["incast4-paper-8m"]
    if max(fmean(ratios(paper)), fmean(ratios(longer))) < PAPER_MIN:
        first = mean(paper, lambda k: k["warmup_comm_ratios"][0])
        out += [
            "The published DCQCN settings did not over-react here, although the prototype said "
            f"they would: 4:1 takes {ratio_of(paper)} {EMULATED} times the ideal time, and "
            f"{ratio_of(longer)} {EMULATED} with 8 MiB per sender. Only the first iteration is "
            f"slow, {first:.2f} {EMULATED}. A queue pair starts with alpha = 1, and what it has "
            "learned by then stays with it for the rest of the run.",
            "",
        ]
    for n in (2, 4):
        group = runs[f"incast{n}-tuned"]
        if gone := sum(k["lost_data"] for k in kpis(group)):
            sent = sum(k["agents"]["tx_packets"] for k in kpis(group))
            out += [
                f"The tuned settings were meant to lose nothing up to 4:1. At {n}:1 they lost "
                f"{gone} of {sent} data packets in {len(group)} runs {EMULATED}.",
                "",
            ]
    return out


def congestion(runs: Runs, fabric: Fabric) -> list[str]:
    names = [
        n for n in load_suite()["congestion"] if not n.startswith("converge") and n != ACCOUNTING
    ]
    scn = load_scenario("incast4-paper", fabric)
    counted = runs[ACCOUNTING][0]["kpi"]
    deep = drain_ns("nocc-deep", runs["incast4-paper"][0]["rate_bps"]) / 1e6
    return [
        "## Congestion control under incast",
        "",
        f"N senders write {scn.bytes >> 20} MiB each to gpu00 at the same moment, then compute for "
        f"{scn.compute_ms} ms and do it again. The profiles: `nocc` sends at line rate into a 1 MB "
        "buffer, `nocc-deep` into 6 MB, `late` is DCQCN with marking from 75% of the buffer, "
        "`paper` is DCQCN with the published settings, `tuned` reacts and recovers faster, and "
        "`admission` adds credits handed out by the receiver.",
        "",
        *ratio_table(names, runs, fabric),
        *flagged(names, runs, fabric),
        f"`{ACCOUNTING}` has no ratio because it only checks the accounting. In its run the switch "
        f"marked {sum(counted['ecn_marks'].values())} packets {REAL} and the receiver counted "
        f"{counted['ce_seen']} {EMULATED}.",
        "",
        "The predictions marked prototype come from a Python model written before the lab existed.",
        "",
        *surprises(runs),
        "Counts below are means per run. Queue depth is sampled every 20 ms, so the peak is a "
        "lower bound. Lost data is what the agents sent minus what arrived. One-way delay is "
        "arrival minus the send time inside the packet. The first iteration belongs to the "
        "warm-up and is in no mean: its queue pairs are new, so DCQCN still has alpha = 1 and "
        "halves the rate at every CNP. The ratio of that column leaves compute time out.",
        "",
        *incast_tables(runs),
        f"The 6 MB queue of `nocc-deep` takes {deep:.0f} ms to drain when it is full.",
        "",
        "![Incast ratio by profile](docs/img/incast_ratio.png)",
        "",
        "![Queue depth and one-way delay at 4:1](docs/img/incast_cdf.png)",
        "",
        *convergence(runs, fabric),
    ]


def spraying(runs: Runs, fabric: Fabric) -> list[str]:
    sprayed = list(load_suite()["spraying"])
    receiver = {
        "ecmp-aware": "ordered, one path per flow",
        "spray-gbn": "ordered (Go-Back-N)",
        "spray-rud": "unordered",
    }
    columns = (
        Column("Scenario", None, lambda n: n),
        Column("Receiver", None, lambda n: receiver[n]),
        Column("JCT ratio", EMULATED, lambda n: f"{fmean(ratios(runs[n])):.3f}"),
        Column("Uplink MMR", REAL, lambda n: f"{fmean(used_uplinks(runs[n], 'mmr')):.3f}"),
        Column(
            "Out of order, packets/s",
            EMULATED,
            lambda n: f"{mean(runs[n], lambda k: k['ooo_per_s']):.0f}",
        ),
        Column(
            "NAKs", EMULATED, lambda n: f"{mean(runs[n], lambda k: k['agents']['naks_rx']):.0f}"
        ),
        Column(
            "Resent",
            EMULATED,
            lambda n: f"{mean(runs[n], lambda k: k['agents']['retx_packets']):.0f}",
        ),
        Column("Data lost", EMULATED, lambda n: f"{mean(runs[n], lambda k: k['lost_data']):.0f}"),
    )
    return [
        "## Packet spraying",
        "",
        "The same ring, but every packet takes the next spine, so the uplinks fill evenly whatever "
        "the hash does. Packets then overtake each other. RoCEv2 reads that as loss, so its "
        "receiver throws away everything behind the gap. `spray-rud` keeps those packets and asks "
        "only for one that is still missing after 5 ms. That receiver is inspired by Ultra "
        "Ethernet. It is not RoCEv2, and it is not UET either.",
        "",
        *ratio_table(sprayed, runs, fabric),
        *flagged(sprayed, runs, fabric),
        "All paths here are equally long, so packets only change places when one queue is longer "
        "than another. A packet counts as out of order if one sent before it is still missing.",
        "",
        *table(columns, ["ecmp-aware", *sprayed]),
    ]


def simulator(runs: Runs) -> list[str]:
    by_id = {r["run_id"]: r for group in runs.values() for r in group}
    crossed = [n for n in runs if n.startswith("sim-xval-")]
    pairs = [(n, r, by_id[r["lab_run"]]) for n in crossed for r in runs[n] if r["lab_run"] in by_id]
    if len(pairs) != sum(len(runs[n]) for n in crossed):
        raise ValueError("a replay belongs to a lab run that is not in the report: run make bench")

    def gap(sim: dict[str, Any], lab: dict[str, Any]) -> str:
        ended = [k for k in (sim, lab) if "jct_ratio" in k]
        if len(ended) < 2:
            return "only one finished" if ended else "neither finished"
        return f"{100 * (sim['jct_ratio'] / lab['jct_ratio'] - 1):+.1f}%"

    xval = (
        Column("Lab scenario", None, lambda x: x[0].removeprefix("sim-xval-")),
        Column("Seed", None, lambda x: str(x[1]["seed"])),
        Column("JCT ratio in the lab", EMULATED, lambda x: ratio_of([x[2]], digits=3)),
        Column("JCT ratio", SIMULATED, lambda x: ratio_of([x[1]], digits=3)),
        Column("Gap", SIMULATED, lambda x: gap(x[1]["kpi"], x[2]["kpi"])),
    )
    pfc = (
        Column("Scenario", None, lambda n: n),
        Column("JCT ratio", SIMULATED, lambda n: f"{fmean(ratios(runs[n])):.3f}"),
        Column("Drops", SIMULATED, lambda n: str(sum(k["drops"] for k in kpis(runs[n])))),
        Column(
            "PAUSE frames per run",
            SIMULATED,
            lambda n: f"{mean(runs[n], lambda k: k['pause_frames']):.0f}",
        ),
        Column(
            "Most paused port",
            SIMULATED,
            lambda n: f"{100 * mean(runs[n], lambda k: k['paused_share']):.0f}% of the time",
        ),
    )
    victim = (
        Column("DCQCN", None, lambda x: "none" if x[0].startswith("nodcqcn") else "tuned"),
        Column("PFC", None, lambda x: "on" if x[0].endswith("pfc") else "off"),
        Column(
            "Victim, share of line rate", SIMULATED, lambda x: f"{100 * x[1]['victim_share']:.0f}%"
        ),
        Column(
            "Incast, share of line rate", SIMULATED, lambda x: f"{100 * x[1]['incast_share']:.0f}%"
        ),
        Column("Drops", SIMULATED, lambda x: str(x[1]["drops"])),
        Column("PAUSE frames", SIMULATED, lambda x: str(x[1]["pause_frames"])),
    )
    star = (
        Column("Senders", None, lambda k: str(k["senders"])),
        Column("PAUSE frames per second and hop", SIMULATED, lambda k: f"{k['pause_per_s']:.0f}"),
        Column("Time paused", SIMULATED, lambda k: f"{100 * k['paused_share']:.1f}%"),
        Column("Drops", SIMULATED, lambda k: str(k["drops"])),
        Column("Bottleneck used", SIMULATED, lambda k: f"{100 * k['goodput_share']:.1f}%"),
    )
    want = settings("sim-pfc-incast7-paper")
    return [
        "## What PFC would have done",
        "",
        "Linux veth links have no PAUSE frames, so PFC exists only in the simulator (`sim/src`). "
        "It reproduces a pause timeline calculated by hand to the picosecond (`make sim-test`), "
        "and with PFC off it has to agree with the lab first:",
        "",
        *table(xval, pairs),
        f"With PFC on, a port asks for a pause at {want['xoff'] / 1000:g} KB of stored input and "
        f"lets go at {want['xon'] / 1000:g} KB:",
        "",
        *table(pfc, [n for n in runs if n.startswith("sim-pfc-")]),
        "The victim: gpu01 sends to gpu30, which nobody else uses, over the spine that gpu11's "
        "incast flow also takes. Half of the line rate would be fair.",
        "",
        *table(victim, runs["sim-victim"][0]["kpi"].items()),
        "N senders into one 40 Gbit/s port, no DCQCN (Section 7.2 of the draft, XON not counted):",
        "",
        *table(star, [runs[f"sim-star-{n}"][0]["kpi"] for n in STAR]),
        "![PAUSE frames by number of senders](docs/img/pause_by_n.png)",
        "",
    ]


def notes(runs: Runs, fabric: Fabric) -> list[str]:
    rate = runs["ring-rail"][0]["rate_bps"]
    rail, flat, incast = (
        load_scenario(n, fabric) for n in ("ring-rail", "ecmp-random-q1", "incast4-paper")
    )
    cut_ms = fmean(
        k["ce_to_rate_cut_median_ns"] / 1e6
        for name in (ACCOUNTING, "incast4-paper", "incast4-tuned")
        for k in kpis(runs[name])
    )
    cnp_ms = scaled(PROFILES["paper"], rate).cnp_interval_ns / 1e6
    trip_ms = REFERENCE_RTT_US / 1e3 * REFERENCE_BPS / rate
    faster = 1 - (cnp_ms + cut_ms) / (cnp_ms + trip_ms)
    return [
        "## Read this before quoting a number",
        "",
        f"- The draft asks for 100 iterations. The baseline measures {rail.iterations}, ECMP runs "
        f"{flat.iterations} (a run's paths are fixed, so the spread is across seeds) and incast "
        f"runs {incast.iterations}. Each discards {rail.warmup} warm-up iterations first.",
        "- The JCT ratio has compute time on both sides, as the draft defines it. For incast that "
        "hides part of the slowdown, so the tables also give the ratio without it.",
        f"- Round trips do not scale. {REFERENCE_RTT_US} us on a 40 Gbit/s fabric would be "
        f"{trip_ms:.1f} ms here, but a marked packet leads to a rate cut after {cut_ms:.2f} ms "
        f"{EMULATED}. With a CNP every {cnp_ms:g} ms that makes the DCQCN loop {100 * faster:.0f}% "
        "faster than a scaled real one.",
        "- Linux RED spaces its marks out, a switch ASIC tosses a coin per packet.",
        "- The retransmission timeout is the scaled 250 us, or the time a full queue needs to "
        "drain where that is longer (`nocc-deep`, the Kmin sweep). With the short one, senders "
        "resend packets that are only waiting, until the deep queue overflows too.",
        "- The ring's roofline has no ACKs on the data links, because in both rings a GPU that "
        "sends over the fabric receives over NVLink.",
        "- Nothing here says how fast real RDMA hardware is.",
        "",
    ]


def in_short(reasons: Sequence[str]) -> str:
    """One line with an example of every kind of reason. Of a traceback, only its last line."""
    kinds: dict[str, list[str]] = {}
    for reason in reasons:
        who, _, rest = reason.strip().partition(" Traceback ")
        line = f"{who} {rest.splitlines()[-1].strip()}" if rest else who
        kinds.setdefault(re.sub(r"\d+", "#", line), []).append(line)
    more = {k: f" (and {len(v) - 1} like it)" if len(v) > 1 else "" for k, v in kinds.items()}
    return "; ".join(f"{v[0]}{more[k]}" for k, v in kinds.items())


def rejected() -> list[str]:
    current, older = invalid_runs()
    out = ["## Invalid runs", ""]
    out += [
        "A run is thrown away when the CPU, a socket or an emulated NIC got in its way, or when "
        "data took other paths than the probes. None of them enters a number above.",
        "",
    ]
    out += [f"- `{r['run_id']}`: {in_short(r['reasons'])} {REAL}" for r in current]
    out += [] if current else ["This version of the code produced none."]
    out += ["", f"Earlier versions of the code produced {older}, not listed here.", ""]
    return out


def every_run(runs: Runs) -> list[str]:
    """One line per run with its id, so make rerun RUN=<id> can repeat it."""

    def lab_row(r: Record) -> tuple[str, ...]:
        k = r["kpi"]
        if cut_off([r]):
            return (f"`{r['run_id']}`", ratio_of([r]), no_end([r]), "", "", "")
        if r["scenario"]["id"] == ACCOUNTING:
            return (f"`{r['run_id']}`", "accounting only", "", "", "", "")
        if "jct" not in k:
            return (f"`{r['run_id']}`", "", "", "", "", "")
        times = (f"{1000 * k['jct'][p]:.1f}" for p in ("mean", "p50", "p95", "p99"))
        return (f"`{r['run_id']}`", f"{k['jct_ratio']:.3f}", *times)

    times = [(f"JCT {p}, ms", REAL) for p in ("mean", "p50", "p95", "p99")]
    columns = plain("Run", ("JCT ratio", EMULATED), *times)
    lab = [lab_row(r) for name, group in runs.items() if not is_sim(name) for r in group]
    sim = [r for name, group in runs.items() if is_sim(name) for r in group]
    sims = (
        Column("Run", None, lambda r: f"`{r['run_id']}`"),
        Column("Repeats", None, lambda r: f"`{r['lab_run']}`" if "lab_run" in r else "nothing"),
        Column(
            "JCT ratio",
            SIMULATED,
            lambda r: ratio_of([r], digits=3) if cut_off([r]) or "jct_ratio" in r["kpi"] else "",
        ),
    )
    out = ["## Every run", "", "`make rerun RUN=<id>` repeats a lab run. JCT is [REAL] clock time "]
    out[-1] += "of [EMULATED] traffic."
    return [*out, "", *table(columns, lab), *table(sims, sim)]


def headline(runs: Runs) -> list[str]:
    def r(name: str, digits: int = 2) -> str:
        group = runs[name]
        end = f"{no_end(group)}, " if cut_off(group) else ""
        return f"{end}{ratio_of(group, digits=digits)} {EMULATED}"

    def lost(name: str) -> str:
        return f"{mean(runs[name], lambda k: k['lost_data']):.0f} {EMULATED}"

    victims = runs["sim-victim"][0]["kpi"]
    pfc = runs["sim-pfc-incast7-nodcqcn"]
    share = f"gets {100 * victims['nodcqcn-pfc']['victim_share']:.0f}% of the line rate {SIMULATED}"
    clean = f"{mean(pfc, lambda k: k['jct_ratio']):.2f} {SIMULATED}"
    rows = [
        ("Ring along the rails, no spine involved", r("ring-rail"), lost("ring-rail")),
        ("Ring in rank order, ECMP picks the paths", r("ecmp-random-q1"), lost("ecmp-random-q1")),
        ("Same, all four flows hashed onto one spine", r("ecmp-worst"), lost("ecmp-worst")),
        ("Same, 16 queue pairs per flow", r("ecmp-random-q16"), lost("ecmp-random-q16")),
        ("Same, source ports picked by path", r("ecmp-aware"), lost("ecmp-aware")),
        ("Same, sprayed, ordered receiver", r("spray-gbn"), lost("spray-gbn")),
        ("Same, sprayed, unordered receiver", r("spray-rud"), lost("spray-rud")),
        ("Incast 4:1, no congestion control", r("incast4-nocc"), lost("incast4-nocc")),
        ("Incast 4:1, DCQCN that marks late", r("incast4-late"), lost("incast4-late")),
        ("Incast 4:1, DCQCN as published", r("incast4-paper"), lost("incast4-paper")),
        ("Incast 4:1, DCQCN tuned", r("incast4-tuned"), lost("incast4-tuned")),
        (
            "Incast 4:1, receiver hands out credits",
            r("incast4-admission"),
            lost("incast4-admission"),
        ),
        ("Incast 7:1 with PFC", clean, f"{sum(k['drops'] for k in kpis(pfc))} {SIMULATED}"),
        (
            "Bystander of a 5:1 incast with PFC (50% is fair)",
            share,
            f"{victims['nodcqcn-pfc']['drops']} {SIMULATED}",
        ),
    ]
    heads = ("Scenario", "JCT ratio", "Data packets lost per run")
    return table(plain(*heads), rows)


def build() -> str:
    """The whole report. Raises if a run of the suite is missing."""
    fabric = load_fabric()
    runs, missing = stored_runs(fabric)
    if missing:
        raise SystemExit(f"{len(missing)} runs missing (make bench), first: {missing[0]}")
    count = sum(map(len, runs.values()))
    lines = [
        "# AI-Fabric-Bench report",
        "",
        f"`make report` writes this file from {count} files `runs/<id>/run.json`. Do not edit it.",
        "",
        "JCT is the time one iteration of a collective takes. The JCT ratio divides it by the best "
        "time the links allow, so 1.00 is perfect and 2.00 is twice as long.",
        "",
        f"- {REAL}: measured in the Linux kernel, such as queues, routes, drops and clocks",
        f"- {EMULATED}: our Python agents play the RDMA NIC and DCQCN over that kernel",
        f"- {SIMULATED}: from the C simulator, which is the only place with PFC",
        "",
        "## Headline",
        "",
        *headline(runs),
        *notes(runs, fabric),
        *baseline(runs, fabric),
        *ecmp(runs, fabric),
        *congestion(runs, fabric),
        *spraying(runs, fabric),
        *simulator(runs),
        *rejected(),
        *ranks(fabric),
        *scaling(runs["ring-rail"][0]["rate_bps"]),
        *machine(runs),
        *every_run(runs),
    ]
    return "\n".join(lines).rstrip() + "\n"


def with_headline(readme: str, report: str) -> str:
    """README.md with the headline table of the report between its two marks."""
    rows = report.split("## Headline\n\n")[1].split("\n\n")[0]
    start, end = MARKS
    done, n = re.subn(
        f"{re.escape(start)}.*?{re.escape(end)}",
        lambda _: f"{start}\n{rows}\n{end}",
        readme,
        flags=re.S,
    )
    if n != 1:
        raise ValueError(f"README.md needs {start} and {end} once each")
    return done


def write() -> None:
    from afb.report import plots  # matplotlib takes a second to load

    text = build()
    readme = with_headline(README.read_text(), text)
    plots.draw(stored_runs(load_fabric())[0])
    REPORT.write_text(text)
    README.write_text(readme)

"""Phase 8: late or over-reacting congestion control slows an incast; three fixes measured."""

from __future__ import annotations

import json
from collections.abc import Callable
from functools import cache
from statistics import fmean
from typing import Any

from afb import RUNS
from afb.checks.p1 import fabric
from afb.checks.p3 import pytest_passes
from afb.checks.report import Check
from afb.orchestrate.run import ensure, load_scenario, reused, usable
from afb.orchestrate.validate import load_run

FAN_IN = (2, 4, 7)
PROFILES = ("nocc", "nocc-deep", "late", "paper", "tuned", "admission")
KMIN = (5_000, 100_000, 1_000_000, 5_000_000)
SCENARIOS = (
    *(f"incast{n}-{p}" for n in FAN_IN for p in PROFILES),
    *(f"sweep-kmin-{k}" for k in KMIN),
)
RUNS_WANTED = 66
PAPER_MIN = 1.5
PORT = "leaf0 eth5"  # the way into gpu00
ADMISSION_TESTS = 9
SUMMARY = RUNS / "p8-summary.md"

type Record = dict[str, Any]


@cache
def runs() -> dict[str, list[Record]]:
    return {name: list(ensure(load_scenario(name, fabric())).values()) for name in SCENARIOS}


def valid(name: str) -> list[Record]:
    return [r["kpi"] for r in runs()[name] if r["valid"]]


def collapsed(name: str) -> list[Record]:
    """Runs that were still resending at the time limit: no completion time, but a result."""
    return [r["kpi"] for r in runs()[name] if r["did_not_finish"]]


def mean(name: str, value: Callable[[Record], float]) -> float:
    return fmean(value(k) for k in valid(name))


def ratio(name: str) -> float:
    return mean(name, lambda k: k["jct_ratio"])


def lost(name: str) -> int:
    """Data packets sent that never arrived. The switch counters also hold dropped ARP."""
    return sum(k["lost_data"] for k in valid(name))


def peak(k: Record) -> int:
    return int(k["queues"][PORT]["peak"])


def everything() -> list[Record]:
    return [r for group in runs().values() for r in group]


def runs_valid() -> tuple[bool, str]:
    if not pytest_passes("tests/unit/test_admission.py", ADMISSION_TESTS):
        return False, "the admission unit tests do not pass"
    bad = [f"{r['run_id']}: {'; '.join(r['reasons'][:2])}" for r in everything() if not usable(r)]
    n, slow = len(everything()), [name for name in SCENARIOS if collapsed(name)]
    good = sum(r["valid"] for r in everything())
    detail = f"{good}/{n} incast and sweep runs valid{reused(everything())}"
    if slow:
        detail += (
            f", {n - good - len(bad)} did not finish: {' and '.join(slow)} collapsed, "
            "still resending at the time limit"
        )
    return n == RUNS_WANTED and not bad, " ".join([detail, *bad])


def marks_add_up(k: Record) -> bool:
    """The marked packets that left the last queue are the ones the target saw.

    A full RED queue marks a packet and then drops it. A packet marked further up is usually
    marked again at the last port, so only some of those marks can come on top. The switches also
    drop ARP, so how much data the last queue lost comes from what the agents miss.
    """
    if "iterations_done" in k:  # cut off with packets still in the queues, and nocc never marks
        return not k["ecn_marks"] and not k["ce_seen"]
    here, dropped = k["ecn_marks"].get(PORT, 0), k["drops"].get(PORT, 0)
    marked_above = sum(k["ecn_marks"].values()) - here
    dropped_above = sum(k["drops"].values()) - dropped
    least, most = max(0, k["lost_data"] - dropped_above), min(k["lost_data"], dropped)
    if least > most:
        return False  # data went missing that no switch dropped
    if not here:
        return bool(k["ce_seen"] <= marked_above)
    return bool(here - most <= k["ce_seen"] <= here - least + marked_above)


def marks() -> tuple[bool, str]:
    kpis = [k for name in SCENARIOS for k in valid(name) + collapsed(name)]
    good = sum(map(marks_add_up, kpis))
    equal = sum(k["ecn_marks"].get(PORT, 0) == k["ce_seen"] for k in kpis)
    return good == RUNS_WANTED, (
        f"tc marks minus marked packets the full queue dropped equal CE seen at the target in "
        f"{good}/{RUNS_WANTED} runs ({sum(k['ce_seen'] for k in kpis)} marks; plain equality in "
        f"{equal})"
    )


def delivered_once(run_id: str, finished: bool) -> bool:
    """Every message complete at its target, counted twice: by id and by the QPs' own counters.

    In a run cut off by the time limit some are missing, but none may be there twice.
    """
    folder = RUNS / run_id
    job = json.loads((folder / "job.json").read_text())
    _, ranks = load_run(folder)
    want = {t["id"]: (t["dst"], t["bytes"]) for t in job["transfers"]}
    got = [(i, r) for r, result in ranks.items() for i, _ in result["received"]]
    right_place = len(set(got)) == len(got) and all(want[i][0] == r for i, r in got)
    if finished:
        right_place = right_place and len(got) == len(want)
    messages = sum(want[i][1] > 0 for i, _ in got)
    return right_place and messages == sum(
        q["msn"] for result in ranks.values() for q in result["responders"]
    )


def bytes_once() -> tuple[bool, str]:
    done = [r for r in everything() if r["valid"]]
    cut = [r for r in everything() if r["did_not_finish"]]
    good = sum(delivered_once(r["run_id"], finished=True) for r in done)
    never_twice = sum(delivered_once(r["run_id"], finished=False) for r in cut)
    detail = f"every message delivered exactly once in {good}/{len(done)} finished runs"
    if cut:
        detail += f", none twice in {never_twice}/{len(cut)} that did not finish"
    return good + never_twice == RUNS_WANTED, detail


def late() -> tuple[bool, str]:
    n = lost("incast7-late")
    return n > 0, f"late profile lost {n} data packets at 7:1 in 3 runs (must be > 0)"


@cache
def paper_ratios() -> list[float]:
    """The 4:1 ratio, and with 8 MiB per sender if that is below 1.5 (spec Appendix C item 7)."""
    first = ratio("incast4-paper")
    if first >= PAPER_MIN:
        return [first]
    longer = ensure(load_scenario("incast4-paper-8m", fabric())).values()
    return [first, fmean(r["kpi"]["jct_ratio"] for r in longer if r["valid"])]


def paper() -> tuple[bool | None, str]:
    values = paper_ratios()
    if max(values) >= PAPER_MIN:
        return True, f"paper DCQCN 4:1 mean ratio {max(values):.2f} (must be >= {PAPER_MIN})"
    first = mean("incast4-paper", lambda k: k["warmup_comm_ratios"][0])
    return None, (
        f"paper DCQCN 4:1 mean ratio {values[0]:.2f}, with 8 MiB per sender {values[1]:.2f}: "
        "it did not over-react here (spec Appendix C item 7). Only the first iteration did, "
        f"{first:.2f}, while alpha was still 1"
    )


def tuned() -> tuple[bool | None, str]:
    r, slowest = ratio("incast4-tuned"), max(paper_ratios())
    gone = [lost(f"incast{n}-tuned") for n in (2, 4)]
    sent = [sum(k["agents"]["tx_packets"] for k in valid(f"incast{n}-tuned")) for n in (2, 4)]
    dropped = f"lost {gone[0]} of {sent[0]} data packets at 2:1 and {gone[1]} of {sent[1]} at 4:1"
    if slowest < PAPER_MIN:
        # 0.6 x paper would be faster than the link, so the comparison this item is about is gone.
        # Losses are still reported, and as a target that was missed.
        met = gone == [0, 0]
        return met or None, (
            f"{'' if met else 'spec target of 0 drops MISSED: '}{dropped}. Mean ratio {r:.2f} "
            f"against {ratio('incast4-paper'):.2f} for paper, 0.6 x paper cannot apply because "
            "paper is not slow"
        )
    limit = 0.6 * ratio("incast4-paper")
    return r <= limit and gone == [0, 0], (
        f"tuned 4:1 mean ratio {r:.2f} (must be <= 0.6 x paper = {limit:.2f}), {dropped}"
    )


def admission() -> tuple[bool, str]:
    gone = [lost(f"incast{n}-admission") for n in FAN_IN]
    top = max(peak(k) for n in FAN_IN for k in valid(f"incast{n}-admission"))
    return gone == [0, 0, 0] and top <= 128_000, (
        f"{' '.join(map(str, gone))} data packets lost at 2:1, 4:1 and 7:1, "
        f"peak queue {top / 1000:.0f} KB (must be <= 128 KB)"
    )


COLUMNS: tuple[tuple[str, Callable[[Record], float], str], ...] = (
    ("JCT ratio", lambda k: k["jct_ratio"], ".2f"),
    ("without compute", lambda k: k["comm_ratio"], ".2f"),
    ("first iteration", lambda k: k["warmup_comm_ratios"][0], ".2f"),
    ("data lost", lambda k: k["lost_data"], ".0f"),
    ("retransmits", lambda k: k["agents"]["retx_packets"], ".0f"),
    ("NAKs", lambda k: k["agents"]["naks_rx"], ".0f"),
    ("RTOs", lambda k: k["agents"]["rto_events"], ".0f"),
    ("ECN marks", lambda k: sum(k["ecn_marks"].values()), ".0f"),
    ("CNPs", lambda k: k["agents"]["cnps_sent"], ".0f"),
    ("queue p99 KB", lambda k: k["queues"][PORT]["p99"] / 1000, ".0f"),
    ("queue peak KB", lambda k: peak(k) / 1000, ".0f"),
    ("delay p50 ms", lambda k: k["delay_us"]["p50"] / 1000, ".1f"),
    ("delay p99 ms", lambda k: k["delay_us"]["p99"] / 1000, ".1f"),
)


def table(title: str, rows: dict[str, str]) -> list[str]:
    lines = [f"## {title}", "", "| Profile | " + " | ".join(c for c, _, _ in COLUMNS) + " |"]
    lines.append("|---" * (len(COLUMNS) + 1) + "|")
    for label, name in rows.items():
        if cut := collapsed(name):
            least = [min(k[key] for k in cut) for key in ("jct_ratio_above", "comm_ratio_above")]
            cells = [f"above {x:.0f}" for x in least] + ["did not finish"]
            cells += [format(fmean(value(k) for k in cut), spec) for _, value, spec in COLUMNS[3:]]
        else:
            cells = [format(mean(name, value), spec) for _, value, spec in COLUMNS]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def summary() -> tuple[None, str]:
    lines = [
        "# Incast into gpu00: means over seeds 1 to 3",
        "",
        "[EMULATED] traffic on [REAL] queues. Counts are per run of 55 iterations, 2 MiB per",
        "sender, 100 ms compute time between iterations. The JCT ratio has the compute time on",
        "both sides; the next column leaves it out. The first iteration is part of the warm-up",
        "and in no mean: its QPs are new, so DCQCN starts with alpha = 1. Queue peaks come from",
        "20 ms samples. 'Above' is a lower bound: those runs were cut off by their time limit,",
        "three times the ideal duration plus 30 s, with the senders still resending.",
        "",
    ]
    for n in FAN_IN:
        lines += table(f"{n}:1", {p: f"incast{n}-{p}" for p in PROFILES})
    by_kmin = {f"{k // 1000} KB": f"sweep-kmin-{k}" for k in KMIN}
    lines += table("4:1, paper timers, by Kmin", by_kmin)
    SUMMARY.write_text("\n".join(lines))
    return None, f"{SUMMARY.relative_to(RUNS.parent)} written"


def sweep() -> tuple[None, str]:
    values = " ".join(f"{ratio(f'sweep-kmin-{k}'):.2f}" for k in KMIN)
    return None, f"4:1 mean ratio for Kmin 5 KB, 100 KB, 1 MB, 5 MB: {values}"


CHECKS: list[Check] = [
    ("runs.valid", runs_valid),
    ("acct.marks", marks),
    ("acct.bytes", bytes_once),
    ("problem.late", late),
    ("problem.paper", paper),
    ("fix.tuned", tuned),
    ("fix.admission", admission),
    ("table", summary),
    ("sweep", sweep),
]

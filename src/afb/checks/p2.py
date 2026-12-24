"""Phase 2: every port is shaped as designed, and the links are the bottleneck."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from functools import cache
from typing import Any

from afb import ROOT
from afb.checks.p1 import fabric, parallel
from afb.checks.report import Check
from afb.lab import calibrate, counters, tc
from afb.lab.frrjson import container_name, require_nodes


def tc_render() -> tuple[bool, str]:
    golden = "tests/golden/tc_leaf0_paper_100m.txt"
    same = tc.render(fabric(), "paper", 100_000_000)["leaf0"] == (ROOT / golden).read_text()
    return same, f"leaf0 batch {'matches' if same else 'differs from'} {golden}"


@cache
def paper_qdiscs() -> dict[tuple[str, str], dict[str, dict[str, Any]]]:
    """{(node, port): {parent or "root": qdisc}} after applying the paper profile."""
    require_nodes(fabric().nodes)
    if "AFB_RATE_BPS" not in os.environ:
        calibration()
    tc.apply(fabric(), "paper", calibrate.current_rate())
    devs = tc.ports(fabric())
    stats = dict(zip(devs, parallel(counters.qdisc_stats, devs), strict=True))
    return {
        (node, dev): {q.get("parent", "root"): q for q in stats[node] if q["dev"] == dev}
        for node in devs
        for dev in devs[node]
    }


def tc_apply() -> tuple[bool, str]:
    def right(node: str, port: dict[str, dict[str, Any]]) -> bool:
        data = "pfifo" if node.startswith("gpu") else "red"
        found = [
            (port.get(p, {}).get("kind"), port.get(p, {}).get("handle"))
            for p in ("root", "1:10", "1:20")
        ]
        return found == [("htb", "1:"), ("pfifo", "10:"), (data, "20:")]

    qdiscs = paper_qdiscs()
    ok = sum(right(node, port) for (node, _), port in qdiscs.items())
    return ok == 40, (
        f"{ok}/{len(qdiscs)} ports have htb root 1:, pfifo 10: and the profile's data qdisc 20:"
    )


def tc_red() -> tuple[bool, str]:
    want = {"limit": 1_000_000, "min": 5_000, "max": 200_000, "ecn": True}
    reds = [
        p.get("1:20", {}) for (node, _), p in paper_qdiscs().items() if not node.startswith("gpu")
    ]
    ok = sum(want.items() <= q.get("options", {}).items() for q in reds)
    return ok == len(reds) == 24, (
        f"{ok}/{len(reds)} switch data qdiscs show limit 1000000b min 5000b max 200000b ecn"
    )


@cache
def calibration() -> dict[str, Any]:
    """The stored calibration if it is newer than the lab, else a fresh one."""
    require_nodes(fabric().nodes)
    started = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container_name("leaf0")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if calibrate.FILE.exists():
        report: dict[str, Any] = json.loads(calibrate.FILE.read_text())
        if datetime.fromisoformat(report["finished_at"]) > datetime.fromisoformat(started):
            return report
    return calibrate.calibrate()


def calib(test: str) -> Callable[[], tuple[bool, str]]:
    def check() -> tuple[bool, str]:
        ok, detail = calibration()["attempts"][-1]["tests"][test]
        return ok, detail

    return check


def calib_rate() -> tuple[bool, str]:
    report = calibration()
    return report["passed"], f"{report['rate_bps'] / 1e6:g} Mbit/s in runs/calibration.json"


CHECKS: list[Check] = [
    ("tc.render", tc_render),
    ("tc.apply", tc_apply),
    ("tc.red", tc_red),
    ("calib.headroom", calib("headroom")),
    ("calib.accuracy", calib("accuracy")),
    ("calib.cpu", calib("cpu")),
    ("calib.linearity", calib("linearity")),
    ("calib.fullload", calib("fullload")),
    ("calib.rate", calib_rate),
]

"""Run build/afbsim and read its JSON lines."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from afb import ROOT
from afb.collectives.schedule import Scenario, Transfer
from afb.kpi.metrics import iteration_times_ns

BINARY = ROOT / "build/afbsim"


@dataclass(frozen=True)
class Output:
    transfers: dict[int, dict[str, int]]
    ports: dict[str, dict[str, int]]  # "leaf0 eth5": counters
    qps: dict[int, dict[str, int]]
    summary: dict[str, Any]


def parse(text: str) -> Output:
    transfers, ports, qps = {}, {}, {}
    summary: dict[str, Any] = {}
    for line in text.splitlines():
        record = json.loads(line)
        kind = record.pop("type")
        if kind == "transfer":
            transfers[record.pop("id")] = record
        elif kind == "port":
            ports[f"{record.pop('node')} {record.pop('port')}"] = record
        elif kind == "qp":
            qps[record.pop("id")] = record
        else:
            summary = record
    if not summary:
        raise ValueError("the simulator output has no summary line")
    return Output(transfers, ports, qps, summary)


def simulate(source: Path, text: str) -> Output:
    """Write the input file, run it, and keep the output next to it."""
    built = BINARY.stat().st_mtime if BINARY.exists() else 0
    if any(f.stat().st_mtime > built for f in (ROOT / "sim/src").iterdir()):
        raise RuntimeError("build/afbsim is missing or older than sim/src: run make sim")
    source.write_text(text)
    done = subprocess.run([str(BINARY), str(source)], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"{source}: {done.stderr.strip()}")
    source.with_suffix(".jsonl").write_text(done.stdout)
    return parse(done.stdout)


def jct_s(scn: Scenario, transfers: Sequence[Transfer], out: Output) -> list[float]:
    """Seconds per measured iteration, by the same rule as for a lab run."""
    received = [[i, t["end_ps"] / 1000] for i, t in out.transfers.items() if t["end_ps"] >= 0]
    times = iteration_times_ns([asdict(t) for t in transfers], {0: {"received": received}}, 0)
    return [t / 1e9 for t in times[scn.warmup :]]

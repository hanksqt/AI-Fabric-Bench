"""Turn transfers into a job file, run the agents and collect what they measured."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from afb import RUNS
from afb.collectives.schedule import Transfer
from afb.lab.calibrate import start_module
from afb.lab.gen import Fabric

START_DELAY_S = 2.0
REFERENCE_BPS = 40_000_000_000  # the DCQCN paper's link speed; lab time runs slower by R / this
RTO_REFERENCE_NS = 250_000


def scale_time(reference_ns: int, rate_bps: int) -> int:
    """A time constant at 40 Gbps, stretched to the lab's link rate (spec Section 2.6)."""
    return reference_ns * REFERENCE_BPS // rate_bps


def qpn(local_rank: int, peer_rank: int, q: int) -> int:
    return 0x100000 | local_rank << 12 | peer_rank << 8 | q


def qp_table(
    fabric: Fabric,
    transfers: Sequence[Transfer],
    rate_bps: int,
    sport: Callable[[int, int, int], int],
    nvlink: bool = True,
) -> list[dict[str, Any]]:
    """One entry per (src, dst, q) in use. GPUs of one server talk over NVLink if allowed."""
    table = []
    for src, dst, q in dict.fromkeys((t.src, t.dst, t.q) for t in transfers):
        a, b = fabric.gpus[src], fabric.gpus[dst]
        local = nvlink and a.server == b.server
        table.append(
            {
                "src": src,
                "dst": dst,
                "q": q,
                "qpn": qpn(src, dst, q),
                "peer_qpn": qpn(dst, src, q),
                "src_ip": a.nvlink_ip if local else a.ip,
                "dst_ip": b.nvlink_ip if local else b.ip,
                "sport": sport(src, dst, q),
                "line_bps": rate_bps * (fabric.nvlink_factor if local else 1),
            }
        )
    return table


def make_job(
    run_id: str,
    transfers: Sequence[Transfer],
    qps: list[dict[str, Any]],
    rate_bps: int,
    limit_s: float,
    seed: int = 0,
) -> dict[str, Any]:
    """Everything the agents need. limit_s is how long after the start a hung run gives up."""
    start = time.monotonic_ns() + int(START_DELAY_S * 1e9)
    return {
        "run_id": run_id,
        "seed": seed,
        "rate_bps": rate_bps,
        "t_start_ns": start,
        "deadline_ns": start + int(limit_s * 1e9),
        "rto_ns": scale_time(RTO_REFERENCE_NS, rate_bps),
        "qps": qps,
        "transfers": [asdict(t) for t in transfers],
        "host_uid": os.getuid(),
        "host_gid": os.getgid(),
    }


def execute(fabric: Fabric, job: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Run one agent per rank that sends or receives. Returns {rank: its result file}."""
    folder = RUNS / job["run_id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "job.json").write_text(json.dumps(job) + "\n")
    ranks = sorted({r for q in job["qps"] for r in (q["src"], q["dst"])})
    for r in ranks:  # a result from an older run must never stand in for a dead agent
        (folder / f"rank{r}.json").unlink(missing_ok=True)
    path = f"/afb-run/{job['run_id']}/job.json"
    agents = {
        r: start_module(fabric.gpus[r].name, "afb.agent", f"--job={path}", f"--rank={r}")
        for r in ranks
    }
    limit = (job["deadline_ns"] - time.monotonic_ns()) / 1e9 + 30
    results = {}
    for r, proc in agents.items():
        _, stderr = proc.communicate(timeout=max(limit, 1))
        results[r] = _read_result(folder, r, stderr)
    return results


def _read_result(folder: Path, rank: int, stderr: str) -> dict[str, Any]:
    path = folder / f"rank{rank}.json"
    if not path.exists():
        return {"rank": rank, "errors": [f"no result file: {stderr.strip() or 'agent died'}"]}
    result: dict[str, Any] = json.loads(path.read_text())
    return result

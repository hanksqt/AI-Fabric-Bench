"""Run a scenario: job file out, agents started, results and counters in, run.json written."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from afb import ROOT, RUNS
from afb.agent.loop import CONTROL_SPORT
from afb.collectives.schedule import CONTROL_QP, Scenario, Transfer, schedule
from afb.dcqcn.profiles import PROFILES, Profile, scale_time, scaled
from afb.kpi import metrics
from afb.kpi.roofline import roofline_s
from afb.lab import counters, tc
from afb.lab.calibrate import current_rate, start_module
from afb.lab.frrjson import require_nodes
from afb.lab.gen import Fabric, load_fabric
from afb.lab.probe import choose_sports

START_DELAY_S = 2.0
RTO_REFERENCE_NS = 250_000


def load_scenario(name: str, fabric: Fabric) -> Scenario:
    path = ROOT / "scenarios" / f"{name}.yaml"
    data = yaml.safe_load(path.read_text())
    unknown = data.keys() - {f.name for f in fields(Scenario)}
    if unknown:
        raise ValueError(f"{path.name}: unknown field {' '.join(sorted(unknown))}")
    for key in ("senders", "joiners"):
        data[key] = tuple(fabric.gpu(gpu).rank for gpu in data.get(key, ()))
    if "target" in data:
        data["target"] = fabric.gpu(data["target"]).rank
    if "seeds" in data:
        data["seeds"] = tuple(data["seeds"])
    return Scenario(id=name, **data)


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
    dcqcn: Profile | None = None,
    duration_ms: int = 0,
) -> dict[str, Any]:
    """Everything the agents need. limit_s is how long after the start a hung run gives up.

    With duration_ms the agents stop then and leave their messages unfinished.
    """
    start = time.monotonic_ns() + int(START_DELAY_S * 1e9)
    return {
        "run_id": run_id,
        "seed": seed,
        "rate_bps": rate_bps,
        "t_start_ns": start,
        "deadline_ns": start + int(limit_s * 1e9),
        "stop_ns": start + duration_ms * 1_000_000 if duration_ms else None,
        "rto_ns": scale_time(RTO_REFERENCE_NS, rate_bps),
        "dcqcn": asdict(dcqcn) if dcqcn else None,  # already scaled to this rate
        "qps": qps,
        "transfers": [asdict(t) for t in transfers],
        "host_uid": os.getuid(),
        "host_gid": os.getgid(),
    }


def execute(fabric: Fabric, job: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Run one agent per rank that sends or receives. Returns {rank: its result file}."""
    folder: Path = RUNS / job["run_id"]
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


def snapshot(fabric: Fabric) -> dict[str, Any]:
    """Every kernel counter a run is judged by."""
    with ThreadPoolExecutor(16) as pool:
        queues = pool.map(counters.port_queues, fabric.nodes)
        links = pool.map(counters.link_stats, fabric.switches)
        udp = pool.map(counters.snmp_udp, [g.name for g in fabric.gpus])
        return {
            "queues": dict(zip(fabric.nodes, queues, strict=True)),
            "uplink_tx_bytes": {
                node: {dev: s["tx"]["bytes"] for dev, s in stats.items() if dev.startswith("eth")}
                for node, stats in zip(fabric.switches, links, strict=True)
            },
            "udp": dict(zip([g.name for g in fabric.gpus], udp, strict=True)),
        }


def git_commit() -> str:
    describe = ["git", "describe", "--always", "--abbrev=40", "--dirty"]
    return subprocess.run(describe, capture_output=True, text=True, cwd=ROOT).stdout.strip()


def run(scn: Scenario, seed: int) -> Path:
    """Run one scenario with one seed on the lab. Returns the folder with run.json."""
    fabric, rate = load_fabric(), current_rate()
    require_nodes(fabric.nodes)
    tc.apply(fabric, scn.cc_profile, rate, scn.oversub)

    transfers = schedule(scn, range(len(fabric.gpus)), rate)
    data = dict.fromkeys((t.src, t.dst, t.q) for t in transfers if t.q != CONTROL_QP)
    sports = choose_sports(scn.sport_mode, data, {}, seed)
    qps = qp_table(
        fabric,
        transfers,
        rate,
        lambda src, dst, q: sports.get((src, dst, q), CONTROL_SPORT),
        nvlink=scn.collective not in ("incast", "converge"),
    )
    profile = PROFILES.get(scn.cc_profile)
    iteration_s = roofline_s(scn, rate) + scn.compute_ms / 1000
    job = make_job(
        f"{scn.id}-s{seed}-{datetime.now():%Y%m%dT%H%M%S}",
        transfers,
        qps,
        rate,
        limit_s=3 * iteration_s * (scn.warmup + scn.iterations) + 30,
        seed=seed,
        dcqcn=scaled(profile, rate) if profile else None,
        duration_ms=scn.duration_ms,
    )
    before, cpu = snapshot(fabric), counters.cpu_times()
    results = execute(fabric, job)
    idle, after = counters.idle_fraction(cpu, counters.cpu_times()), snapshot(fabric)

    folder: Path = RUNS / job["run_id"]
    kpi: dict[str, Any] = {"ce_to_rate_cut_median_ns": metrics.ce_to_rate_cut_ns(results)}
    if scn.collective == "converge":
        kpi["convergence_s"] = metrics.convergence_s(results, scn, rate)
    record = {
        "run_id": job["run_id"],
        "scenario": asdict(scn),
        "seed": seed,
        "rate_bps": rate,
        "git_commit": git_commit(),
        "machine": json.loads((RUNS / "machine.json").read_text()),
        "images": (ROOT / "images/images.lock").read_text().splitlines(),
        "sports": [[*qp, port] for qp, port in sports.items()],
        "counters_before": before,
        "counters_after": after,
        "host_cpu_idle": idle,
        "errors": [f"rank{r}: {e}" for r, result in results.items() for e in result["errors"]],
        "kpi": kpi,
    }
    (folder / "run.json").write_text(json.dumps(record, indent=1) + "\n")
    return folder


def load_run(folder: Path) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """(run.json, {rank: result}) of a finished run."""
    record = json.loads((folder / "run.json").read_text())
    ranks = (json.loads(p.read_text()) for p in sorted(folder.glob("rank*.json")))
    return record, {r["rank"]: r for r in ranks}

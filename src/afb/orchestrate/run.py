"""Run a scenario: job file out, agents started, results and counters in, run.json written."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from afb import ROOT, RUNS
from afb.agent.loop import CONTROL_SPORT
from afb.collectives.schedule import CONTROL_QP, Scenario, Transfer, schedule
from afb.dcqcn.profiles import PROFILES, RTO_REFERENCE_NS, Profile, scale_time, scaled
from afb.kpi import metrics
from afb.kpi.roofline import roofline_s
from afb.lab import calibrate, counters, tc
from afb.lab.calibrate import current_rate, finish, owner, start_module
from afb.lab.checks_bgp import kernel_multipath_width
from afb.lab.frrjson import container_name, output, require_nodes
from afb.lab.gen import Fabric, load_fabric
from afb.lab.probe import candidates, choose_sports, probe, spray_sports
from afb.orchestrate.validate import did_not_finish, load_run, validate

START_DELAY_S = 2.0
SAMPLE_MS = 20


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


def rto_ns(scn: Scenario, rate_bps: int) -> int:
    """The spec's timeout, unless a packet can sit longer than that in a full queue.

    With the 6 MB queue of nocc-deep it can: 100 ms then resends data that is only waiting,
    which fills the queue further until it overflows.
    """
    drain = tc.drain_ns(scn.cc_profile, rate_bps, scn.oversub)
    return max(scale_time(RTO_REFERENCE_NS, rate_bps), drain)


def make_job(
    run_id: str,
    transfers: Sequence[Transfer],
    qps: list[dict[str, Any]],
    rate_bps: int,
    limit_s: float,
    seed: int = 0,
    dcqcn: Profile | None = None,
    duration_ms: int = 0,
    rto_ns: int | None = None,
    admission: bool = False,
    transport: str = "gbn",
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
        "rto_ns": rto_ns or scale_time(RTO_REFERENCE_NS, rate_bps),
        "dcqcn": asdict(dcqcn) if dcqcn else None,  # already scaled to this rate
        "admission": admission,
        "transport": transport,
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
    try:
        for r, proc in agents.items():
            _, stderr = proc.communicate(timeout=max(limit, 1))
            results[r] = _read_result(folder, r, stderr)
    except BaseException:  # Ctrl-C too: agents live in the containers and would go on sending
        for r, proc in agents.items():
            proc.kill()
            stop_agent(fabric.gpus[r].name, job["run_id"])
        raise
    return results


def stop_agent(node: str, run_id: str) -> None:
    """End the agent of this run, if it still runs. The run id keeps every other one safe."""
    argv = [
        "docker",
        "exec",
        container_name(node),
        "pkill",
        "-f",
        f"afb.agent .*/{run_id}/job.json",
    ]
    subprocess.run(argv, capture_output=True, timeout=10)


def _read_result(folder: Path, rank: int, stderr: str) -> dict[str, Any]:
    path = folder / f"rank{rank}.json"
    if not path.exists():  # write it down: validate() only sees what is in the folder
        dead = {"rank": rank, "errors": [f"no result file: {stderr.strip() or 'agent died'}"]}
        path.write_text(json.dumps(dead) + "\n")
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
            "tx_bytes": {
                node: {dev: s["tx"]["bytes"] for dev, s in stats.items() if dev.startswith("eth")}
                for node, stats in zip(fabric.switches, links, strict=True)
            },
            "udp": dict(zip([g.name for g in fabric.gpus], udp, strict=True)),
        }


def git_commit() -> str:
    describe = ["git", "describe", "--always", "--abbrev=40", "--dirty"]
    return subprocess.run(describe, capture_output=True, text=True, cwd=ROOT).stdout.strip()


def fingerprint(*paths: str) -> str:
    """One hash over every file below these paths."""
    digest = hashlib.sha256()
    for path in paths:
        root = ROOT / path
        if not root.exists():
            raise FileNotFoundError(root)
        files = sorted(root.rglob("*")) if root.is_dir() else [root]
        for f in files:
            if f.is_file() and "__pycache__" not in f.parts:
                digest.update(f"{f.relative_to(ROOT)}\n".encode() + f.read_bytes())
    return digest.hexdigest()[:16]


def lab_code() -> str:
    """The network a run went through: topology, images, shaping."""
    # Not all of lab/: containerlab keeps its own state there, which changes on every deploy.
    lab = ("lab/fabric.yaml", "lab/afb.clab.yml", "lab/configs")
    return fingerprint(*lab, "images", "src/afb/lab/tc.py")


def run_code() -> str:
    """Everything of ours that shapes the traffic. Reports and KPIs are not in it."""
    parts = ("wire", "transport", "dcqcn", "collectives", "agent", "sampler")
    return fingerprint(*(f"src/afb/{p}" for p in parts), "src/afb/lab/probe.py")


@cache  # what this process has loaded, even if the files change during a long batch
def kpi_code() -> str:
    return fingerprint("src/afb/kpi", "src/afb/orchestrate/validate.py")


def calibration() -> dict[str, Any] | None:
    """The tests the link rate passed. CI sets a rate by hand and has none."""
    if not calibrate.FILE.exists():
        return None
    report = json.loads(calibrate.FILE.read_text())
    return {"finished_at": report["finished_at"], **report["attempts"][-1]}


def ecmp_widths(fabric: Fabric) -> dict[str, int]:
    """Next hops of each leaf toward the other leaf, the smallest over all remote GPUs."""
    widths = {}
    for leaf in fabric.leaves:
        routes = json.loads(output(leaf.name, ["ip", "-j", "route", "show"]))
        remote = [f"{g.leaf_ip}/31" for g in fabric.gpus if g.leaf != leaf.name]
        widths[leaf.name] = min(kernel_multipath_width(routes, prefix) for prefix in remote)
    return widths


@contextmanager
def samplers(fabric: Fabric, run_id: str) -> Iterator[None]:
    """One queue sampler per switch; closing its input ends it, even if we crash."""
    procs = {
        sw: start_module(
            sw,
            "afb.sampler",
            f"--out=/afb-run/{run_id}/queues-{sw}.csv",
            f"--owner={owner()}",
            f"--period-ms={SAMPLE_MS}",
            stdin=True,
        )
        for sw in fabric.switches
    }
    try:
        yield
    finally:
        for sw, proc in procs.items():
            finish(sw, proc, 30)


def run_once(scn: Scenario, seed: int, prefix: str = "") -> Path:
    """Run one scenario with one seed on the lab. Returns the folder with run.json."""
    fabric, rate = load_fabric(), current_rate()
    require_nodes(fabric.nodes)
    tc.apply(fabric, scn.cc_profile, rate, scn.oversub)

    transfers = schedule(scn, range(len(fabric.gpus)), rate)
    data = dict.fromkeys((t.src, t.dst, t.q) for t in transfers if t.q != CONTROL_QP)
    nvlink = scn.collective not in ("incast", "converge")
    ports = candidates(scn.sport_mode, list(data), seed)
    probe_map = probe(
        fabric,
        [
            (src, dst, port)
            for (src, dst, _), drawn in ports.items()
            if fabric.path(src, dst, nvlink) == "spine"
            for port in drawn
        ],
    )
    if scn.sport_mode == "spray":
        sports = spray_sports(ports, probe_map)
    else:
        one = choose_sports(scn.sport_mode, ports, probe_map, fabric)
        sports = {qp: [port] for qp, port in one.items()}
    qps = qp_table(
        fabric,
        transfers,
        rate,
        lambda src, dst, q: sports.get((src, dst, q), [CONTROL_SPORT])[0],
        nvlink,
    )
    for qp in qps:
        if len(pool := sports.get((qp["src"], qp["dst"], qp["q"]), ())) > 1:
            qp["spray"] = pool
    profile = PROFILES.get(scn.cc_profile)
    iteration_s = roofline_s(scn, rate) + scn.compute_ms / 1000
    before = snapshot(fabric)
    job = make_job(
        f"{prefix}{scn.id}-s{seed}-{datetime.now():%Y%m%dT%H%M%S}",
        transfers,
        qps,
        rate,
        limit_s=3 * iteration_s * (scn.warmup + scn.iterations) + 30,
        seed=seed,
        dcqcn=scaled(profile, rate) if profile else None,
        duration_ms=scn.duration_ms,
        rto_ns=rto_ns(scn, rate),
        admission=scn.cc_profile == "admission",
        transport=scn.transport,
    )
    folder: Path = RUNS / job["run_id"]
    folder.mkdir(parents=True)
    with samplers(fabric, job["run_id"]):
        cpu = counters.cpu_times()
        execute(fabric, job)
        idle = counters.idle_fraction(cpu, counters.cpu_times())
    record = {
        "run_id": job["run_id"],
        "scenario": asdict(scn),
        "seed": seed,
        "rate_bps": rate,
        "git_commit": git_commit(),
        "lab_code": lab_code(),
        "run_code": run_code(),
        "machine": json.loads((RUNS / "machine.json").read_text()),
        "calibration": calibration(),
        "images": (ROOT / "images/images.lock").read_text().splitlines(),
        "sports": [[*qp, port] for qp, pool in sports.items() for port in pool],
        "probe_map": [[*key, spine] for key, spine in probe_map.items()],
        "counters_before": before,
        "counters_after": snapshot(fabric),
        "host_cpu_idle": idle,
        "ecmp_width": ecmp_widths(fabric),
    }
    write_record(folder, record)
    judge(folder)
    return folder


def write_record(folder: Path, record: dict[str, Any]) -> None:
    """Rename into place, so a crash never leaves half a run.json."""
    partial = folder / "run.json.tmp"
    partial.write_text(json.dumps(record, indent=1) + "\n")
    partial.rename(folder / "run.json")


def judge(folder: Path) -> None:
    """(Re)compute the verdict and the KPIs in run.json from what the run left behind."""
    verdict = validate(folder)
    record, results = load_run(folder)
    record |= {"valid": verdict.valid, "reasons": verdict.reasons, "kpi_code": kpi_code()}
    record["did_not_finish"] = did_not_finish(record, verdict.reasons)
    record |= {"kpi": {}, "kpi_labels": metrics.LABELS}
    if usable(record):
        job = json.loads((folder / "job.json").read_text())
        record["kpi"] = metrics.run_kpis(folder, record, job, results, load_fabric())
    write_record(folder, record)


def usable(record: dict[str, Any]) -> bool:
    """Valid, or without an end for a reason that is itself the result."""
    return bool(record["valid"] or record.get("did_not_finish"))


def run(scn: Scenario, seed: int, prefix: str = "") -> Path:
    """run_once, repeated one time if a validity gate rejected the run."""
    folder = run_once(scn, seed, prefix)
    record, _ = load_run(folder)
    if not usable(record):
        print(f"{folder.name} is invalid, once more: {'; '.join(record['reasons'][:3])}")
        folder = run_once(scn, seed, prefix)
    return folder


def find_run(scn: Scenario, seed: int, same_code: bool = False) -> Path | None:
    """The newest usable run of exactly this scenario, seed, link rate and lab."""
    want = json.loads(json.dumps(asdict(scn)))
    for folder in sorted(RUNS.glob(f"{scn.id}-s{seed}-*"), reverse=True):
        if not (folder / "run.json").exists():
            continue
        record = json.loads((folder / "run.json").read_text())
        if (
            (record["scenario"], record["rate_bps"]) == (want, current_rate())
            and record.get("lab_code") == lab_code()
            and (not same_code or record["run_code"] == run_code())
        ):
            if record["kpi_code"] != kpi_code():
                judge(folder)
                record = json.loads((folder / "run.json").read_text())
            if usable(record):
                return folder
    return None


def ensure(scn: Scenario, same_code: bool = False) -> dict[int, dict[str, Any]]:
    """{seed: run.json} for every seed of a scenario, running only what is missing.

    Checks accept a run made by earlier agent code on the same lab, and say so. make bench asks
    for same_code, so the report never mixes versions.
    """
    records = {}
    for seed in scn.seeds:
        folder = find_run(scn, seed, same_code) or run(scn, seed)
        records[seed] = json.loads((folder / "run.json").read_text())
    return records


def reused(records: Iterable[dict[str, Any]]) -> str:
    """A note for check output when some runs were made by earlier code, else nothing."""
    old = sum(r["run_code"] != run_code() for r in records)
    return f" ({old} of them by earlier agent code)" if old else ""

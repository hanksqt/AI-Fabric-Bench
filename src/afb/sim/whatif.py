"""Scenarios for the simulator: lab runs replayed, with PFC or without, and two of its own."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from datetime import datetime
from functools import cache
from pathlib import Path
from statistics import fmean, median
from typing import Any

import yaml

from afb import ROOT, RUNS
from afb.collectives.schedule import Scenario, Transfer, schedule
from afb.kpi.metrics import qp_spines, unfinished
from afb.kpi.roofline import HEADERS, roofline_s
from afb.lab.calibrate import current_rate
from afb.lab.gen import Fabric, load_fabric
from afb.orchestrate.run import (
    ensure,
    fingerprint,
    git_commit,
    load_scenario,
    qpn,
    usable,
    write_record,
)
from afb.sim.export import PROP_PS, Pfc, headroom, render
from afb.sim.parse import Output, jct_s, simulate
from afb.wire.bth import PAYLOAD

ENDLESS = 1 << 30
FRAMING = 1 + HEADERS / PAYLOAD
INCASTS = tuple(f"incast{n}-{p}" for n in (2, 4, 7) for p in ("paper", "tuned"))
LATENCY_FROM = ("dcqcn-check-2to1", *INCASTS)

type Settings = Mapping[str, Any]
type Record = dict[str, Any]
type Kpis = dict[str, Any]


def settings(name: str) -> Settings:
    data: Settings = yaml.safe_load((ROOT / f"scenarios/{name}.yaml").read_text())
    return data


def sim_code() -> str:
    """Everything that decides what a simulator run gives for an input."""
    return fingerprint("sim/src", "src/afb/sim", "src/afb/kpi")


def find_sim(name: str, seed: int, digest: str | None = None) -> Record | None:
    """The newest valid run by today's simulator, of this very input if a digest is given."""
    for path in sorted(RUNS.glob(f"{name}-s{seed}-*/run.json"), reverse=True):
        record: Record = json.loads(path.read_text())
        if record["valid"] and record["sim_code"] == sim_code():
            if digest in (None, record["input_sha256"]):
                return record
    return None


def simulated(
    name: str,
    seed: int,
    inputs: Mapping[str, str],
    kpis: Callable[[Mapping[str, Output]], Kpis],
    **more: Any,
) -> Record:
    """run.json of these inputs: the stored one if nothing changed, else a new run."""
    digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    if found := find_sim(name, seed, digest):
        return found
    folder: Path = RUNS / f"{name}-s{seed}-{datetime.now():%Y%m%dT%H%M%S}"
    folder.mkdir(parents=True)
    outputs = {label: simulate(folder / f"{label}.txt", text) for label, text in inputs.items()}
    values = kpis(outputs)
    record = {
        "run_id": folder.name,
        "scenario": {"id": name, **settings(name)},
        "seed": seed,
        "git_commit": git_commit(),
        "sim_code": sim_code(),
        "input_sha256": digest,
        **more,
        "valid": True,
        "reasons": [],
        "kpi": values,
        "kpi_labels": dict.fromkeys(values, "[SIMULATED]"),
    }
    write_record(folder, record)
    return record


def total(out: Output, key: str) -> int:
    return sum(port[key] for port in out.ports.values())


@cache
def lab(name: str) -> dict[int, Record]:
    """The lab runs of a scenario, by seed, with the time limit of those that did not finish."""
    runs = {seed: r for seed, r in ensure(load_scenario(name, load_fabric())).items() if usable(r)}
    for r in runs.values():
        if r["did_not_finish"]:
            job = json.loads((RUNS / r["run_id"] / "job.json").read_text())
            r["time_limit_s"] = (job["deadline_ns"] - job["t_start_ns"]) / 1e9
    return runs


@cache
def latency_ps() -> int:
    """From a marked packet at the receiver to the rate cut at the sender: median of all runs."""
    delays = [
        r["kpi"]["ce_to_rate_cut_median_ns"] for name in LATENCY_FROM for r in lab(name).values()
    ]
    return int(median(d for d in delays if d is not None) * 1000)


@cache
def jitter_ps() -> int:
    """How much later than usual a packet can be on an empty network: p99 minus p50, in the ring."""
    delays = [r["kpi"]["delay_us"] for r in lab("ring-rail").values()]
    return int(median(d["p99"] - d["p50"] for d in delays) * 1e6)


def pfc(want: Settings, rate_bps: int, prop_ps: int = PROP_PS) -> Pfc | None:
    if "xoff" not in want:
        return None
    return Pfc(want["xoff"], want["xon"], headroom(rate_bps, prop_ps))


def replay(name: str, seed: int, fabric: Fabric) -> Record:
    """A lab run again: same transfers, same paths, same queues, plus PFC if the file says so."""
    want, rate = settings(name), current_rate()
    scn, run = load_scenario(want["replay"], fabric), lab(want["replay"])[seed]
    transfers = schedule(scn, range(len(fabric.gpus)), rate)
    paused, limit_s = pfc(want, rate), 0.0
    if not paused:  # the headroom of a PFC port is worked out for frames that are never late
        limit_s = run.get("time_limit_s", 0.0)
    text = render(
        fabric,
        replace(scn, duration_ms=round(limit_s * 1000)),
        rate,
        {qp: used[0] for qp, used in qp_spines(run).items()},  # the simulator cannot spray
        latency_ps(),
        seed,
        paused,
        transfers,
        0 if paused else jitter_ps(),
    )
    best, compute = roofline_s(scn, rate), scn.compute_ms / 1000

    def kpis(outputs: Mapping[str, Output]) -> Kpis:
        out = outputs["input"]
        seconds = out.summary["end_ps"] / 1e12
        times: Kpis
        if not out.summary["open_transfers"]:
            jct = jct_s(scn, transfers, out)
            times = {"jct_s": jct, "jct_ratio": fmean(jct) / (best + compute)}
        elif limit_s:
            ends = [[i, t["end_ps"]] for i, t in out.transfers.items() if t["end_ps"] >= 0]
            done = {0: {"received": ends}}
            times = unfinished([asdict(t) for t in transfers], done, limit_s, best, compute)
        else:
            raise RuntimeError(f"{name}: {out.summary['open_transfers']} transfers never finished")
        return {
            **times,
            "drops": total(out, "drops"),
            "ecn_marks": total(out, "marks"),
            "pause_frames": total(out, "pause_tx"),
            "pause_per_s": total(out, "pause_tx") / seconds,
            "paused_share": max(p["paused_ps"] for p in out.ports.values()) / 1e12 / seconds,
            "peak_ingress_bytes": max(p["max_ingress"] for p in out.ports.values()),
        }

    return simulated(name, seed, {"input": text}, kpis, lab_run=run["run_id"])


def victim(name: str, seed: int, fabric: Fabric) -> Record:
    """Shares of the line rate for the victim and the incast, with PFC and without."""
    want, rate = settings(name), current_rate()
    target, hurt = fabric.gpu(want["target"]).rank, want["victim"]
    flows = {(fabric.gpu(g).rank, target, 0): spine for g, spine in want["incast"].items()}
    senders = tuple(src for src, _, _ in flows)
    key = (fabric.gpu(hurt["src"]).rank, fabric.gpu(hurt["dst"]).rank, 0)
    flows[key] = hurt["spine"]
    transfers = [Transfer(i, src, dst, ENDLESS) for i, (src, dst, _) in enumerate(flows)]
    spines = {qp: spine for qp, spine in flows.items() if spine}
    inputs = {}
    for label, profile in want["profiles"].items():
        scn = Scenario(
            id=name,
            collective="converge",  # endless flows over the fabric for a fixed time
            cc_profile=profile,
            senders=senders,
            target=target,
            duration_ms=want["duration_ms"],
        )
        for mode, setting in (("pfc", pfc(want, rate)), ("lossy", None)):
            inputs[f"{label}-{mode}"] = render(
                fabric, scn, rate, spines, latency_ps(), seed, setting, transfers
            )

    def kpis(outputs: Mapping[str, Output]) -> Kpis:
        result: Kpis = {}
        for label, out in outputs.items():
            line = rate / 8 * want["duration_ms"] / 1000
            share = {qp: out.qps[qpn(*qp)]["rx_bytes"] * FRAMING / line for qp in flows}
            result[label] = {
                "victim_share": share[key],
                "incast_share": sum(share.values()) - share[key],
                "drops": total(out, "drops"),
                "pause_frames": total(out, "pause_tx"),
            }
        return result

    return simulated(name, seed, inputs, kpis)


def star_input(want: Settings, seed: int) -> str:
    n, rate, prop = want["senders"], want["rate_bps"], want["prop_ps"]
    room = headroom(rate, prop)
    out = ["afbsim 1", f"param seed {seed}", f"param duration_ps {want['duration_ms'] * 10**9}"]
    out.append(f"param host_ctrl_latency_ps {want['host_ctrl_latency_ps']}")
    out.append(f"param rto_ps {want['rto_ps']}")
    out += ["node switch S", "node host R", *(f"node host H{i}" for i in range(n))]
    out.append(f"link S out R e rate_bps {rate} prop_ps {prop}")
    out += [f"link S in{i} H{i} e rate_bps {rate} prop_ps {prop}" for i in range(n)]
    out += [
        f"port S in{i} limit 1000000 red 0 0 0 pfc 1 xoff {want['xoff']} xon {want['xon']}"
        f" headroom {room}"
        for i in range(n)
    ]
    out += [f"qp {i} src H{i} dst R path S:out rpath S:in{i}" for i in range(n)]
    out += [f"transfer {i} qp {i} bytes {ENDLESS} deps - compute_ps 0" for i in range(n)]
    return "\n".join([*out, "end", ""])


def star(name: str, seed: int, _: Fabric) -> Record:
    """PAUSE frames per second on one sender's cable, share of time paused, drops."""
    want = settings(name)

    def kpis(outputs: Mapping[str, Output]) -> Kpis:
        out, seconds = outputs["input"], want["duration_ms"] / 1000
        hosts = [port for label, port in out.ports.items() if label.startswith("H")]
        received = sum(qp["rx_bytes"] for qp in out.qps.values())
        return {
            "senders": want["senders"],
            "pause_per_s": fmean(h["pause_rx"] for h in hosts) / seconds,
            "paused_share": fmean(h["paused_ps"] for h in hosts) / 1e12 / seconds,
            "drops": total(out, "drops"),
            "goodput_share": received * FRAMING * 8 / seconds / want["rate_bps"],
        }

    return simulated(name, seed, {"input": star_input(want, seed)}, kpis)


KINDS: dict[str, Callable[[str, int, Fabric], Record]] = {
    "replay": replay,
    "victim": victim,
    "star": star,
}


def run_sim(name: str, fabric: Fabric) -> dict[int, Record]:
    """{seed: run.json} of a simulator scenario."""
    want = settings(name)
    return {seed: KINDS[want["kind"]](name, seed, fabric) for seed in want["seeds"]}

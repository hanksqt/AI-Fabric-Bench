"""Prove that at the chosen rate the links, not Python or the CPU, set the speed (Phase 2)."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from afb import RUNS
from afb.agent.calib import FRAME
from afb.lab import counters, tc
from afb.lab.frrjson import NodeCommandError, container_name
from afb.lab.gen import Fabric, load_fabric

FILE = RUNS / "calibration.json"
MIN_RATE = 25_000_000


def current_rate() -> int:
    """The link rate every phase uses: AFB_RATE_BPS (CI only), else the calibrated rate."""
    if os.environ.get("AFB_RATE_BPS"):
        return int(os.environ["AFB_RATE_BPS"])
    if FILE.exists():
        return int(json.loads(FILE.read_text())["rate_bps"])
    raise RuntimeError("no calibrated rate: run make calibrate, or set AFB_RATE_BPS in CI")


def start_module(node: str, module: str, *argv: str, stdin: bool = False) -> subprocess.Popen[str]:
    """Start python3 -m <module> in a node, from the read-only source mount."""
    cmd = ["docker", "exec", "-e", "PYTHONPATH=/afb/src", *(["-i"] if stdin else [])]
    return subprocess.Popen(
        [*cmd, container_name(node), "python3", "-m", module, *argv],
        stdin=subprocess.PIPE if stdin else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def owner() -> str:
    """uid:gid for output files: containers write as root, the results belong to the user."""
    return f"{os.getuid()}:{os.getgid()}"


def finish(node: str, proc: subprocess.Popen[str], timeout: float, text: str | None = None) -> str:
    """Send text to its input if given, wait for its end, return its output."""
    out, err = proc.communicate(text, timeout=timeout)
    if proc.returncode != 0:
        raise NodeCommandError(f"{node}: {err.strip() or f'exit code {proc.returncode}'}")
    return out


class Traffic:
    """One round of calib senders and sinks, with results read back from runs/<run_id>/."""

    def __init__(self, fabric: Fabric, run_id: str) -> None:
        self.fabric = fabric
        self.dir = RUNS / run_id
        self.dir.mkdir(parents=True, exist_ok=True)

    def run(
        self,
        name: str,
        flows: dict[str, list[str]],
        rate_bps: int,
        seconds: float = 0,
        frames: int = 0,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Blast from every key of flows to its GPUs. Returns (senders, sinks) results."""
        targets = sorted({dst for dsts in flows.values() for dst in dsts})
        # A sink that expects an exact count stops early; the time limit only bounds a loss.
        limit = seconds + 2 if seconds else 3 * frames * FRAME * 8 / rate_bps + 5
        size = [f"--seconds={limit if frames else seconds + 2}", f"--frames={frames}"]
        sinks = {n: self._start(n, f"{name}-sink-{n}", "sink", *size) for n in targets}
        for node, proc in sinks.items():
            assert proc.stdout is not None
            if proc.stdout.readline().strip() != "ready":
                finish(node, proc, 5)
        senders = {
            node: self._start(
                node,
                f"{name}-blast-{node}",
                "blast",
                f"--src={self.fabric.gpu(node).ip}",
                f"--rate-bps={rate_bps}",
                f"--seconds={seconds}",
                f"--frames={frames}",
                "--dst",
                *(self.fabric.gpu(d).ip for d in dsts),
            )
            for node, dsts in flows.items()
        }
        for node, proc in [*senders.items(), *sinks.items()]:
            finish(node, proc, limit + 30)
        return (
            {n: self._read(f"{name}-blast-{n}") for n in senders},
            {n: self._read(f"{name}-sink-{n}") for n in sinks},
        )

    def _start(self, node: str, tag: str, mode: str, *argv: str) -> subprocess.Popen[str]:
        out = f"/afb-run/{self.dir.name}/{tag}.json"
        return start_module(
            node, "afb.agent.calib", f"--out={out}", f"--owner={owner()}", mode, *argv
        )

    def _read(self, tag: str) -> dict[str, Any]:
        result: dict[str, Any] = json.loads((self.dir / f"{tag}.json").read_text())
        return result


def frame_rate(sink: dict[str, Any]) -> float:
    return float((sink["frames"] - 1) / ((sink["last_ns"] - sink["first_ns"]) / 1e9))


def nic_drops(fabric: Fabric) -> int:
    """Drops inside our emulated NICs and NVLinks, on every GPU port."""
    with ThreadPoolExecutor(8) as pool:
        stats = pool.map(counters.qdisc_stats, [g.name for g in fabric.gpus])
        return sum(q["drops"] for node in stats for q in node if q["dev"] in ("eth1", "eth2"))


def socket_errors(fabric: Fabric) -> int:
    with ThreadPoolExecutor(8) as pool:
        udp = pool.map(counters.snmp_udp, [g.name for g in fabric.gpus])
        return sum(u["RcvbufErrors"] + u["SndbufErrors"] for u in udp)


def measure(fabric: Fabric, rate: int, run_id: str) -> dict[str, tuple[bool, str]]:
    """The five calibration tests at one rate: {test: (passed, detail)}."""
    traffic = Traffic(fabric, run_id)
    results: dict[str, tuple[bool, str]] = {}
    pair = {"gpu00": ["gpu10"]}

    tc.apply(fabric, "nocc", rate)
    tc.clear("gpu00", ["eth1"])
    tc.clear("leaf0", ["eth6"])
    _, sinks = traffic.run("headroom", pair, 0, seconds=5)
    got, need = frame_rate(sinks["gpu10"]), 4 * rate / (FRAME * 8)
    results["headroom"] = got >= need, f"{got:.0f} frames/s unshaped, need >= {need:.0f}"

    tc.apply(fabric, "nocc", rate)
    senders, sinks = traffic.run("accuracy", pair, rate * 12 // 10, seconds=10)
    share = 100 * frame_rate(sinks["gpu10"]) * FRAME * 8 / rate
    results["accuracy"] = (
        98.5 <= share <= 100.5,
        f"{share:.2f}% of {rate / 1e6:g} Mbit/s delivered (window 98.5 to 100.5)",
    )
    tx, rx = (100 * r["cpu_fraction"] for r in (senders["gpu00"], sinks["gpu10"]))
    results["cpu"] = (
        max(tx, rx) <= 50,
        f"sender {tx:.0f}% and sink {rx:.0f}% of one core (limit 50%)",
    )

    times = []
    for divisor in (1, 2, 4):
        tc.apply(fabric, "nocc", rate // divisor)
        _, sinks = traffic.run(f"linear{divisor}", pair, rate // divisor, frames=8192)
        if sinks["gpu10"]["frames"] != 8192:
            raise RuntimeError(f"linearity run lost frames: {sinks['gpu10']['frames']} of 8192")
        times.append(sinks["gpu10"]["last_ns"] - sinks["gpu10"]["first_ns"])
    half, quarter = times[1] / times[0], times[2] / times[0]
    results["linearity"] = (
        1.97 <= half <= 2.03 and 3.94 <= quarter <= 4.06,
        f"T(R/2)/T(R) = {half:.3f}, T(R/4)/T(R) = {quarter:.3f}",
    )

    tc.apply(fabric, "nocc", rate)
    everyone = {g.name: [p.name for p in fabric.gpus if p.server != g.server] for g in fabric.gpus}
    errors = socket_errors(fabric)
    with ThreadPoolExecutor(1) as pool:
        idle = pool.submit(counters.host_cpu_idle, 20)
        _, sinks = traffic.run("fullload", everyone, rate * 12 // 10, seconds=20)
    shares = [100 * frame_rate(s) * FRAME * 8 / rate for s in sinks.values()]
    good = sum(1 for s in shares if s >= 97)
    errors, drops = socket_errors(fabric) - errors, nic_drops(fabric)
    results["fullload"] = (
        good == len(shares) and idle.result() >= 0.20 and errors == 0 and drops == 0,
        f"{good}/{len(shares)} sinks >= 97% of R (lowest {min(shares):.1f}%), "
        f"host idle {100 * idle.result():.0f}%, {errors} socket drops, {drops} NIC drops",
    )
    return results


def calibrate(
    measure: Callable[[Fabric, int, str], dict[str, tuple[bool, str]]] = measure,
) -> dict[str, Any]:
    """Halve the rate until all five tests pass, then record the rate and every measurement."""
    fabric = load_fabric()
    rate = int(json.loads((RUNS / "machine.json").read_text())["initial_rate_bps"])
    attempts: list[dict[str, Any]] = []
    while True:
        started = datetime.now()
        run_id = f"calib-{started:%Y%m%dT%H%M%S}"
        results = measure(fabric, rate, run_id)
        attempts.append({"rate_bps": rate, "run_id": run_id, "tests": results})
        for name, (ok, detail) in results.items():
            print(f"{'pass' if ok else 'FAIL'} {rate // 10**6} Mbit/s {name}: {detail}", flush=True)
        passed = all(ok for ok, _ in results.values())
        if passed or rate // 2 < MIN_RATE:
            break
        rate //= 2
    report = {
        "rate_bps": rate,
        "passed": passed,
        "finished_at": datetime.now().astimezone().isoformat(),
        "attempts": attempts,
    }
    FILE.write_text(json.dumps(report, indent=2) + "\n")
    return report

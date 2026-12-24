"""Phase 3, outside check 1: scapy and tshark agree with our RoCEv2 packets, on the wire too."""

from __future__ import annotations

import json
import re
import subprocess
from functools import cache
from typing import Any

from afb import ROOT, RUNS
from afb.checks.p1 import fabric
from afb.checks.report import Check
from afb.lab.calibrate import finish, owner, start_module
from afb.lab.frrjson import container_name, docker_exec, require_nodes
from afb.pcap.roce import RocePacket, normalize_tsv, read_roce, tshark_tsv
from afb.wire.bth import CNP

GOLDEN = ROOT / "tests/golden"
REPEAT = 8
COUNT = 9 * REPEAT


def pytest_passes(selector: str, wanted: int) -> bool:
    """Run the unit tests that hold the golden values. At least this many have to pass."""
    out = subprocess.run(
        ["uv", "run", "pytest", "-q", *selector.split()], capture_output=True, text=True, cwd=ROOT
    )
    passed = re.search(r"\b(\d+) passed", out.stdout)
    return out.returncode == 0 and passed is not None and int(passed[1]) >= wanted


def golden_icrc() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_wire.py -k golden", 9)
    return ok, f"{'9/9' if ok else 'not all'} golden frames give the Phase 3 table ICRC"


def scapy() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_wire_scapy.py", 9)
    return ok, f"ICRC equals scapy 2.8.0 for {'9/9' if ok else 'not all'} frame kinds"


def roundtrip() -> tuple[bool, str]:
    ok = pytest_passes("tests/unit/test_wire.py -k 10000", 1)
    done = "10000/10000" if ok else "not all of 10000"
    return ok, f"{done} random headers encode and decode unchanged"


def tshark_golden() -> tuple[bool, str]:
    live = normalize_tsv(tshark_tsv(GOLDEN / "roce_frames.pcap"))
    want = normalize_tsv((GOLDEN / "roce_frames.tshark.tsv").read_text())
    ok = live == want and len(live) == 9
    return ok, f"roce_frames.pcap decodes {'exactly' if ok else 'NOT'} to roce_frames.tshark.tsv"


def by_flow(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Capture order per source port: control packets may overtake data in the priority class."""
    return sorted(rows, key=lambda row: row["sport"])


@cache
def capture() -> tuple[list[dict[str, Any]], list[RocePacket], list[dict[str, Any]]]:
    """(emit log, our decode, tshark's decode) of 72 packets sent gpu01 to gpu10 over a spine."""
    require_nodes(fabric().nodes)
    folder = RUNS / "p3"
    folder.mkdir(parents=True, exist_ok=True)
    f = "/afb-run/p3/gpu10.pcap"
    dump = subprocess.Popen(
        ["docker", "exec", container_name("gpu10"), "timeout", "20", "tcpdump", "-i", "eth1"]
        + ["-s", "0", "-c", str(COUNT), "--time-stamp-precision=nano", "-w", f]
        + ["udp", "port", "4791"],
        stderr=subprocess.PIPE,
        text=True,
    )
    assert dump.stderr is not None
    for line in dump.stderr:
        if "listening on" in line:
            break
    argv = ["emit", f"--src={fabric().gpu('gpu01').ip}", f"--dst={fabric().gpu('gpu10').ip}"]
    out = ["--out=/afb-run/p3/emit.json", f"--owner={owner()}"]
    sender = start_module("gpu01", "afb.agent.calib", *out, *argv, f"--repeat={REPEAT}")
    finish("gpu01", sender, 30)
    dump.communicate(timeout=30)
    docker_exec("gpu10", ["chown", owner(), f])
    log = json.loads((folder / "emit.json").read_text())["packets"]
    pcap = folder / "gpu10.pcap"
    ours = sorted(read_roce(pcap), key=lambda p: p.sport)
    return by_flow(log), ours, by_flow(normalize_tsv(tshark_tsv(pcap)))


def lab_capture() -> tuple[bool, str]:
    log, ours, _ = capture()
    ttls = " ".join(map(str, sorted({p.ttl for p in ours})))
    ok = len(log) == len(ours) == COUNT and ttls == "61"
    return (
        ok,
        f"{len(ours)}/{len(log)} emitted frames captured on gpu10 eth1, TTL {ttls}",
    )


def tshark_protocol() -> tuple[bool, str]:
    _, _, theirs = capture()
    n = sum(row["protocol"] == "RRoCE" for row in theirs)
    first = subprocess.run(["tshark", "--version"], capture_output=True, text=True).stdout
    version = first.split()[2].rstrip(".")
    return n == COUNT, f"{n}/{COUNT} frames shown as RRoCE by TShark {version}"


def agree(theirs: list[dict[str, Any]], ours: list[dict[str, Any]]) -> tuple[int, int]:
    """(rows equal in every field but the ICRC, rows with equal ICRC); tshark has none for a CNP."""

    def without_icrc(row: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in row.items() if k not in ("icrc", "protocol")}

    pairs = list(zip(theirs, ours, strict=True))
    return (
        sum(without_icrc(a) == without_icrc(b) for a, b in pairs),
        sum(a["icrc"] == b["icrc"] for a, b in pairs if b["opcode"] != CNP),
    )


def tshark_fields() -> tuple[bool, str]:
    log, _, theirs = capture()
    rows, icrcs = agree(theirs, log)
    return (rows, icrcs) == (COUNT, COUNT - REPEAT), (
        "opcode, destqp, psn, ackreq, reth, aeth and immdt match the emit log for "
        f"{rows}/{COUNT}, ICRC for {icrcs}/{COUNT - REPEAT} non-CNP"
    )


def netsniff_agree() -> tuple[bool, str]:
    log, ours, theirs = capture()
    decoded = [p.fields() for p in ours]
    rows, icrcs = agree(theirs, decoded)
    valid = sum(p.icrc_ok for p in ours)  # covers the CNPs, whose ICRC tshark does not show
    ok = (rows, icrcs, valid) == (COUNT, COUNT - REPEAT, COUNT) and decoded == log
    return ok, f"read_roce and tshark agree on every field for {rows}/{COUNT}"


def wire_ip() -> tuple[bool, str]:
    _, ours, _ = capture()
    ip = {(p.ip_id, p.df, p.udp_checksum) for p in ours}
    control = {(p.dscp, p.ecn) for p in ours if p.headers.bth.opcode in (0x11, 0x81)}
    data = {(p.dscp, p.ecn) for p in ours if p.headers.bth.opcode not in (0x11, 0x81)}
    ok = ip == {(0, True, 0)} and data == {(26, 2)} and control == {(48, 0)}
    if not ok:
        return False, f"(ID, DF, checksum) {ip}, data (DSCP, ECN) {data}, control {control}"
    return True, "IP ID 0, DF 1, UDP checksum 0, data DSCP 26 ECN 2, control DSCP 48 ECN 0"


CHECKS: list[Check] = [
    ("wire.golden_icrc", golden_icrc),
    ("wire.scapy", scapy),
    ("wire.roundtrip", roundtrip),
    ("tshark.golden", tshark_golden),
    ("lab.capture", lab_capture),
    ("tshark.protocol", tshark_protocol),
    ("tshark.fields", tshark_fields),
    ("netsniff.agree", netsniff_agree),
    ("wire.ip", wire_ip),
]

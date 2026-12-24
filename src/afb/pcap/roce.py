"""Read RoCEv2 packets from a capture, once with netsniff and our decoder, once with tshark."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from netsniff.capture.pcap import read_pcap
from netsniff.decode import decode_frame
from netsniff.decode.udp import Udp

from afb.wire.bth import ICRC, ROCE_PORT, Headers, WireError
from afb.wire.icrc import verify

# Our field name for each tshark field the project compares (names from TShark 4.2.2 and 4.6.4).
TSHARK_FIELDS = {
    "frame.len": "frame_len",
    "_ws.col.Protocol": "protocol",
    "ip.id": "ip_id",
    "ip.flags.df": "df",
    "ip.dsfield.dscp": "dscp",
    "ip.dsfield.ecn": "ecn",
    "udp.srcport": "sport",
    "udp.dstport": "dport",
    "udp.checksum": "udp_checksum",
    "infiniband.bth.opcode": "opcode",
    "infiniband.bth.destqp": "dest_qp",
    "infiniband.bth.psn": "psn",
    "infiniband.bth.a": "ack_req",
    "infiniband.reth.va": "va",
    "infiniband.reth.r_key": "rkey",
    "infiniband.reth.dmalen": "dmalen",
    "infiniband.aeth.syndrome": "syndrome",
    "infiniband.aeth.msn": "msn",
    "infiniband.immdt": "imm",
    "infiniband.invariant.crc": "icrc",
}


@dataclass(frozen=True, slots=True)
class RocePacket:
    ts: float
    frame_len: int
    src: str
    dst: str
    sport: int
    ttl: int
    ip_id: int
    df: bool
    dscp: int
    ecn: int
    udp_checksum: int
    headers: Headers
    payload_len: int
    icrc: int
    icrc_ok: bool

    def fields(self) -> dict[str, Any]:
        """The same keys and value types normalize_tsv gives, except the protocol column."""
        return {
            "frame_len": self.frame_len,
            "ip_id": self.ip_id,
            "df": int(self.df),
            "dscp": self.dscp,
            "ecn": self.ecn,
            "sport": self.sport,
            "dport": ROCE_PORT,
            "udp_checksum": self.udp_checksum,
            **self.headers.fields(),
            "icrc": self.icrc,
        }


def read_roce(path: str | Path) -> Iterator[RocePacket]:
    """Every UDP port 4791 packet that decodes as RoCEv2; anything else is skipped."""
    for frame in read_pcap(path):
        p = decode_frame(frame)
        if not isinstance(p.transport, Udp) or p.dst_port != ROCE_PORT or p.ip_version != 4:
            continue
        try:
            headers, end = Headers.unpack(p.payload)
        except WireError:
            continue
        ip = p.network
        yield RocePacket(
            ts=p.timestamp,
            frame_len=p.length,
            src=ip.src,
            dst=ip.dst,
            sport=p.src_port,
            ttl=ip.ttl,
            ip_id=ip.identification,
            df=ip.dont_fragment,
            dscp=ip.dscp,
            ecn=ip.ecn,
            udp_checksum=p.transport.checksum,
            headers=headers,
            payload_len=len(p.payload) - end - ICRC,
            icrc=int.from_bytes(p.payload[-ICRC:]),
            icrc_ok=verify(ip.src, ip.dst, p.src_port, p.payload),
        )


def tshark_tsv(path: str | Path) -> str:
    """tshark's own decode of a capture, one line per packet, with a header line."""
    fields = [arg for name in TSHARK_FIELDS for arg in ("-e", name)]
    # On standard input, because Ubuntu 26.04 confines tshark to certain folders.
    argv = ["tshark", "-r", "-", "-T", "fields", "-E", "separator=/t", "-E", "header=y"]
    out = subprocess.run([*argv, *fields], input=Path(path).read_bytes(), capture_output=True)
    if out.returncode != 0:
        reason = out.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"tshark exited {out.returncode} on {path}: {reason}")
    return out.stdout.decode()


def _value(name: str, text: str) -> int | str | None:
    first = text.split(",")[0]  # tshark repeats a field that occurs twice in the tree
    if name == "protocol":
        return first
    if first in ("", "True", "False"):
        return {"": None, "True": 1, "False": 0}[first]
    return int(first, 16 if name == "imm" else 0)  # tshark prints ImmDt as bare hex bytes


def normalize_tsv(text: str) -> list[dict[str, int | str | None]]:
    """tshark rows with numbers as integers, so a change in formatting does not matter."""
    header, *rows = [line.split("\t") for line in text.splitlines()]
    # TShark 4.6 prints the _ws.col.Protocol column name in lower case.
    ours = {column.lower(): name for column, name in TSHARK_FIELDS.items()}
    names = [ours[column.lower()] for column in header]
    return [{n: _value(n, v) for n, v in zip(names, row, strict=True)} for row in rows]

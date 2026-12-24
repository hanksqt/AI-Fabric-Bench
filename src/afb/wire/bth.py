"""RoCEv2 transport headers (spec Section 3.7)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

ROCE_PORT = 4791
P_KEY = 0xFFFF

WRITE_MIDDLE = 0x07

_BTH = struct.Struct(">BBHII")


@dataclass(frozen=True, slots=True)
class Bth:
    """Base Transport Header, 12 bytes. SE, M, PadCnt and TVer are always 0 here."""

    opcode: int
    dest_qp: int
    psn: int
    ack_req: bool = False
    fecn: bool = False
    becn: bool = False

    def pack(self) -> bytes:
        return _BTH.pack(
            self.opcode,
            0,
            P_KEY,
            self.fecn << 31 | self.becn << 30 | self.dest_qp,
            self.ack_req << 31 | self.psn,
        )

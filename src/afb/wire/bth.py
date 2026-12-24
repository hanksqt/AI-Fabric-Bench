"""RoCEv2 transport headers (spec Section 3.7)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

ROCE_PORT = 4791
P_KEY = 0xFFFF

WRITE_FIRST = 0x06
WRITE_MIDDLE = 0x07
WRITE_LAST = 0x08
WRITE_LAST_IMM = 0x09
WRITE_ONLY = 0x0A
WRITE_ONLY_IMM = 0x0B
ACKNOWLEDGE = 0x11
CNP = 0x81

SYNDROME_ACK = 0x1F
SYNDROME_NAK = 0x60  # PSN sequence error

PSN_MASK = 0xFFFFFF
PAYLOAD = 1024
OUTER = 42  # Ethernet 14, IPv4 20, UDP 8
ICRC = 4

_BTH = struct.Struct(">BBHII")
_RETH = struct.Struct(">QII")
_U32 = struct.Struct(">I")

_HAS_RETH = frozenset({WRITE_FIRST, WRITE_ONLY, WRITE_ONLY_IMM})
_HAS_IMM = frozenset({WRITE_LAST_IMM, WRITE_ONLY_IMM})
_EXT_LEN = {
    WRITE_FIRST: 16,
    WRITE_MIDDLE: 0,
    WRITE_LAST: 0,
    WRITE_LAST_IMM: 4,
    WRITE_ONLY: 16,
    WRITE_ONLY_IMM: 20,
    ACKNOWLEDGE: 4,
    CNP: 16,
}


class WireError(ValueError):
    """The bytes are not a RoCEv2 packet this project knows."""


def ext_len(opcode: int) -> int:
    """Bytes between the BTH and the payload."""
    try:
        return _EXT_LEN[opcode]
    except KeyError:
        raise WireError(f"opcode 0x{opcode:02x} is not used here") from None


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

    @classmethod
    def unpack(cls, buf: bytes, offset: int = 0) -> Bth:
        opcode, _, _, qp, psn = _BTH.unpack_from(buf, offset)
        return cls(
            opcode,
            qp & PSN_MASK,
            psn & PSN_MASK,
            bool(psn >> 31),
            bool(qp >> 31),
            bool(qp >> 30 & 1),
        )


@dataclass(frozen=True, slots=True)
class Reth:
    va: int
    rkey: int
    length: int

    def pack(self) -> bytes:
        return _RETH.pack(self.va, self.rkey, self.length)

    @classmethod
    def unpack(cls, buf: bytes, offset: int = 0) -> Reth:
        return cls(*_RETH.unpack_from(buf, offset))


@dataclass(frozen=True, slots=True)
class Aeth:
    syndrome: int
    msn: int

    def pack(self) -> bytes:
        return _U32.pack(self.syndrome << 24 | self.msn)

    @classmethod
    def unpack(cls, buf: bytes, offset: int = 0) -> Aeth:
        (word,) = _U32.unpack_from(buf, offset)
        return cls(word >> 24, word & PSN_MASK)


@dataclass(frozen=True, slots=True)
class Headers:
    """The BTH and whatever extension headers its opcode carries."""

    bth: Bth
    reth: Reth | None = None
    imm: int | None = None
    aeth: Aeth | None = None

    def pack(self) -> bytes:
        out = self.bth.pack()
        if self.reth is not None:
            out += self.reth.pack()
        if self.imm is not None:
            out += _U32.pack(self.imm)
        if self.aeth is not None:
            out += self.aeth.pack()
        if self.bth.opcode == CNP:
            out += bytes(16)
        return out

    def fields(self) -> dict[str, int | None]:
        """Flat header fields, None where the opcode has none; what captures are compared on."""
        return {
            "opcode": self.bth.opcode,
            "dest_qp": self.bth.dest_qp,
            "psn": self.bth.psn,
            "ack_req": int(self.bth.ack_req),
            "va": self.reth.va if self.reth else None,
            "rkey": self.reth.rkey if self.reth else None,
            "dmalen": self.reth.length if self.reth else None,
            "syndrome": self.aeth.syndrome if self.aeth else None,
            "msn": self.aeth.msn if self.aeth else None,
            "imm": self.imm,
        }

    @classmethod
    def unpack(cls, buf: bytes) -> tuple[Headers, int]:
        """The headers and their length. Raises WireError on short or unknown packets."""
        if len(buf) < _BTH.size:
            raise WireError(f"{len(buf)} bytes is too short for a BTH")
        bth = Bth.unpack(buf)
        end = _BTH.size + ext_len(bth.opcode)
        if len(buf) < end:
            raise WireError(f"opcode 0x{bth.opcode:02x} needs {end} bytes, got {len(buf)}")
        reth = Reth.unpack(buf, 12) if bth.opcode in _HAS_RETH else None
        imm = _U32.unpack_from(buf, end - 4)[0] if bth.opcode in _HAS_IMM else None
        aeth = Aeth.unpack(buf, 12) if bth.opcode == ACKNOWLEDGE else None
        return cls(bth, reth, imm, aeth), end

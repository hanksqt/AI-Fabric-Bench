"""The RoCEv2 invariant CRC: a CRC32 over the packet with every field a router may change masked."""

from __future__ import annotations

import struct
from functools import lru_cache
from socket import inet_aton
from zlib import crc32

from afb.wire.bth import ROCE_PORT


@lru_cache(maxsize=4096)
def _outer_crc(src_ip: str, dst_ip: str, sport: int, body_len: int) -> int:
    """CRC state after the masked LRH, IPv4 and UDP headers; the same for a whole flow."""
    udp_len = 8 + body_len + 4
    # IP ID 0 and DF: what Linux sends on an unconnected socket with IP_PMTUDISC_DO.
    ip = struct.pack(">BBHHHBBH", 0x45, 0xFF, 20 + udp_len, 0, 0x4000, 0xFF, 17, 0xFFFF)
    udp = struct.pack(">HHHH", sport, ROCE_PORT, udp_len, 0xFFFF)
    return crc32(b"\xff" * 8 + ip + inet_aton(src_ip) + inet_aton(dst_ip) + udp)


def icrc(src_ip: str, dst_ip: str, sport: int, body: bytes) -> bytes:
    """ICRC bytes for a UDP payload that starts at the BTH and has no ICRC yet."""
    crc = _outer_crc(src_ip, dst_ip, sport, len(body))
    crc = crc32(body[:4] + b"\xff" + body[5:12], crc)
    return struct.pack("<I", crc32(memoryview(body)[12:], crc))


def seal(src_ip: str, dst_ip: str, sport: int, body: bytes) -> bytes:
    return body + icrc(src_ip, dst_ip, sport, body)


def verify(src_ip: str, dst_ip: str, sport: int, udp_payload: bytes) -> bool:
    """True if the last 4 bytes are the ICRC of the rest."""
    return len(udp_payload) >= 16 and udp_payload[-4:] == icrc(
        src_ip, dst_ip, sport, udp_payload[:-4]
    )

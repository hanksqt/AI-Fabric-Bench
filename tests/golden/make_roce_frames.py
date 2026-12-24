"""The nine golden RoCEv2 frames of spec Phase 3, and the pcap writer for them.

Run `uv run python tests/golden/make_roce_frames.py` to rewrite roce_frames.pcap.
The ICRC column is the spec's table, never computed here.
"""

import struct
from pathlib import Path
from socket import inet_aton

from afb.wire.bth import Aeth, Bth, Headers, Reth
from afb.wire.icrc import seal

DATA = ("10.2.0.1", "10.2.1.3", 49152)
REPLY = ("10.2.1.3", "10.2.0.1", 49153)
QP, PEER = 0x000101, 0x000201

# (flow, headers, payload bytes, ICRC as Wireshark shows it, frame length)
FRAMES = [
    (DATA, Headers(Bth(0x06, QP, 0), reth=Reth(0x1000, 0xABCD, 3072)), 1024, 0xCC4F0D48, 1098),
    (DATA, Headers(Bth(0x07, QP, 1)), 1024, 0x46C57724, 1082),
    (DATA, Headers(Bth(0x09, QP, 2, ack_req=True), imm=7), 1024, 0x63A9152C, 1086),
    (REPLY, Headers(Bth(0x11, PEER, 2), aeth=Aeth(0x1F, 1)), 0, 0x5C278D76, 62),
    (REPLY, Headers(Bth(0x11, PEER, 1), aeth=Aeth(0x60, 1)), 0, 0x46ED7102, 62),
    (REPLY, Headers(Bth(0x81, PEER, 0, becn=True)), 0, 0x1447DE6F, 74),
    (DATA, Headers(Bth(0x08, QP, 5)), 1024, 0xA44D421E, 1082),
    (DATA, Headers(Bth(0x0A, QP, 6, True), reth=Reth(0x2000, 0xABCD, 100)), 100, 0x48E2AF2E, 174),
    (DATA, Headers(Bth(0x0B, QP, 7), reth=Reth(0, 0, 0), imm=64), 0, 0xAA7E52D3, 78),
]


def ethernet_frame(flow, headers, payload_len):
    """The frame as the last leaf forwards it: TTL 61, DF, IP ID 0, UDP checksum 0."""
    src, dst, sport = flow
    udp_payload = seal(src, dst, sport, headers.pack() + bytes(payload_len))
    tos = 0xC0 if headers.bth.opcode in (0x11, 0x81) else 0x6A
    total = 28 + len(udp_payload)
    ip = struct.pack(">BBHHHBBH", 0x45, tos, total, 0, 0x4000, 61, 17, 0)
    ip += inet_aton(src) + inet_aton(dst)
    words = sum(struct.unpack(">10H", ip))
    while words >> 16:
        words = (words & 0xFFFF) + (words >> 16)
    ip = ip[:10] + struct.pack(">H", ~words & 0xFFFF) + ip[12:]
    udp = struct.pack(">HHHH", sport, 4791, 8 + len(udp_payload), 0)
    macs = bytes.fromhex("020000000002020000000001")
    return macs + b"\x08\x00" + ip + udp + udp_payload


def pcap(frames):
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for i, frame in enumerate(frames):
        out += struct.pack("<IIII", 0, i, len(frame), len(frame)) + frame
    return out


def golden_pcap():
    return pcap([ethernet_frame(flow, headers, n) for flow, headers, n, _, _ in FRAMES])


if __name__ == "__main__":
    Path(__file__).with_name("roce_frames.pcap").write_bytes(golden_pcap())

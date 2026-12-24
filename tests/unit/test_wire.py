"""RoCEv2 headers and ICRC against the golden values in spec Phase 3."""

import random

import pytest
from make_roce_frames import FRAMES, ethernet_frame

from afb.wire.bth import Aeth, Bth, Headers, Reth, WireError, ext_len
from afb.wire.icrc import seal, verify

OPCODES = [0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x11, 0x81]


@pytest.mark.parametrize(("flow", "headers", "payload", "icrc", "length"), FRAMES)
def test_golden_frame_has_the_spec_icrc_and_length(flow, headers, payload, icrc, length):
    packet = seal(*flow, headers.pack() + bytes(payload))
    assert packet[-4:].hex() == f"{icrc:08x}"
    assert len(ethernet_frame(flow, headers, payload)) == length


def test_bth_bytes_are_laid_out_as_the_spec_table_says():
    raw = Bth(0x09, 0x123456, 0xABCDEF, ack_req=True, becn=True).pack()
    assert raw.hex() == "0900ffff" + "40123456" + "80abcdef"


def random_headers(rng):
    opcode = rng.choice(OPCODES)
    bth = Bth(
        opcode,
        rng.randrange(1 << 24),
        rng.randrange(1 << 24),
        ack_req=rng.random() < 0.5,
        fecn=rng.random() < 0.5,
        becn=rng.random() < 0.5,
    )
    reth = Reth(rng.randrange(1 << 64), rng.randrange(1 << 32), rng.randrange(1 << 32))
    return Headers(
        bth,
        reth=reth if opcode in (0x06, 0x0A, 0x0B) else None,
        imm=rng.randrange(1 << 32) if opcode in (0x09, 0x0B) else None,
        aeth=Aeth(rng.randrange(256), rng.randrange(1 << 24)) if opcode == 0x11 else None,
    )


def test_10000_random_headers_survive_encode_and_decode():
    rng = random.Random(20261224)
    for _ in range(10_000):
        headers = random_headers(rng)
        packed = headers.pack()
        assert Headers.unpack(packed + b"payload") == (headers, len(packed))
        assert len(packed) == 12 + ext_len(headers.bth.opcode)


@pytest.mark.parametrize(
    ("opcode", "length"),
    [(0x06, 16), (0x07, 0), (0x08, 0), (0x09, 4), (0x0A, 16), (0x0B, 20), (0x11, 4), (0x81, 16)],
)
def test_extension_header_length_per_opcode(opcode, length):
    assert ext_len(opcode) == length


def test_every_bit_is_protected_except_fecn_becn_and_reserved():
    flow, headers, _, _, _ = FRAMES[2]
    packet = seal(*flow, headers.pack() + bytes(8))
    assert verify(*flow, packet)
    for bit in range(len(packet) * 8):
        flipped = bytearray(packet)
        flipped[bit // 8] ^= 0x80 >> bit % 8
        assert verify(*flow, bytes(flipped)) is (bit // 8 == 4), f"bit {bit}"


def test_addresses_and_source_port_are_protected():
    (src, dst, sport), headers, _, _, _ = FRAMES[1]
    packet = seal(src, dst, sport, headers.pack() + bytes(8))
    assert not verify("10.2.0.3", dst, sport, packet)
    assert not verify(src, "10.2.1.5", sport, packet)
    assert not verify(src, dst, sport + 1, packet)


@pytest.mark.parametrize("raw", [b"", b"\x07" * 11, Bth(0x06, 1, 1).pack() + bytes(15)])
def test_a_truncated_packet_is_an_error_not_a_crash(raw):
    with pytest.raises(WireError):
        Headers.unpack(raw)
    assert not verify("10.2.0.1", "10.2.1.3", 49152, raw)


def test_an_opcode_this_project_does_not_use_is_an_error():
    with pytest.raises(WireError, match="0x04"):
        Headers.unpack(Bth(0x04, 1, 1).pack())

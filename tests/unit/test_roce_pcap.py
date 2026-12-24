"""Captures decoded by our reader (on top of netsniff) and by tshark."""

import shutil
from pathlib import Path

import pytest
from make_roce_frames import FRAMES, ethernet_frame, golden_pcap, pcap

from afb.pcap.roce import normalize_tsv, read_roce, tshark_tsv

GOLDEN = Path(__file__).parents[1] / "golden"


def test_golden_capture_is_what_the_script_writes():
    assert (GOLDEN / "roce_frames.pcap").read_bytes() == golden_pcap()


def test_reader_returns_every_field_of_the_golden_frames():
    packets = list(read_roce(GOLDEN / "roce_frames.pcap"))
    assert len(packets) == 9
    for p, (flow, headers, payload, icrc, length) in zip(packets, FRAMES, strict=True):
        assert (p.src, p.dst, p.sport, p.headers) == (*flow, headers)
        assert (p.payload_len, p.icrc, p.icrc_ok, p.frame_len) == (payload, icrc, True, length)
        assert (p.ttl, p.ip_id, p.df, p.udp_checksum) == (61, 0, True, 0)
    assert [(p.dscp, p.ecn) for p in packets[1:4]] == [(26, 2), (26, 2), (48, 0)]


def test_our_reader_and_the_committed_tshark_table_agree():
    ours = [p.fields() for p in read_roce(GOLDEN / "roce_frames.pcap")]
    theirs = normalize_tsv((GOLDEN / "roce_frames.tshark.tsv").read_text())
    for mine, wireshark in zip(ours, theirs, strict=True):
        assert wireshark.pop("protocol") == "RRoCE"
        if mine["opcode"] == 0x81:
            assert wireshark["icrc"] is None  # tshark stops dissecting a CNP after the BTH
            mine["icrc"] = None
        assert mine == wireshark


@pytest.mark.skipif(not shutil.which("tshark"), reason="tshark not installed")
def test_tshark_decodes_the_golden_capture_as_committed():
    live = normalize_tsv(tshark_tsv(GOLDEN / "roce_frames.pcap"))
    assert live == normalize_tsv((GOLDEN / "roce_frames.tshark.tsv").read_text())


def mutated(tmp_path, offset, value):
    frame = bytearray(ethernet_frame(*FRAMES[1][:3]))
    frame[offset] = value
    path = tmp_path / "x.pcap"
    path.write_bytes(pcap([bytes(frame)]))
    return next(read_roce(path))


@pytest.mark.parametrize(
    ("what", "offset", "still_valid"),
    [
        ("TOS", 15, True),
        ("TTL", 22, True),
        ("IP checksum", 24, True),
        ("UDP checksum", 40, True),
        ("source address", 29, False),
        ("source port", 35, False),
        ("payload", 100, False),
    ],
)
def test_only_fields_a_router_may_change_are_outside_the_icrc(tmp_path, what, offset, still_valid):
    assert mutated(tmp_path, offset, 0x5A).icrc_ok is still_valid


def test_other_traffic_and_broken_roce_packets_are_skipped(tmp_path):
    good = ethernet_frame(*FRAMES[0][:3])
    other_port = bytearray(good)
    other_port[36:38] = b"\x00\x35"
    path = tmp_path / "x.pcap"
    path.write_bytes(pcap([bytes(other_port), good]))
    assert [p.headers.bth.opcode for p in read_roce(path)] == [0x06]


@pytest.mark.skipif(not shutil.which("tshark"), reason="tshark not installed")
def test_a_tshark_failure_says_why(tmp_path):
    broken = tmp_path / "broken.pcap"
    broken.write_bytes(b"this is not a capture file")
    with pytest.raises(RuntimeError, match=r"tshark exited \d+ on .*broken.pcap: \S+"):
        tshark_tsv(broken)

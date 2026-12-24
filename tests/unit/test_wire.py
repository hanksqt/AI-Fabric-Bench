"""RoCEv2 headers and ICRC against the golden values in spec Phase 3."""

from afb.wire.bth import WRITE_MIDDLE, Bth
from afb.wire.icrc import seal


def test_write_middle_frame_has_the_golden_icrc():
    body = Bth(WRITE_MIDDLE, 0x000101, 1).pack() + bytes(1024)
    packet = seal("10.2.0.1", "10.2.1.3", 49152, body)
    assert packet[-4:].hex() == "46c57724"
    assert 42 + len(packet) == 1082

"""An independent implementation computes the same ICRC for every golden frame."""

import pytest
from make_roce_frames import FRAMES, ethernet_frame
from scapy.contrib.roce import BTH
from scapy.layers.l2 import Ether


@pytest.mark.parametrize(("flow", "headers", "payload", "icrc", "length"), FRAMES)
def test_scapy_recomputes_the_same_icrc(flow, headers, payload, icrc, length):
    frame = ethernet_frame(flow, headers, payload)
    dissected = Ether(frame)
    assert dissected[BTH].opcode == headers.bth.opcode
    dissected[BTH].icrc = None
    assert bytes(dissected) == frame

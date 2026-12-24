"""One NIC port shared by several queue pairs."""

from collections import Counter

import pytest

from afb.agent.loop import LineRate, Port
from afb.transport.requester import Requester

LINE = 100_000_000
FRAME_NS = 1082 * 8 * 10  # one full frame at 100 Mbit/s


class Qp:
    def __init__(self, name, rate_bps=LINE, nbytes=4 << 20):
        self.name, self.blocked = name, None
        self.req = Requester(1, 2, LINE, LineRate(rate_bps), 10**12)
        self.req.post(0, nbytes, 0)


def send_for(port, seconds, step_ns=200_000):
    """What leaves the port when the loop wakes every 200 us."""
    order, sent = [], 0
    for now in range(0, int(seconds * 1e9), step_ns):
        while (turn := port.next(now)) is not None:
            qp, packet = turn
            order.append(qp.name)
            sent += packet.frame_bytes
    return order, sent


@pytest.mark.parametrize("n", [1, 2, 6, 16])
def test_together_they_never_exceed_the_line_rate_and_use_all_of_it(n):
    port = Port(LINE)
    port.turns.extend(Qp(i) for i in range(n))
    order, sent = send_for(port, 0.2)
    assert sent * 8 / 0.2 == pytest.approx(LINE, rel=0.005)
    share = Counter(order)
    assert max(share.values()) - min(share.values()) <= 1


def test_they_take_turns_packet_by_packet():
    port = Port(LINE)
    port.turns.extend(Qp(name) for name in "abc")
    assert "".join(send_for(port, 0.002)[0][:9]) == "abcabcabc"


def test_what_a_slowed_qp_leaves_goes_to_the_others():
    port = Port(LINE)
    port.turns.extend([Qp("slow", LINE // 10), Qp("fast")])
    share = Counter(send_for(port, 0.2)[0])
    assert share["slow"] / share.total() == pytest.approx(0.1, abs=0.01)
    assert share.total() * FRAME_NS == pytest.approx(0.2e9, rel=0.005)


def test_a_qp_with_a_full_socket_is_passed_over():
    port = Port(LINE)
    stuck = Qp("stuck")
    stuck.blocked = b"packet"
    port.turns.extend([stuck, Qp("free")])
    assert set(send_for(port, 0.01)[0]) == {"free"}


def test_control_packets_use_the_same_wire():
    port = Port(LINE)
    port.turns.append(Qp("a"))
    port.next(0)
    before = port.next_tx_ns
    port.charge(62, 0)
    assert port.next_tx_ns - before == 62 * 8 * 10


def test_a_stall_is_caught_up_by_eight_frames_at_most():
    port = Port(LINE)
    port.turns.append(Qp("a"))
    port.next(0)
    late = 50_000_000
    burst = 0
    while port.next(late) is not None:
        burst += 1
    assert 8 <= burst <= 9


def test_a_late_loop_catches_up_by_8_frames_and_not_by_all_it_missed():
    port = Port(LINE)
    port.turns.extend(Qp(name) for name in "ab")
    assert port.next(0) is not None
    after_a_stall = 1_000_000_000
    burst = 0
    while port.next(after_a_stall) is not None:
        burst += 1
    assert 8 <= burst <= 9

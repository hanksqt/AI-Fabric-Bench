"""Go-Back-N rules of spec Section 3.9, with exact counters worked out by hand.

One frame takes 1000 ns (the first, 1098 bytes, takes 1014 ns), one way takes 10,700 ns.
So packet k >= 1 leaves at 1014 + (k - 1) x 1000 ns when nothing goes wrong.
"""

import pytest
from channel import RTO, Channel, FixedRate

from afb.dcqcn.profiles import PROFILES, scaled
from afb.dcqcn.rp import DcqcnRp
from afb.transport.requester import Requester
from afb.transport.responder import Responder
from afb.wire.bth import Bth, Headers

KIB = 1024


def lose(*nth):
    return lambda n, psn: [] if n in nth else [0]


def test_1000_packets_without_loss():
    ch = Channel()
    ch.send_message(1000 * KIB)
    ch.run()
    assert [(c.msg_id, c.error) for c in ch.done] == [(1, None)]
    assert ch.acked == [1]
    assert len(ch.acks()) == 33  # PSN 0, 32 .. 992 and the last packet 999
    assert ch.naks() == []
    counters = ch.req.counters()
    assert (counters["tx_packets"], counters["retx_packets"], counters["rto_events"]) == (
        1000,
        0,
        0,
    )
    assert counters["tx_bytes"] == 1000 * 1082 + 16 + 4
    assert ch.resp.counters()["rx_packets"] == 1000


def test_one_lost_packet_costs_one_nak_and_everything_after_it():
    ch = Channel(fate=lose(100))
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.naks() == [100]
    # 101 leaves at 101,014 and its NAK is back at 122,414; by then 0 to 122 have been sent.
    assert ch.req.counters()["retx_packets"] == 123 - 100
    assert ch.req.counters()["tx_packets"] == 1000 + 23
    assert ch.resp.counters()["ooo_drops"] == 22  # 101 to 122
    assert ch.resp.counters()["dup_drops"] == 0
    assert [c.error for c in ch.done] == [None]
    assert ch.req.counters()["rto_events"] == 0


def test_a_lost_last_packet_needs_exactly_one_timeout():
    ch = Channel(fate=lose(999))
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.naks() == []
    counters = ch.req.counters()
    assert counters["rto_events"] == 1
    assert counters["retx_packets"] == 7  # 993 to 999: the last ACK was for PSN 992
    assert ch.resp.counters()["dup_drops"] == 6
    assert len(ch.done) == 1


def test_one_duplicate_is_dropped_and_acknowledged_without_a_nak():
    ch = Channel(fate=lambda n, psn: [0, 0] if n == 50 else [0])
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.resp.counters()["dup_drops"] == 1
    assert ch.naks() == []
    assert ch.acks().count(50) == 1
    assert len(ch.acks()) == 34
    assert len(ch.done) == 1


def test_the_last_two_packets_swapped_cost_one_nak_and_a_resend():
    ch = Channel(fate=lambda n, psn: [1500] if n == 998 else [0])
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.naks() == [998]
    assert ch.req.counters()["retx_packets"] == 2
    assert ch.resp.counters()["ooo_drops"] == 1
    assert ch.resp.counters()["dup_drops"] == 1
    assert len(ch.done) == 1


def test_a_swap_in_the_middle_costs_a_nak_per_gap():
    # 101 before 100: NAK 100. Then 100 arrives, 101 is still missing, so 102 brings NAK 101.
    ch = Channel(fate=lambda n, psn: [1500] if n == 100 else [0])
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.naks() == [100, 101]
    assert len(ch.done) == 1


def test_wrong_immediate_data_is_reported():
    ch = Channel()
    ch.send_message(4 * KIB, imm=0x1230, expected_imm=0x1240)
    ch.run()
    assert ch.done[0].error == "ImmDt 0x1230, expected 0x1240"


def test_a_message_nobody_expects_is_reported():
    ch = Channel()
    ch.req.post(1, 4 * KIB, 0x10)
    ch.run()
    assert ch.done[0].error == "unexpected message, ImmDt 0x10"


def test_never_more_than_4096_packets_in_flight():
    ch = Channel(latency=5_000_000, rto=10**9)  # one round trip is 10,000 frames
    ch.send_message(10_000 * KIB)
    ch.run(until=9_000_000)
    assert ch.max_unacked == 4096
    ch.run()
    assert len(ch.done) == 1


def test_a_lost_retransmission_falls_back_to_the_timeout():
    # Transmission 100 is PSN 100; after the NAK, transmission 123 is PSN 100 again.
    ch = Channel(fate=lose(100, 123))
    ch.send_message(1000 * KIB)
    ch.run()
    assert ch.naks() == [100]
    assert ch.req.counters()["rto_events"] == 1
    assert [c.error for c in ch.done] == [None]


def test_messages_on_one_qp_complete_in_order():
    ch = Channel(fate=lambda n, psn: [] if n % 97 == 13 else [0])
    for i in range(8):
        ch.send_message(100 * KIB, imm=i << 4, msg_id=i)
    ch.run()
    assert [(c.msg_id, c.error) for c in ch.done] == [(i, None) for i in range(8)]
    assert ch.acked == list(range(8))
    assert ch.resp.counters()["msn"] == 8


def test_packets_of_a_message_carry_the_right_headers():
    ch = Channel()
    imm = (3 << 12) | (5 << 4) | 2  # iteration 3, step 5, QP index 2
    ch.send_message(70 * KIB, imm=imm)
    ch.run()
    headers = [p.headers for _, p in ch.sent]
    assert [h.bth.opcode for h in headers] == [0x06] + [0x07] * 68 + [0x09]
    assert [h.bth.psn for h in headers if h.bth.ack_req] == [0, 32, 64, 69]
    assert {h.bth.dest_qp for h in headers} == {0x102100}
    reth = headers[0].reth
    assert (reth.va, reth.rkey, reth.length) == ((5 << 32) + (2 << 24), 0xAFB00001, 70 * KIB)
    assert headers[-1].imm == imm


def test_a_one_packet_message_is_a_write_only():
    ch = Channel()
    ch.send_message(100)
    ch.run()
    assert [p.headers.bth.opcode for _, p in ch.sent] == [0x0A]
    assert len(ch.done) == 1


def requester():
    return Requester(0x101200, 0x102100, 8_656_000_000, FixedRate(), RTO)


def drain(req, now):
    packets = []
    while (p := req.next_packet(now)) is not None:
        packets.append(p.headers.bth.psn)
    return packets


def test_a_late_loop_catches_up_by_at_most_8_frames():
    req = requester()
    req.post(1, 1000 * KIB, 0)
    assert drain(req, 0) == [0]
    assert drain(req, 2_013) == [1]
    # 1 ms later about 1000 frames are missing; only 8 may go out back to back, plus the one due.
    assert len(drain(req, 1_000_000)) == 9
    assert req.next_tx_due_ns() == 1_001_000


def test_an_ack_beyond_the_rewind_point_skips_ahead():
    req = requester()
    req.post(1, 1000 * KIB, 0)
    for t in range(0, 40_000, 1000):
        drain(req, t + 14)
    sent = req.next_psn
    req.poll_timers(RTO + 100_000)
    assert req.next_psn == 0
    req.on_ack(32, 0, RTO + 100_001)
    assert (req.next_psn, req.acked_psn) == (33, 33)
    assert sent > 33


def test_only_packets_that_really_left_twice_count_as_resent():
    req = requester()
    req.post(1, 1000 * KIB, 0)
    for t in range(0, 40_000, 1000):
        drain(req, t + 14)
    req.poll_timers(RTO + 100_000)
    assert req.counters()["retx_packets"] == 0  # rewound to packet 0, nothing sent yet
    req.on_ack(32, 0, RTO + 100_001)  # 0 to 32 had arrived after all
    before = req.counters()["tx_packets"]
    late = [psn for t in range(0, 30_000, 1000) for psn in drain(req, RTO + 200_000 + t)]
    again = sum(psn < before for psn in late)
    assert late[0] == 33 and again == before - 33
    assert req.counters()["retx_packets"] == again


def test_stale_and_impossible_replies_change_nothing():
    req = requester()
    req.post(1, 100 * KIB, 0)
    for t in range(0, 40_000, 1000):
        drain(req, t + 14)
    req.on_ack(32, 0, 40_000)
    before = (req.next_psn, req.acked_psn, req.counters())
    req.on_ack(0, 0, 41_000)  # old
    req.on_ack(90, 1, 41_000)  # never sent
    req.on_nak(90, 41_000)  # at or above next_psn
    req.on_nak(5, 41_000)  # already acknowledged
    assert (req.next_psn, req.acked_psn, req.counters()) == before


def test_a_repeated_nak_for_the_same_packet_is_ignored():
    req = requester()
    req.post(1, 100 * KIB, 0)
    for t in range(0, 40_000, 1000):
        drain(req, t + 14)
    req.on_nak(10, 40_000)
    drain(req, 41_100)
    after = req.next_psn
    req.on_nak(10, 41_200)
    assert req.next_psn == after
    assert req.counters()["naks_rx"] == 1


def test_the_timeout_starts_with_the_first_packet_in_flight_not_with_the_last_ack():
    req = requester()
    req.post(1, 1 * KIB, 0)
    drain(req, 0)
    req.on_ack(0, 1, 100)
    req.post(2, 1 * KIB, 0)
    drain(req, 5 * RTO)
    req.poll_timers(5 * RTO + 10)
    assert req.counters()["rto_events"] == 0
    assert req.next_wakeup_ns() == 6 * RTO


@pytest.mark.parametrize("nbytes", [0, -4, 1023])
def test_message_sizes_are_whole_words(nbytes):
    with pytest.raises(ValueError, match="multiple of 4"):
        requester().post(1, nbytes, 0)


def test_running_out_of_packet_numbers_is_an_error():
    req = requester()
    with pytest.raises(OverflowError, match="PSN"):
        req.post(1, (1 << 24) * KIB + 4, 0)


def test_one_way_delay_goes_into_10_microsecond_bins():
    resp = Responder(0x102100, 0x101200, None)
    middle = Headers(Bth(0x07, 0x102100, 0))
    resp.on_data(middle, 1024, False, 1_000_000, 1_000_000 + 9_999)
    resp.on_data(middle, 1024, False, 1_000_000, 1_000_000 + 25_000)
    resp.on_data(middle, 1024, False, 0, 5_000_000_000)
    assert resp.delay_bins == {0: 1, 2: 1, 199_999: 1}  # the last bin holds everything above 2 s


def test_the_requester_logs_the_rate_before_and_after_every_cnp():
    line = 100_000_000
    req = Requester(1, 2, line, DcqcnRp(scaled(PROFILES["paper"], line), line), RTO)
    req.on_cnp(1_000_000)
    req.on_cnp(50_000_000)
    assert req.cnp_log == [
        (1_000_000, 100_000_000.0, 50_000_000.0),
        (50_000_000, 87_500_000.0, 44_091_129.302978516),
    ]


def test_pacing_follows_the_reduced_rate():
    line = 100_000_000
    req = Requester(1, 2, line, DcqcnRp(scaled(PROFILES["paper"], line), line), RTO)
    req.post(1, 100 * KIB, 0)
    drain(req, 0)
    assert req.next_tx_due_ns() == 87_840  # 1098 bytes at 100 Mbit/s
    req.on_cnp(80_000)
    drain(req, 87_840)
    assert req.next_tx_due_ns() == 87_840 + 173_120  # 1082 bytes at 50 Mbit/s


class EveryCe:
    def on_ce(self, now_ns):
        return True


def test_a_marked_packet_brings_a_cnp_even_when_it_is_out_of_order():
    resp = Responder(0x102100, 0x101200, EveryCe())
    out = resp.on_data(Headers(Bth(0x07, 0x102100, 5)), 1024, True, 0, 100)
    cnps = [p for p in out if p.headers.bth.opcode == 0x81]
    assert [(p.headers.bth.dest_qp, p.headers.bth.becn, p.control) for p in cnps] == [
        (0x101200, True, True)
    ]
    counters = resp.counters()
    assert (counters["ce_seen"], counters["cnps_sent"], counters["ooo_drops"]) == (1, 1, 1)
    assert resp.cnp_times == [100]

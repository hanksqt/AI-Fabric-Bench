"""Unordered delivery (Phase 11): only what is missing is sent again, and nothing is thrown away.

Same link as in test_transport: a frame takes 1000 ns, one way takes 10,700 ns.
"""

import random

from channel import Channel

from afb.transport.requester import Requester
from afb.transport.responder import Responder
from afb.transport.rud import HOLE_NS, RudRequester, RudResponder
from afb.wire import bth

KIB = 1024
RTO = 100_000_000


def rud(fate=lambda n, psn: [0], **kw):
    return Channel(fate=fate, rto=RTO, pair=(RudRequester, RudResponder), **kw)


def lose(*nth):
    return lambda n, psn: [] if n in nth else [0]


def asked(ch):
    return [r.headers.imm for r in ch.replies if r.headers.bth.opcode == bth.WRITE_ONLY_IMM]


def test_in_order_traffic_looks_like_go_back_n():
    ch = rud()
    ch.send_message(1000 * KIB)
    ch.run()
    assert [c.error for c in ch.done] == [None]
    assert ch.acked == [1]
    assert len(ch.acks()) == 33
    assert asked(ch) == []
    assert ch.req.counters()["tx_packets"] == 1000
    assert ch.resp.counters()["ooo_packets"] == 0


def test_reordering_costs_nothing():
    # Every fourth packet takes 40 frames longer, as on a spine with a longer queue.
    late = {"fate": lambda n, psn: [40_000 if n % 4 == 0 else 0]}
    ch = rud(**late)
    ch.send_message(1000 * KIB)
    ch.run()
    assert [c.error for c in ch.done] == [None]
    counters = ch.req.counters()
    assert (counters["tx_packets"], counters["retx_packets"], counters["rto_events"]) == (
        1000,
        0,
        0,
    )
    assert asked(ch) == []
    assert ch.resp.counters()["ooo_packets"] > 700
    # The same reordering makes Go-Back-N send most of the message again.
    old = Channel(rto=RTO, pair=(Requester, Responder), **late)
    old.send_message(1000 * KIB)
    old.run()
    assert old.req.counters()["retx_packets"] > 1000


def test_a_lost_packet_is_asked_for_after_5_ms_and_sent_once_more():
    ch = rud(fate=lose(100))
    ch.send_message(8000 * KIB)
    ch.run()
    assert asked(ch) == [100]
    assert ch.req.counters()["retx_packets"] == 1
    assert ch.req.counters()["tx_packets"] == 8001
    assert ch.req.counters()["rto_events"] == 0
    assert [c.error for c in ch.done] == [None]
    # 101 leaves at 101,014 ns and shows the hole 10,700 ns later. The request takes one way back.
    again = next(at for at, p in ch.sent[101:] if p.headers.bth.psn == 100)
    assert 0 <= again - (101_014 + 10_700 + 5_000_000 + 10_700) <= 2_000
    request = next(r.headers for r in ch.replies if r.headers.bth.opcode == bth.WRITE_ONLY_IMM)
    assert request.bth.dest_qp == 0x1012FE  # the sender's side of this QP, index 254


def test_a_hole_that_closes_by_itself_within_5_ms_is_not_asked_for():
    ch = rud(fate=lambda n, psn: [HOLE_NS - 10_000 if psn == 100 else 0])
    ch.send_message(8000 * KIB)
    ch.run()
    assert asked(ch) == []
    assert ch.req.counters()["retx_packets"] == 0


def test_the_sender_stops_1024_packets_past_a_hole():
    ch = rud(fate=lose(0))
    ch.send_message(4000 * KIB)
    ch.run(until=HOLE_NS)
    assert ch.req.next_psn == 1024
    ch.run()
    assert ch.max_unacked == 1024
    assert ch.resp.counters()["ooo_drops"] == 0
    assert [c.error for c in ch.done] == [None]


def test_a_lost_last_packet_needs_one_timeout():
    ch = rud(fate=lose(999))
    ch.send_message(1000 * KIB)
    ch.run()
    counters = ch.req.counters()
    # The timeout resends 993, the first packet without an ACK. The answer says 999 is missing.
    assert (counters["rto_events"], counters["retx_packets"]) == (1, 2)
    assert ch.acked == [1]


def test_a_lost_tail_costs_one_timeout_however_long_it_is():
    ch = rud(fate=lose(*range(990, 1000)))
    ch.send_message(1000 * KIB)
    ch.run()
    counters = ch.req.counters()
    assert (counters["rto_events"], counters["retx_packets"]) == (1, 10 + 1)
    assert ch.acked == [1]


def test_a_lost_resend_falls_back_to_the_timeout():
    ch = rud(fate=lambda n, psn: [] if psn == 100 and not ch.req.counters()["rto_events"] else [0])
    ch.send_message(1000 * KIB)
    ch.run()
    assert asked(ch) == [100]
    assert ch.req.counters()["rto_events"] == 1
    assert ch.acked == [1]


def test_a_duplicate_is_dropped_and_acknowledged():
    ch = rud(fate=lambda n, psn: [0, 0] if psn == 5 else [0])
    ch.send_message(100 * KIB)
    ch.run()
    assert ch.resp.counters()["dup_drops"] == 1
    assert [c.error for c in ch.done] == [None]


def test_a_duplicate_behind_a_hole_is_dropped_too():
    ch = rud(fate=lambda n, psn: [] if n == 50 else [0, 0] if psn == 60 else [0])
    ch.send_message(100 * KIB)
    ch.run()
    assert ch.resp.counters()["dup_drops"] == 1
    assert ch.resp.counters()["ooo_packets"] == 99 - 50
    assert [c.error for c in ch.done] == [None]


def test_asking_twice_before_the_resend_leaves_sends_it_once():
    ch = rud()
    ch.send_message(10 * KIB)
    for now in range(0, 5_000, 1_000):
        ch.req.next_packet(now)
    ch.req.on_resend(2)
    ch.req.on_resend(2)
    ch.req.on_resend(7)  # not sent yet, so it cannot be missing
    psns = [ch.req.next_packet(now).headers.bth.psn for now in range(6_000, 9_000, 1_000)]
    assert psns == [2, *range(psns[1], psns[1] + 2)] and psns[1] > 2
    assert ch.req.counters()["retx_packets"] == 1


def test_messages_complete_in_order_with_their_own_immediates():
    ch = rud(fate=lambda n, psn: [30_000 if n % 3 == 0 else 0])
    for i in range(20):
        ch.send_message(3 * KIB, imm=0x1000 + i, msg_id=i)
    ch.run()
    assert [(c.msg_id, c.error) for c in ch.done] == [(i, None) for i in range(20)]
    assert ch.acked == list(range(20))


def test_everything_arrives_exactly_once_through_loss_and_reordering():
    for seed in range(20):
        rng = random.Random(seed)
        ch = rud(
            fate=lambda n, psn, rng=rng: [] if rng.random() < 0.02 else [rng.randrange(60_000)]
        )
        for i in range(10):
            ch.send_message(300 * KIB + 4 * i, imm=i, msg_id=i)
        ch.run()
        assert [(c.msg_id, c.error) for c in ch.done] == [(i, None) for i in range(10)], seed
        assert ch.req.idle()
        assert ch.resp.counters()["ooo_drops"] == 0

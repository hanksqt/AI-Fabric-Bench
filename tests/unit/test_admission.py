"""Seven senders into one GPU, with the real requester and responder on both ends."""

import heapq
import random

import pytest

from afb.dcqcn.admission import Admission
from afb.transport.requester import Requester
from afb.transport.responder import Responder
from afb.wire.bth import SYNDROME_NAK

FRAME_NS = 1000
RATE = 1082 * 8 * 10**9 // FRAME_NS


class FixedRate:
    def rate_bps(self, now_ns):
        return RATE

    def on_sent(self, nbytes, now_ns):
        pass

    def on_cnp(self, now_ns):
        pass


class Incast:
    """n senders, one link of the same rate into the target, 5 us one way, optional loss."""

    LATENCY = 5_000

    def __init__(self, n, nbytes, loss=0.0):
        self.rng, self.loss = random.Random(3), loss
        self.adm = Admission(range(n))
        self.req = [Requester(i, i, RATE, FixedRate(), 2_000_000) for i in range(n)]
        self.resp = [Responder(i, i, None) for i in range(n)]
        self.now, self._n, self._events = 0, 0, []
        self.link_free = 0
        self.grants, self.max_outstanding, self.max_queued, self.done = [], 0, 0, []
        self.sent_above_limit = 0
        self.limit = [0] * n
        for i, (req, resp) in enumerate(zip(self.req, self.resp, strict=True)):
            req.psn_limit = 0
            resp.expect(i, nbytes, 0)
            req.post(i, nbytes, 0)
            self._at(self.LATENCY, lambda i=i: self._grant(self.adm.on_rts(i, nbytes // 1024)))

    def _at(self, delay, action):
        self._n += 1
        heapq.heappush(self._events, (self.now + delay, self._n, action))

    def _grant(self, grants):
        self.max_outstanding = max(self.max_outstanding, self.adm.outstanding)
        for i, limit in grants:
            self.grants.append(i)
            self._at(self.LATENCY, lambda i=i, limit=limit: self._granted(i, limit))

    def _granted(self, i, limit):
        self.limit[i] = limit
        self.req[i].on_grant(limit)

    def _arrive(self, i, packet):
        resp = self.resp[i]
        before = resp.expected_psn
        for reply in resp.on_data(packet.headers, packet.payload_len, False, None, self.now):
            self._at(self.LATENCY, lambda reply=reply: self._reply(i, reply))
        self.done += [c.msg_id for c in resp.completions() if c.error is None]
        self._grant(self.adm.on_received(resp.expected_psn - before))

    def _reply(self, i, reply):
        psn = reply.headers.bth.psn
        if reply.headers.aeth.syndrome == SYNDROME_NAK:
            self.req[i].on_nak(psn, self.now)
        else:
            self.req[i].on_ack(psn, 0, self.now)

    def run(self):
        while True:
            wakes = [w for r in self.req if (w := r.next_wakeup_ns()) is not None]
            times = wakes + [e[0] for e in self._events[:1]]
            if not times:
                return self
            self.now = max(self.now, min(times))
            while self._events and self._events[0][0] <= self.now:
                heapq.heappop(self._events)[2]()
            for i, req in enumerate(self.req):
                req.poll_timers(self.now)
                while (packet := req.next_packet(self.now)) is not None:
                    self.sent_above_limit += packet.headers.bth.psn >= self.limit[i]
                    self.link_free = max(self.link_free, self.now) + FRAME_NS
                    self.max_queued = max(self.max_queued, (self.link_free - self.now) // FRAME_NS)
                    if self.rng.random() >= self.loss:
                        wait = self.link_free - self.now + self.LATENCY
                        self._at(wait, lambda i=i, packet=packet: self._arrive(i, packet))


def test_seven_senders_never_have_more_than_the_window_on_the_way():
    net = Incast(7, 512 * 1024).run()
    assert net.max_outstanding == 64
    assert net.max_queued <= 64
    assert net.sent_above_limit == 0
    assert sorted(net.done) == list(range(7))
    assert net.adm.outstanding == 0


def test_the_link_stays_busy_all_the_same():
    net = Incast(7, 512 * 1024).run()
    # 7 x 512 frames, plus one round trip for RTS and grant and a little at the end
    assert 7 * 512 * FRAME_NS <= net.link_free <= 7 * 512 * FRAME_NS + 20_000


def test_grants_go_round_robin_in_rounds_of_16():
    net = Incast(7, 512 * 1024).run()
    # Sender 0 asks first and fills the empty window with 4 of its 32 rounds. Then all take
    # turns 28 times, sender 0 is done, and the others share its turns for their last 4 rounds.
    everyone, others = [1, 2, 3, 4, 5, 6, 0], [1, 2, 3, 4, 5, 6]
    assert net.grants == [0] * 4 + everyone * 28 + others * 4


@pytest.mark.parametrize("loss", [0.001, 0.02])
def test_lost_packets_do_not_leak_window(loss):
    net = Incast(7, 512 * 1024, loss).run()
    assert sorted(net.done) == list(range(7))
    assert net.adm.outstanding == 0 and net.max_outstanding <= 64
    assert net.sent_above_limit == 0


def test_a_short_message_gets_what_it_asked_for_and_no_more():
    adm = Admission(["a", "b"])
    assert adm.on_rts("a", 5) == [("a", 5)]
    assert adm.on_received(5) == []
    assert adm.on_rts("a", 20) == [("a", 21), ("a", 25)]


def test_a_full_window_waits_and_the_next_in_line_keeps_its_turn():
    adm = Admission(["a", "b"], window=32)
    assert adm.on_rts("a", 100) == [("a", 16), ("a", 32)]
    assert adm.on_rts("b", 100) == []
    assert adm.on_received(15) == []
    assert adm.on_received(1) == [("b", 16)]
    assert adm.on_received(16) == [("a", 48)]


def test_a_round_larger_than_the_window_could_never_be_granted():
    with pytest.raises(ValueError, match="window"):
        Admission(["a"], window=8, round_=16)


def test_a_grant_that_arrives_late_takes_nothing_back():
    sender = Requester(0x100, 0x200, RATE, FixedRate(), 100_000_000)
    sender.psn_limit = 0
    sender.post(0, 64 * 1024, 0)
    assert sender.next_packet(0) is None
    sender.on_grant(32)
    sender.on_grant(16)
    now, sent = 0, 0
    while sender.next_tx_due_ns() is not None:
        now = max(now, sender.next_tx_due_ns())
        sent += sender.next_packet(now) is not None
    assert sent == 32

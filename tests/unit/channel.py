"""A fake link between one requester and one responder: fixed latency, scripted loss."""

import heapq

from afb.transport.requester import Requester
from afb.transport.responder import Responder
from afb.wire.bth import ACKNOWLEDGE, CNP, SYNDROME_NAK

FRAME_NS = 1000  # one 1082 byte frame at the rate below
RATE = 1082 * 8 * 10**9 // FRAME_NS
RTO = 1_000_000


class FixedRate:
    def rate_bps(self, now_ns):
        return RATE

    def on_sent(self, nbytes, now_ns):
        pass

    def on_cnp(self, now_ns):
        pass


class Channel:
    """fate(n, psn) decides about the n-th data packet sent: a list of extra delays in ns.

    [0] delivers it once, [] loses it, [0, 0] delivers it twice, [5000] delays it.
    """

    def __init__(
        self, latency=10_700, fate=lambda n, psn: [0], rate_ctl=None, notifier=None, rto=RTO
    ):
        self.latency = latency
        self.fate = fate
        self.req = Requester(0x101200, 0x102100, RATE, rate_ctl or FixedRate(), rto)
        self.resp = Responder(0x102100, 0x101200, notifier)
        self.sent = []  # (time, OutPacket) of every data packet
        self.replies = []  # every ACK, NAK and CNP
        self.done = []
        self.acked = []
        self.max_unacked = 0
        self.now = 0
        self._events = []
        self._n = 0

    def send_message(self, nbytes, imm=0x1230, expected_imm=None, msg_id=1):
        self.resp.expect(msg_id, nbytes, imm if expected_imm is None else expected_imm)
        self.req.post(msg_id, nbytes, imm)

    def _push(self, at, where, packet):
        self._n += 1
        heapq.heappush(self._events, (at, self._n, where, packet))

    def run(self, until=10**12):
        while self.now < until:
            wake = self.req.next_wakeup_ns()
            times = [
                t for t in (wake, self._events[0][0] if self._events else None) if t is not None
            ]
            if not times:
                break
            self.now = max(self.now, min(times))
            while self._events and self._events[0][0] <= self.now:
                _, _, where, packet = heapq.heappop(self._events)
                self._deliver(where, packet)
            self.req.poll_timers(self.now)
            while (packet := self.req.next_packet(self.now)) is not None:
                self.sent.append((self.now, packet))
                for extra in self.fate(len(self.sent) - 1, packet.headers.bth.psn):
                    self._push(self.now + self.latency + extra, "resp", (packet, self.now))
                self.max_unacked = max(self.max_unacked, self.req.next_psn - self.req.acked_psn)
        return self

    def _deliver(self, where, item):
        if where == "resp":
            packet, sent_at = item
            for reply in self.resp.on_data(
                packet.headers, packet.payload_len, False, sent_at, self.now
            ):
                self.replies.append(reply)
                self._push(self.now + self.latency, "req", reply)
            self.done += self.resp.completions()
            return
        bth, aeth = item.headers.bth, item.headers.aeth
        if bth.opcode == CNP:
            self.req.on_cnp(self.now)
        elif aeth.syndrome == SYNDROME_NAK:
            self.req.on_nak(bth.psn, self.now)
        else:
            self.req.on_ack(bth.psn, aeth.msn, self.now)
        self.acked += self.req.acked_messages()

    def acks(self):
        return self._replies(0x1F)

    def naks(self):
        return self._replies(0x60)

    def _replies(self, syndrome):
        return [
            r.headers.bth.psn
            for r in self.replies
            if r.headers.bth.opcode == ACKNOWLEDGE and r.headers.aeth.syndrome == syndrome
        ]

"""Reliable unordered delivery, inspired by Ultra Ethernet. This is not RoCEv2 and not UET.

The receiver keeps every packet of a 1024 packet window, whatever the order, and asks for a
missing one only when the hole is old enough not to be reordering. RoCEv2 packets carry it.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from afb.collectives.schedule import RESEND_QP
from afb.transport import OutPacket
from afb.transport.requester import ACK_EVERY, RateControl, Requester
from afb.transport.responder import Notifier, Responder
from afb.wire import bth
from afb.wire.bth import Bth, Headers, Reth

WINDOW = 1024
HOLE_NS = 5_000_000


class RudRequester(Requester):
    window = WINDOW

    def __init__(
        self, qpn: int, peer_qpn: int, line_bps: int, rate_ctl: RateControl, rto_ns: int
    ) -> None:
        super().__init__(qpn, peer_qpn, line_bps, rate_ctl, rto_ns)
        self._again: deque[int] = deque()
        self._recover = 0  # after a timeout: packets below this one may be lost as well

    def on_resend(self, psn: int) -> None:
        """The receiver misses exactly this packet."""
        if self.acked_psn <= psn < self.next_psn and psn not in self._again:
            self._again.append(psn)

    def _sendable(self) -> bool:
        return bool(self._again) or super()._sendable()

    def _take(self) -> int:
        return self._again.popleft() if self._again else super()._take()

    def _build(self, psn: int) -> OutPacket:
        packet = super()._build(psn)
        if psn >= self._sent_psn:
            return packet
        # Sent before: ask for an ACK, because it may have been the last one missing.
        head = replace(packet.headers.bth, ack_req=True)
        return replace(packet, headers=replace(packet.headers, bth=head))

    def on_ack(self, psn: int, msn: int, now_ns: int) -> None:
        super().on_ack(psn, msn, now_ns)
        if self.acked_psn < self._recover:
            self.on_resend(self.acked_psn)

    def poll_timers(self, now_ns: int) -> None:
        # The timeout is longer than any queue, so nothing is on its way any more. Resend the
        # oldest packet; its ACK names the next one that is missing.
        if self.acked_psn < self.next_psn and now_ns - self.last_progress_ns >= self.rto_ns:
            self._counters["rto_events"] += 1
            self._recover = self.next_psn
            self.on_resend(self.acked_psn)
            self.last_progress_ns = now_ns


class RudResponder(Responder):
    def __init__(self, qpn: int, peer_qpn: int, notifier: Notifier | None) -> None:
        super().__init__(qpn, peer_qpn, notifier)
        # The receive bitmap. Each set bit also holds what delivering that packet takes.
        self._early: dict[int, tuple[Headers, int]] = {}
        self._seen = 0  # one past the highest PSN that arrived
        self._holes: dict[int, int] = {}  # missing PSN: when to ask for it, oldest first
        self._requests = 0
        self._ack_at = ACK_EVERY  # having delivered up to here is worth an ACK
        self._counters["ooo_packets"] = 0

    def _accept(self, headers: Headers, payload_len: int, now_ns: int) -> list[OutPacket]:
        c, psn = self._counters, headers.bth.psn
        if psn >= self.expected_psn + WINDOW:
            c["ooo_drops"] += 1
            return []
        if psn < self.expected_psn or psn in self._early:
            c["dup_drops"] += 1
            return self._ack()
        c["ooo_packets"] += psn > self.expected_psn
        self._holes |= dict.fromkeys(range(self._seen, psn), now_ns + HOLE_NS)
        self._seen = max(self._seen, psn + 1)
        self._holes.pop(psn, None)
        self._early[psn] = headers, payload_len
        done = c["msn"]
        while (packet := self._early.pop(self.expected_psn, None)) is not None:
            self._deliver(*packet, now_ns)
        due = headers.bth.ack_req or c["msn"] > done or self.expected_psn >= self._ack_at
        return self._ack() if due else []

    def _ack(self) -> list[OutPacket]:
        """Everything below expected_psn has arrived. Before the first packet there is no ACK."""
        self._ack_at = self.expected_psn + ACK_EVERY
        return [self._reply(bth.SYNDROME_ACK, self.expected_psn - 1)] if self.expected_psn else []

    def poll_timers(self, now_ns: int) -> list[OutPacket]:
        """Ask once for every packet missing for 5 ms. If that gets lost, the sender times out."""
        due = [psn for psn, at in self._holes.items() if at <= now_ns]
        for psn in due:
            del self._holes[psn]
        return [self._request(psn) for psn in due]

    def _request(self, psn: int) -> OutPacket:
        head = Bth(bth.WRITE_ONLY_IMM, self.peer_qpn & ~0xFF | RESEND_QP, self._requests)
        self._requests += 1
        return self._control(Headers(head, Reth(0, 0, 0), (self.peer_qpn & 0xFF) << 24 | psn))

    def next_wakeup_ns(self) -> int | None:
        return next(iter(self._holes.values()), None)

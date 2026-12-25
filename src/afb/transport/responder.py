"""The receiving half of an RC queue pair (spec Section 3.9 item 2)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Protocol

from afb.transport import OutPacket
from afb.wire import bth
from afb.wire.bth import Aeth, Bth, Headers

DELAY_BIN_NS = 10_000
DELAY_BINS = 200_000  # 2 s; the last bin also holds everything later


class Notifier(Protocol):
    def on_ce(self, now_ns: int) -> bool:
        """A marked packet arrived. True means send a CNP now."""
        ...


@dataclass(frozen=True, slots=True)
class Completion:
    msg_id: int | None
    error: str | None
    at_ns: int


class Responder:
    def __init__(self, qpn: int, peer_qpn: int, notifier: Notifier | None) -> None:
        self.qpn = qpn
        self.peer_qpn = peer_qpn
        self.notifier = notifier
        self.expected_psn = 0
        self.delay_bins: dict[int, int] = {}
        self.cnp_times: list[int] = []  # arrival of the marked packet behind each CNP
        self._nak_sent_for = -1
        self._expected: deque[tuple[int, int, int]] = deque()  # (msg_id, bytes, imm) in order
        self._received = 0  # payload bytes of the message in progress
        self._completions: list[Completion] = []
        self._counters = dict.fromkeys(
            ("rx_packets", "ce_seen", "cnps_sent", "ooo_drops", "dup_drops", "msn"), 0
        )

    def expect(self, msg_id: int, nbytes: int, imm: int) -> None:
        """Announce the next message this QP will carry, in sending order."""
        self._expected.append((msg_id, nbytes, imm))

    def on_data(
        self, headers: Headers, payload_len: int, ce: bool, send_ts_ns: int | None, now_ns: int
    ) -> list[OutPacket]:
        """Take one data packet. Returns the ACK, NAK and CNP packets to send."""
        c = self._counters
        c["rx_packets"] += 1
        if send_ts_ns is not None:
            i = min(max(now_ns - send_ts_ns, 0) // DELAY_BIN_NS, DELAY_BINS - 1)
            self.delay_bins[i] = self.delay_bins.get(i, 0) + 1
        out = []
        if ce:
            c["ce_seen"] += 1
            if self.notifier is not None and self.notifier.on_ce(now_ns):
                c["cnps_sent"] += 1
                self.cnp_times.append(now_ns)
                out.append(self._control(Headers(Bth(bth.CNP, self.peer_qpn, 0, becn=True))))

        return out + self._accept(headers, payload_len, now_ns)

    def _accept(self, headers: Headers, payload_len: int, now_ns: int) -> list[OutPacket]:
        psn = headers.bth.psn
        if psn == self.expected_psn:
            self._deliver(headers, payload_len, now_ns)
            return [self._reply(bth.SYNDROME_ACK, psn)] if headers.bth.ack_req else []
        if psn > self.expected_psn:
            self._counters["ooo_drops"] += 1
            if self._nak_sent_for == self.expected_psn:
                return []
            self._nak_sent_for = self.expected_psn
            return [self._reply(bth.SYNDROME_NAK, self.expected_psn)]
        self._counters["dup_drops"] += 1
        return [self._reply(bth.SYNDROME_ACK, self.expected_psn - 1)]

    def _deliver(self, headers: Headers, payload_len: int, now_ns: int) -> None:
        self.expected_psn += 1
        self._received += payload_len
        if headers.bth.opcode in (bth.WRITE_LAST_IMM, bth.WRITE_ONLY):
            self._complete(headers.imm, now_ns)

    def _complete(self, imm: int | None, now_ns: int) -> None:
        self._counters["msn"] += 1
        received, self._received = self._received, 0
        shown = "none" if imm is None else f"0x{imm:x}"
        if not self._expected:
            error = f"unexpected message, ImmDt {shown}"
            self._completions.append(Completion(None, error, now_ns))
            return
        msg_id, nbytes, want = self._expected.popleft()
        problem = None
        if imm is not None and imm != want:
            problem = f"ImmDt {shown}, expected 0x{want:x}"
        elif received != nbytes:
            problem = f"{received} bytes received, expected {nbytes}"
        self._completions.append(Completion(msg_id, problem, now_ns))

    def _reply(self, syndrome: int, psn: int) -> OutPacket:
        aeth = Aeth(syndrome, self._counters["msn"])
        return self._control(Headers(Bth(bth.ACKNOWLEDGE, self.peer_qpn, psn), aeth=aeth))

    def _control(self, headers: Headers) -> OutPacket:
        return OutPacket(headers, 0, control=True)

    def poll_timers(self, now_ns: int) -> list[OutPacket]:
        """Go-Back-N answers packets and never acts on its own."""
        return []

    def next_wakeup_ns(self) -> int | None:
        return None

    def completions(self) -> list[Completion]:
        """Messages completed since the last call."""
        out, self._completions = self._completions, []
        return out

    def pending(self) -> int:
        """Announced messages that have not arrived completely."""
        return len(self._expected)

    def counters(self) -> dict[str, int]:
        return dict(self._counters)

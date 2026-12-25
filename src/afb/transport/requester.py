"""The sending half of an RC queue pair (spec Section 3.9 item 1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from afb.transport import OutPacket
from afb.wire import bth
from afb.wire.bth import PAYLOAD, Bth, Headers, Reth

ACK_EVERY = 32
WINDOW = 4096
MAX_LAG_FRAMES = 8
PSN_SPACE = 1 << 24


class RateControl(Protocol):
    def rate_bps(self, now_ns: int) -> float: ...
    def on_sent(self, nbytes: int, now_ns: int) -> None: ...
    def on_cnp(self, now_ns: int) -> None: ...


@dataclass(frozen=True, slots=True)
class _Message:
    msg_id: int
    first: int  # PSN of the first and the last packet
    last: int
    nbytes: int
    imm: int


class Requester:
    window = WINDOW

    def __init__(
        self, qpn: int, peer_qpn: int, line_bps: int, rate_ctl: RateControl, rto_ns: int
    ) -> None:
        self.qpn = qpn
        self.peer_qpn = peer_qpn
        self.line_bps = line_bps
        self.rate_ctl = rate_ctl
        self.rto_ns = rto_ns
        self.next_psn = 0
        self.acked_psn = 0  # every PSN below this one is acknowledged
        self.last_progress_ns = 0
        self.next_tx_ns = 0
        self.psn_limit = PSN_SPACE  # with admission the target raises it from 0, grant by grant
        self._end_psn = 0  # one past the last PSN of the last posted message
        self._sent_psn = 0  # one past the highest PSN ever sent
        self._last_nak = -1
        self._messages: list[_Message] = []
        self._sending = 0  # index of the message that holds next_psn
        self._unacked = 0  # index of the first message not fully acknowledged
        self._acked_ids: list[int] = []
        self.cnp_log: list[tuple[int, float, float]] = []  # (time, rate before, rate after)
        self._counters = dict.fromkeys(
            ("tx_packets", "tx_bytes", "retx_packets", "naks_rx", "cnps_rx", "rto_events"), 0
        )

    def post(self, msg_id: int, nbytes: int, imm: int) -> None:
        """Queue a message. Its last packet carries imm = iteration << 12 | step << 4 | q."""
        if nbytes <= 0 or nbytes % 4:
            raise ValueError(f"message size {nbytes} is not a positive multiple of 4")
        first = self._end_psn
        end = first + (nbytes + PAYLOAD - 1) // PAYLOAD
        if end > PSN_SPACE:
            # shortcut: PSNs never wrap, a QP carries at most 16 GiB; add wrap for longer jobs
            raise OverflowError(f"QP 0x{self.qpn:06x} needs more than {PSN_SPACE} PSNs")
        self._messages.append(_Message(msg_id, first, end - 1, nbytes, imm))
        self._end_psn = end

    def _sendable(self) -> bool:
        end = min(self._end_psn, self.psn_limit)
        return self.next_psn < end and self.next_psn - self.acked_psn < self.window

    def next_packet(self, now_ns: int) -> OutPacket | None:
        """The next data packet if one is due, else None. A returned packet counts as sent."""
        if now_ns < self.next_tx_ns or not self._sendable():
            return None
        psn = self._take()
        packet = self._build(psn)
        if self.acked_psn == psn:
            self.last_progress_ns = now_ns  # nothing was in flight: the timeout starts here
        self._counters["retx_packets"] += psn < self._sent_psn
        self._sent_psn = max(self._sent_psn, self.next_psn)

        size = packet.frame_bytes
        self._counters["tx_packets"] += 1
        self._counters["tx_bytes"] += size
        self.rate_ctl.on_sent(size, now_ns)
        gap = int(size * 8e9 / min(self.line_bps, self.rate_ctl.rate_bps(now_ns)))
        self.next_tx_ns = max(self.next_tx_ns, now_ns - MAX_LAG_FRAMES * gap) + gap
        return packet

    def _take(self) -> int:
        self.next_psn += 1
        return self.next_psn - 1

    def _build(self, psn: int) -> OutPacket:
        while self._messages[self._sending].last < psn:
            self._sending += 1
        while self._messages[self._sending].first > psn:
            self._sending -= 1
        m = self._messages[self._sending]
        first, last = psn == m.first, psn == m.last
        ack_req = last or psn % ACK_EVERY == 0
        length = m.nbytes - (psn - m.first) * PAYLOAD if last else PAYLOAD
        reth = imm = None
        if first:
            opcode = bth.WRITE_ONLY if last else bth.WRITE_FIRST
            step, q = m.imm >> 4 & 0xFF, m.imm & 0xF
            rkey = 0xAFB00000 | self.qpn >> 12 & 0xF
            reth = Reth(step << 32 | q << 24, rkey, m.nbytes)
        elif last:
            opcode, imm = bth.WRITE_LAST_IMM, m.imm
        else:
            opcode = bth.WRITE_MIDDLE
        return OutPacket(Headers(Bth(opcode, self.peer_qpn, psn, ack_req), reth, imm), length)

    def on_ack(self, psn: int, msn: int, now_ns: int) -> None:
        if not self.acked_psn <= psn < self._sent_psn:
            return
        self.acked_psn = psn + 1
        self.last_progress_ns = now_ns
        # After a timeout rewound too far, the first ACK says what already arrived.
        self.next_psn = max(self.next_psn, self.acked_psn)
        while (
            self._unacked < len(self._messages)
            and self._messages[self._unacked].last < self.acked_psn
        ):
            self._acked_ids.append(self._messages[self._unacked].msg_id)
            self._unacked += 1

    def on_nak(self, psn: int, now_ns: int) -> None:
        """Go back to the missing packet, once per missing packet."""
        if not self.acked_psn <= psn < self.next_psn or psn == self._last_nak:
            return
        self._last_nak = psn
        self._counters["naks_rx"] += 1
        self.next_psn = psn

    def on_grant(self, limit: int) -> None:
        """The target allows every PSN below limit."""
        self.psn_limit = max(self.psn_limit, limit)

    def on_cnp(self, now_ns: int) -> None:
        self._counters["cnps_rx"] += 1
        before = self.rate_ctl.rate_bps(now_ns)
        self.rate_ctl.on_cnp(now_ns)
        self.cnp_log.append((now_ns, before, self.rate_ctl.rate_bps(now_ns)))

    def poll_timers(self, now_ns: int) -> None:
        if self.acked_psn < self.next_psn and now_ns - self.last_progress_ns >= self.rto_ns:
            self._counters["rto_events"] += 1
            self.next_psn = self.acked_psn
            self.last_progress_ns = now_ns

    def next_tx_due_ns(self) -> int | None:
        return self.next_tx_ns if self._sendable() else None

    def next_wakeup_ns(self) -> int | None:
        """When next_packet or poll_timers has something to do, None if only a reply can help."""
        times = [self.next_tx_ns] if self._sendable() else []
        if self.acked_psn < self.next_psn:
            times.append(self.last_progress_ns + self.rto_ns)
        return min(times, default=None)

    def acked_messages(self) -> list[int]:
        """Ids of messages fully acknowledged since the last call."""
        out, self._acked_ids = self._acked_ids, []
        return out

    def idle(self) -> bool:
        return self.acked_psn == self._end_psn

    def counters(self) -> dict[str, int]:
        return dict(self._counters)

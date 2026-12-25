"""One GPU: its QP sockets, the receive socket, and the loop that drives the state machines."""

from __future__ import annotations

import heapq
import select
import socket
import struct
import time
from collections import defaultdict, deque
from itertools import cycle
from typing import Any

from afb.agent.sockets import TOS_CONTROL, qp_socket, rx_socket
from afb.collectives.schedule import ADMISSION_QP, CONTROL_QP, RESEND_QP, Transfer
from afb.dcqcn.admission import GRANT, RTS, Admission
from afb.dcqcn.np import DcqcnNp
from afb.dcqcn.profiles import Profile
from afb.dcqcn.rp import DcqcnRp
from afb.transport import OutPacket
from afb.transport.requester import MAX_LAG_FRAMES, RateControl, Requester
from afb.transport.responder import Responder
from afb.transport.rud import RudRequester, RudResponder
from afb.wire import bth
from afb.wire.bth import ICRC, OUTER, PAYLOAD, ROCE_PORT, Bth, Headers, Reth, WireError
from afb.wire.icrc import seal, verify

CONTROL_SPORT = 49151  # one below the data QPs' range
RX_BATCH = 64
TIMER_CHECK_NS = 1_000_000
LINGER_NS = 50_000_000  # keep answering until no packet has arrived for this long
MAX_SLEEP_NS = 20_000_000
# While traffic flows the loop wakes on a timer, not per packet, as a NIC moderates interrupts.
# One wake-up costs about as much CPU as handling a packet, and eight agents share one laptop.
COALESCE_NS = 200_000
TX_BATCH = 32  # frames per turn and port, so sending cannot starve the receive side
RX_BIN_NS = 100_000_000
RATE_SAMPLE_NS = 10_000_000
FRAME = OUTER + 12 + PAYLOAD + ICRC  # a full data packet on the wire
ZEROS = bytes(PAYLOAD)
_TS = struct.Struct(">Q")


class LineRate:
    """No congestion control: every packet leaves at the line rate."""

    def __init__(self, line_bps: int) -> None:
        self.line_bps = line_bps

    def rate_bps(self, now_ns: int) -> float:
        return self.line_bps

    def on_sent(self, nbytes: int, now_ns: int) -> None:
        pass

    def on_cnp(self, now_ns: int) -> None:
        pass


class _SendQp:
    def __init__(
        self, spec: dict[str, Any], rto_ns: int, dcqcn: Profile | None, unordered: bool
    ) -> None:
        self.spec = spec
        self.src_ip: str = spec["src_ip"]
        self.dst = (spec["dst_ip"], ROCE_PORT)
        # One socket, or with spraying one per path; packet i leaves on socket i mod 4.
        ports = spec.get("spray") or [spec["sport"]]
        socks = [(qp_socket(self.src_ip, port), port) for port in ports]
        for sock, _ in socks:
            sock.setblocking(False)
        self.socks = cycle(socks)
        line = spec["line_bps"]
        self.rate: RateControl = DcqcnRp(dcqcn, line) if dcqcn else LineRate(line)
        kind = RudRequester if unordered else Requester
        self.req = kind(spec["qpn"], spec["peer_qpn"], line, self.rate, rto_ns)
        # a packet its socket had no room for
        self.blocked: tuple[socket.socket, bytes] | None = None
        self.rate_samples: list[tuple[int, int]] = []  # (10 ms slot, bit/s), changes only

    def sample_rate(self, slot: int, now: int) -> None:
        rate = int(self.rate.rate_bps(now))
        if not self.rate_samples or self.rate_samples[-1][1] != rate:
            self.rate_samples.append((slot, rate))


class Port:
    """One NIC. Its QPs take turns, and together with ACKs they never exceed its line rate."""

    def __init__(self, line_bps: int) -> None:
        self.line_bps = line_bps
        self.next_tx_ns = 0
        self.turns: deque[_SendQp] = deque()

    def charge(self, nbytes: int, now_ns: int) -> None:
        # The same catch-up limit as for one QP (spec 3.9 item 3).
        oldest = now_ns - MAX_LAG_FRAMES * self._time_ns(FRAME)
        self.next_tx_ns = max(self.next_tx_ns, oldest) + self._time_ns(nbytes)

    def _time_ns(self, nbytes: int) -> int:
        return int(nbytes * 8e9 / self.line_bps)

    def next(self, now_ns: int) -> tuple[_SendQp, OutPacket] | None:
        """The packet to send now and its QP, or None if the port or all its QPs must wait."""
        if now_ns < self.next_tx_ns:
            return None
        for _ in range(len(self.turns)):
            qp = self.turns[0]
            self.turns.rotate(-1)
            if qp.blocked is None and (packet := qp.req.next_packet(now_ns)) is not None:
                self.charge(packet.frame_bytes, now_ns)
                return qp, packet
        return None


class _RecvQp:
    def __init__(
        self,
        spec: dict[str, Any],
        control: socket.socket,
        dcqcn: Profile | None,
        unordered: bool,
    ) -> None:
        self.spec = spec
        notifier = DcqcnNp(dcqcn.cnp_interval_ns) if dcqcn else None
        kind = RudResponder if unordered else Responder
        self.resp = kind(spec["peer_qpn"], spec["qpn"], notifier)
        self.control = control
        self.local_ip: str = spec["dst_ip"]
        self.peer_ip: str = spec["src_ip"]
        self.rx_bins: dict[int, int] = defaultdict(int)  # payload bytes per 100 ms


class _TokenQp:
    """One direction of control QP 255: single packets, in order, never acknowledged."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.psn = 0
        self.expected: deque[Transfer] = deque()


class Agent:
    def __init__(self, job: dict[str, Any], rank: int) -> None:
        self.rank = rank
        self.t_start: int = job["t_start_ns"]
        self.deadline: int = job["deadline_ns"]
        self.stop_at: int | None = job.get("stop_ns")  # duration based jobs end here
        self.errors: list[str] = []
        self.malformed = self.icrc_errors = 0
        self.max_lag = 0
        self.sent: dict[int, list[int]] = {}  # transfer id: [start, acknowledged]
        self.received: dict[int, int] = {}  # transfer id: completed

        mine = [q for q in job["qps"] if rank in (q["src"], q["dst"])]
        self.rx = rx_socket()
        self.rx.setblocking(False)
        local_ips = {q["src_ip"] if q["src"] == rank else q["dst_ip"] for q in mine}
        self.controls = {ip: qp_socket(ip, CONTROL_SPORT, TOS_CONTROL) for ip in local_ips}
        for control in self.controls.values():
            control.setblocking(False)
        self.local_ip = {  # peer address: the address of ours it talks to, needed for the ICRC
            q["dst_ip" if q["src"] == rank else "src_ip"]: q[
                "src_ip" if q["src"] == rank else "dst_ip"
            ]
            for q in mine
        }
        dcqcn = Profile(**job["dcqcn"]) if job["dcqcn"] else None
        unordered = job.get("transport") == "rud"
        out = [q for q in mine if q["src"] == rank]
        back = [q for q in mine if q["dst"] == rank]
        self.send = {
            q["qpn"]: _SendQp(q, job["rto_ns"], dcqcn, unordered)
            for q in out
            if q["q"] != CONTROL_QP
        }
        self.ports = {qp.src_ip: Port(qp.req.line_bps) for qp in self.send.values()}
        for qp in self.send.values():
            self.ports[qp.src_ip].turns.append(qp)
        self.recv = {
            q["peer_qpn"]: _RecvQp(q, self.controls[q["dst_ip"]], dcqcn, unordered)
            for q in back
            if q["q"] != CONTROL_QP
        }
        self.token_out = {q["dst"]: _TokenQp(q) for q in out if q["q"] == CONTROL_QP}
        self.token_in = {q["peer_qpn"]: _TokenQp(q) for q in back if q["q"] == CONTROL_QP}
        # Receiver-driven admission: peers and QP indexes are enough to name a QP on either side.
        self.admission = Admission(self.recv) if job.get("admission") else None
        self.send_to = {(q.spec["dst"], q.spec["q"]): q for q in self.send.values()}
        self.recv_from = {(q.spec["src"], q.spec["q"]): n for n, q in self.recv.items()}
        self.admission_psn = 0
        if self.admission:
            for sender in self.send.values():
                sender.req.psn_limit = 0
        self._plan([Transfer(**{**t, "deps": tuple(t["deps"])}) for t in job["transfers"]])

    def _plan(self, transfers: list[Transfer]) -> None:
        """Announce what arrives here, and index what this rank sends by what it waits for."""
        send_qp = self.send_to
        recv_qp = {key: self.recv[n] for key, n in self.recv_from.items()}
        token_in = {q.spec["src"]: q for q in self.token_in.values()}
        self.qp_of: dict[int, _SendQp] = {}
        self.waiting: dict[int, int] = {}
        self.dependents: dict[int, list[Transfer]] = defaultdict(list)
        self.starts: list[tuple[int, int, Transfer]] = []  # heap of (time, id, transfer)
        for t in transfers:
            if t.dst == self.rank and t.q == CONTROL_QP:
                token_in[t.src].expected.append(t)
            elif t.dst == self.rank:
                recv_qp[t.src, t.q].resp.expect(t.id, t.bytes, t.imm)
            if t.src != self.rank:
                continue
            if t.q != CONTROL_QP:
                self.qp_of[t.id] = send_qp[t.dst, t.q]
            self.waiting[t.id] = len(t.deps)
            for dep in t.deps:
                self.dependents[dep].append(t)
            if not t.deps:
                heapq.heappush(self.starts, (self.t_start + t.compute_ns, t.id, t))
        self.to_send = len(self.waiting)

    def _completed(self, transfer_id: int, now: int) -> None:
        """A transfer finished on this rank; start whatever waited for it."""
        for t in self.dependents.pop(transfer_id, ()):
            self.waiting[t.id] -= 1
            if self.waiting[t.id] == 0:
                heapq.heappush(self.starts, (now + t.compute_ns, t.id, t))

    def _start_due(self, now: int) -> None:
        while self.starts and self.starts[0][0] <= now:
            _, _, t = heapq.heappop(self.starts)
            self.sent[t.id] = [now, 0]
            if t.q == CONTROL_QP:
                self._send_token(t)
                self._sent(t.id, now)
            else:
                qp = self.qp_of[t.id]
                qp.req.post(t.id, t.bytes, t.imm)
                if self.admission:
                    packets = -(-t.bytes // PAYLOAD)
                    self._send_admission(RTS, t.dst, t.q, packets, qp.src_ip, qp.dst[0])

    def _sent(self, transfer_id: int, now: int) -> None:
        self.sent[transfer_id][1] = now
        self.to_send -= 1
        self._completed(transfer_id, now)

    def _received(self, transfer_id: int, now: int) -> None:
        self.received[transfer_id] = now
        self._completed(transfer_id, now)

    # Receiving

    def _receive(self) -> int:
        """Handle a batch of arrived packets, return how many there were."""
        for n in range(RX_BATCH):
            try:
                data, ancillary, _, (src_ip, sport) = self.rx.recvmsg(2048, 64)
            except BlockingIOError:
                return n
            now = time.monotonic_ns()
            local_ip = self.local_ip.get(src_ip)
            if local_ip is None:
                self.malformed += 1
                continue
            if not verify(src_ip, local_ip, sport, data):
                self.icrc_errors += 1
                continue
            try:
                headers, offset = Headers.unpack(data)
            except WireError:
                self.malformed += 1
                continue
            if headers.bth.opcode in (bth.ACKNOWLEDGE, bth.CNP):
                self._on_control(headers, now)
            elif headers.bth.opcode == bth.WRITE_ONLY_IMM:
                if headers.bth.dest_qp & 0xFF == ADMISSION_QP:
                    self._on_admission(headers)
                elif headers.bth.dest_qp & 0xFF == RESEND_QP:
                    self._on_resend_request(headers)
                else:
                    self._on_token(headers, now)
            else:
                ce = any(
                    level == socket.IPPROTO_IP and kind == socket.IP_TOS and value[0] & 3 == 3
                    for level, kind, value in ancillary
                )
                self._on_data(headers, data, offset, ce, now)
        return RX_BATCH

    def _on_control(self, headers: Headers, now: int) -> None:
        qp = self.send.get(headers.bth.dest_qp)
        if qp is None:
            self.malformed += 1
            return
        if headers.aeth is None:
            qp.req.on_cnp(now)
        elif headers.aeth.syndrome == bth.SYNDROME_NAK:
            qp.req.on_nak(headers.bth.psn, now)
        else:
            qp.req.on_ack(headers.bth.psn, headers.aeth.msn, now)
            for transfer_id in qp.req.acked_messages():
                self._sent(transfer_id, now)

    def _on_data(self, headers: Headers, data: bytes, offset: int, ce: bool, now: int) -> None:
        qp = self.recv.get(headers.bth.dest_qp)
        if qp is None:
            self.malformed += 1
            return
        payload_len = len(data) - offset - ICRC
        sent_at = _TS.unpack_from(data, offset)[0] if payload_len >= _TS.size else None
        qp.rx_bins[(now - self.t_start) // RX_BIN_NS] += payload_len
        before = qp.resp.expected_psn
        for reply in qp.resp.on_data(headers, payload_len, ce, sent_at, now):
            self._send_control(qp, reply)
        for done in qp.resp.completions():
            if done.error:
                self.errors.append(f"transfer {done.msg_id}: {done.error}")
            if done.msg_id is not None:
                self._received(done.msg_id, now)
        if self.admission:
            self._send_grants(self.admission.on_received(qp.resp.expected_psn - before))

    def _on_admission(self, headers: Headers) -> None:
        """An RTS from a peer that wants to send here, or a grant from one we send to."""
        peer = headers.bth.dest_qp >> 8 & 0xF
        kind = headers.reth.va if headers.reth else 0
        q, value = (headers.imm or 0) >> 24, (headers.imm or 0) & 0xFFFFFF
        if self.admission and kind == RTS and (peer, q) in self.recv_from:
            self._send_grants(self.admission.on_rts(self.recv_from[peer, q], value))
        elif self.admission and kind == GRANT and (peer, q) in self.send_to:
            self.send_to[peer, q].req.on_grant(value)
        else:
            self.malformed += 1

    def _send_grants(self, grants: list[Any]) -> None:
        for n, limit in grants:
            qp = self.recv[n]
            peer, q = qp.spec["src"], qp.spec["q"]
            self._send_admission(GRANT, peer, q, limit, qp.local_ip, qp.peer_ip)

    def _send_admission(
        self, kind: int, peer: int, q: int, value: int, src_ip: str, dst_ip: str
    ) -> None:
        dest_qp = 0x100000 | peer << 12 | self.rank << 8 | ADMISSION_QP
        head = Bth(bth.WRITE_ONLY_IMM, dest_qp, self.admission_psn)
        self.admission_psn = (self.admission_psn + 1) % (1 << 24)
        body = Headers(head, Reth(kind, 0, 0), q << 24 | value).pack()
        self._put_control(self.controls[src_ip], src_ip, dst_ip, body)

    def _on_resend_request(self, headers: Headers) -> None:
        peer, imm = headers.bth.dest_qp >> 8 & 0xF, headers.imm or 0
        qp = self.send_to.get((peer, imm >> 24))
        if qp is None or not isinstance(qp.req, RudRequester):
            self.malformed += 1
            return
        qp.req.on_resend(imm & 0xFFFFFF)

    def _on_token(self, headers: Headers, now: int) -> None:
        qp = self.token_in.get(headers.bth.dest_qp)
        if qp is None or not qp.expected:
            self.malformed += 1
            return
        t = qp.expected.popleft()
        if headers.imm != t.imm:
            self.errors.append(f"transfer {t.id}: token {headers.imm}, expected {t.imm}")
        self._received(t.id, now)

    def _send_token(self, t: Transfer) -> None:
        qp = self.token_out[t.dst]
        head = Bth(bth.WRITE_ONLY_IMM, qp.spec["peer_qpn"], qp.psn)
        qp.psn += 1
        body = Headers(head, Reth(0, 0, 0), t.imm).pack()
        self._put_control(
            self.controls[qp.spec["src_ip"]], qp.spec["src_ip"], qp.spec["dst_ip"], body
        )

    def _send_control(self, qp: _RecvQp, packet: OutPacket) -> None:
        self._put_control(qp.control, qp.local_ip, qp.peer_ip, packet.headers.pack())

    def _put_control(self, sock: socket.socket, src_ip: str, dst_ip: str, body: bytes) -> None:
        data = seal(src_ip, dst_ip, CONTROL_SPORT, body)
        if port := self.ports.get(src_ip):
            port.charge(OUTER + len(data), time.monotonic_ns())
        try:
            sock.sendto(data, (dst_ip, ROCE_PORT))
        except BlockingIOError:
            # Control packets are tiny and have their own class; a full buffer means a broken run.
            self.errors.append("control socket buffer full")

    # Sending

    def _transmit(self, port: Port) -> None:
        """Send what is due on one port, a packet from each QP in turn."""
        for qp in port.turns:
            if qp.blocked is not None:
                self._put(qp, *qp.blocked)
        for _ in range(TX_BATCH):
            turn = port.next(now := time.monotonic_ns())
            if turn is None:
                return
            qp, packet = turn
            stamp = _TS.pack(now)[: packet.payload_len]
            rest = ZEROS[: packet.payload_len - len(stamp)]
            body = packet.headers.pack() + stamp + rest
            sock, sport = next(qp.socks)
            self._put(qp, sock, seal(qp.src_ip, qp.dst[0], sport, body))

    def _put(self, qp: _SendQp, sock: socket.socket, data: bytes) -> None:
        try:
            sock.sendto(data, qp.dst)
        except BlockingIOError:
            qp.blocked = sock, data
        else:
            qp.blocked = None

    # The loop

    def _finished(self) -> bool:
        return self.to_send == 0 and self._open_receives() == 0

    def _open_receives(self) -> int:
        messages = sum(q.resp.pending() for q in self.recv.values())
        return messages + sum(len(q.expected) for q in self.token_in.values())

    def run(self) -> None:
        now = time.monotonic_ns()
        if now > self.t_start:
            self.errors.append(f"started {(now - self.t_start) / 1e6:.1f} ms late")
        else:
            time.sleep((self.t_start - now) / 1e9)
        last_packet = last_timers = last_wake = time.monotonic_ns()
        stopped = False
        due: int | None = None
        next_sample = self.t_start
        while True:
            now = time.monotonic_ns()
            if due is not None and now > due:
                self.max_lag = max(self.max_lag, now - max(due, last_wake))
            last_wake = now

            busy = self._receive() > 0
            if busy:
                last_packet = now
            if self.stop_at is not None and now >= self.stop_at:
                stopped = True
            if stopped or self._finished():
                if now - last_packet >= LINGER_NS:
                    return
            elif now >= self.deadline:
                self.errors.append(
                    f"timed out: {self.to_send} sends and {self._open_receives()} receives open"
                )
                return

            due = None
            if now >= next_sample:
                slot = (now - self.t_start) // RATE_SAMPLE_NS
                next_sample = self.t_start + (slot + 1) * RATE_SAMPLE_NS
                for qp in self.send.values():
                    qp.sample_rate(slot, now)
            if not stopped:
                self._start_due(now)
                if now - last_timers >= TIMER_CHECK_NS:
                    last_timers = now
                    for qp in self.send.values():
                        qp.req.poll_timers(now)
                    for peer in self.recv.values():
                        for request in peer.resp.poll_timers(now):
                            self._send_control(peer, request)
                for port in self.ports.values():
                    self._transmit(port)
                    for qp in port.turns:
                        if qp.blocked is not None:
                            busy = True
                        elif (at := qp.req.next_tx_due_ns()) is not None:
                            at = max(at, port.next_tx_ns)
                            due = at if due is None else min(due, at)

            wake = now + MAX_SLEEP_NS
            if due is not None:
                wake = min(wake, due)
            if self.starts:
                wake = min(wake, self.starts[0][0])
            for peer in self.recv.values():
                if (at := peer.resp.next_wakeup_ns()) is not None:
                    wake = min(wake, max(at, last_timers + TIMER_CHECK_NS))
            now = time.monotonic_ns()
            if busy or wake < now + COALESCE_NS:
                time.sleep(COALESCE_NS / 1e9)
            else:
                # select, not epoll: epoll sleeps in whole milliseconds, a frame takes 87 us.
                select.select([self.rx], [], [], (wake - now) / 1e9)

    def report(self) -> dict[str, Any]:
        delay: dict[int, int] = defaultdict(int)
        for r in self.recv.values():
            for i, n in r.resp.delay_bins.items():
                delay[i] += n
        cut = ("src", "dst", "q")
        return {
            "rank": self.rank,
            "sent": [[i, *times] for i, times in self.sent.items()],
            "received": [[i, at] for i, at in self.received.items()],
            "requesters": [
                {k: q.spec[k] for k in cut}
                | q.req.counters()
                | {"cnp_log": q.req.cnp_log, "rate_samples": q.rate_samples}
                for q in self.send.values()
            ],
            "responders": [
                {k: q.spec[k] for k in cut}
                | q.resp.counters()
                | {"cnp_times": q.resp.cnp_times, "rx_bins": dict(sorted(q.rx_bins.items()))}
                for q in self.recv.values()
            ],
            "delay_bins_10us": dict(sorted(delay.items())),
            "icrc_errors": self.icrc_errors,
            "malformed": self.malformed,
            "max_loop_lag_ns": self.max_lag,
            "cpu_s": time.process_time(),
            "errors": self.errors,
        }

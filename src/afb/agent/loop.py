"""One GPU: its QP sockets, the receive socket, and the loop that drives the state machines."""

from __future__ import annotations

import heapq
import select
import socket
import struct
import time
from collections import defaultdict
from typing import Any

from afb.agent.sockets import TOS_CONTROL, qp_socket, rx_socket
from afb.collectives.schedule import Transfer
from afb.transport import OutPacket
from afb.transport.requester import Requester
from afb.transport.responder import Responder
from afb.wire import bth
from afb.wire.bth import ICRC, PAYLOAD, ROCE_PORT, Headers, WireError
from afb.wire.icrc import seal, verify

CONTROL_SPORT = 49151  # one below the data QPs' range
RX_BATCH = 64
TIMER_CHECK_NS = 1_000_000
LINGER_NS = 50_000_000  # keep answering until no packet has arrived for this long
MAX_SLEEP_NS = 20_000_000
# While traffic flows the loop wakes on a timer, not per packet, as a NIC moderates interrupts.
# One wake-up costs about as much CPU as handling a packet, and eight agents share one laptop.
COALESCE_NS = 200_000
TX_BATCH = 32  # frames per turn over all QPs, so many QPs cannot starve the receive side
RX_BIN_NS = 100_000_000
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
    def __init__(self, spec: dict[str, Any], rto_ns: int) -> None:
        self.spec = spec
        self.src_ip: str = spec["src_ip"]
        self.sport: int = spec["sport"]
        self.dst = (spec["dst_ip"], ROCE_PORT)
        self.sock = qp_socket(self.src_ip, self.sport)
        self.sock.setblocking(False)
        line = spec["line_bps"]
        self.req = Requester(spec["qpn"], spec["peer_qpn"], line, LineRate(line), rto_ns)
        self.blocked: bytes | None = None  # a packet the socket had no room for


class _RecvQp:
    def __init__(self, spec: dict[str, Any], control: socket.socket) -> None:
        self.spec = spec
        self.resp = Responder(spec["peer_qpn"], spec["qpn"], None)
        self.control = control
        self.local_ip: str = spec["dst_ip"]
        self.peer = (spec["src_ip"], ROCE_PORT)
        self.rx_bins: dict[int, int] = defaultdict(int)  # payload bytes per 100 ms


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
        self.send = {q["qpn"]: _SendQp(q, job["rto_ns"]) for q in mine if q["src"] == rank}
        self.recv = {
            q["peer_qpn"]: _RecvQp(q, self.controls[q["dst_ip"]]) for q in mine if q["dst"] == rank
        }
        self._plan([Transfer(**{**t, "deps": tuple(t["deps"])}) for t in job["transfers"]])

    def _plan(self, transfers: list[Transfer]) -> None:
        """Announce what arrives here, and index what this rank sends by what it waits for."""
        send_qp = {(q.spec["dst"], q.spec["q"]): q for q in self.send.values()}
        recv_qp = {(q.spec["src"], q.spec["q"]): q for q in self.recv.values()}
        self.qp_of: dict[int, _SendQp] = {}
        self.waiting: dict[int, int] = {}
        self.dependents: dict[int, list[Transfer]] = defaultdict(list)
        self.starts: list[tuple[int, int, Transfer]] = []  # heap of (time, id, transfer)
        for t in transfers:
            if t.dst == self.rank:
                recv_qp[t.src, t.q].resp.expect(t.id, t.bytes, t.imm)
            if t.src != self.rank:
                continue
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
            self.qp_of[t.id].req.post(t.id, t.bytes, t.imm)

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
                self.sent[transfer_id][1] = now
                self.to_send -= 1
                self._completed(transfer_id, now)

    def _on_data(self, headers: Headers, data: bytes, offset: int, ce: bool, now: int) -> None:
        qp = self.recv.get(headers.bth.dest_qp)
        if qp is None:
            self.malformed += 1
            return
        payload_len = len(data) - offset - ICRC
        sent_at = _TS.unpack_from(data, offset)[0] if payload_len >= _TS.size else None
        qp.rx_bins[(now - self.t_start) // RX_BIN_NS] += payload_len
        for reply in qp.resp.on_data(headers, payload_len, ce, sent_at, now):
            self._send_control(qp, reply)
        for done in qp.resp.completions():
            if done.error:
                self.errors.append(f"transfer {done.msg_id}: {done.error}")
            if done.msg_id is not None:
                self.received[done.msg_id] = now
                self._completed(done.msg_id, now)

    def _send_control(self, qp: _RecvQp, packet: OutPacket) -> None:
        body = packet.headers.pack()
        try:
            qp.control.sendto(seal(qp.local_ip, qp.peer[0], CONTROL_SPORT, body), qp.peer)
        except BlockingIOError:
            # Control packets are tiny and have their own class; a full buffer means a broken run.
            self.errors.append("control socket buffer full")

    # Sending

    def _transmit(self, qp: _SendQp, limit: int) -> None:
        """Send up to limit packets, fewer if pacing or the socket buffer says stop."""
        for _ in range(limit):
            packet = qp.req.next_packet(now := time.monotonic_ns())
            if packet is None:
                return
            stamp = _TS.pack(now)[: packet.payload_len]
            rest = ZEROS[: packet.payload_len - len(stamp)]
            body = packet.headers.pack() + stamp + rest
            if not self._put(qp, seal(qp.src_ip, qp.dst[0], qp.sport, body)):
                return

    def _put(self, qp: _SendQp, data: bytes) -> bool:
        try:
            qp.sock.sendto(data, qp.dst)
        except BlockingIOError:
            qp.blocked = data
            return False
        qp.blocked = None
        return True

    # The loop

    def _finished(self) -> bool:
        return self.to_send == 0 and not any(q.resp.pending() for q in self.recv.values())

    def run(self) -> None:
        now = time.monotonic_ns()
        if now > self.t_start:
            self.errors.append(f"started {(now - self.t_start) / 1e6:.1f} ms late")
        else:
            time.sleep((self.t_start - now) / 1e9)
        last_packet = last_timers = last_wake = time.monotonic_ns()
        stopped = False
        due: int | None = None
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
                    f"timed out: {self.to_send} sends and "
                    f"{sum(q.resp.pending() for q in self.recv.values())} receives open"
                )
                return

            due = None
            if not stopped:
                self._start_due(now)
                if now - last_timers >= TIMER_CHECK_NS:
                    last_timers = now
                    for qp in self.send.values():
                        qp.req.poll_timers(now)
                active = [q for q in self.send.values() if not q.req.idle()]
                share = max(2, TX_BATCH // max(1, len(active)))
                for qp in active:
                    if qp.blocked is None or self._put(qp, qp.blocked):
                        self._transmit(qp, share)
                    if qp.blocked is not None:
                        busy = True
                    elif (at := qp.req.next_tx_due_ns()) is not None:
                        due = at if due is None else min(due, at)

            wake = now + MAX_SLEEP_NS
            if due is not None:
                wake = min(wake, due)
            if self.starts:
                wake = min(wake, self.starts[0][0])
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
                {k: q.spec[k] for k in cut} | q.req.counters() for q in self.send.values()
            ],
            "responders": [
                {k: q.spec[k] for k in cut}
                | q.resp.counters()
                | {"rx_bins": dict(sorted(q.rx_bins.items()))}
                for q in self.recv.values()
            ],
            "delay_bins_10us": dict(sorted(delay.items())),
            "icrc_errors": self.icrc_errors,
            "malformed": self.malformed,
            "max_loop_lag_ns": self.max_lag,
            "cpu_s": time.process_time(),
            "errors": self.errors,
        }

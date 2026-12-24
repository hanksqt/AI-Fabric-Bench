"""Which spine does each source port take? Runs inside a GPU container.

Reads [[dst_ip, sport], ...] on standard input, writes [[dst_ip, sport, answering_ip], ...].
A probe leaves from the same address and port as the QP's data and dies at the spine (TTL 2),
whose ICMP answer comes back on the socket's error queue (spec Section 3.5 item 3).
"""

from __future__ import annotations

import json
import select
import socket
import struct
import sys
import time

from afb.agent.sockets import IP_MTU_DISCOVER, IP_PMTUDISC_DO, IP_RECVERR
from afb.wire.bth import ROCE_PORT

PAYLOAD = b"AFBPROBE"
WAIT_S = 0.5
TRIES = 3
# A node sends at most 1000 ICMP errors per second, 50 at once, whatever icmp_ratelimit says. Eight
# GPUs that each send 16 probes every 40 ms ask 800 per second of each of the four spines.
BATCH, PAUSE_S = 16, 0.04
_ERR = struct.Struct("=IBBBBII")  # struct sock_extended_err
ORIGIN_ICMP, TIME_EXCEEDED = 2, 11


def answer(sock: socket.socket) -> str | None:
    """The address that reported "time exceeded", or None for anything else on the queue."""
    _, ancillary, _, _ = sock.recvmsg(512, 512, socket.MSG_ERRQUEUE)
    for level, kind, data in ancillary:
        if level == socket.IPPROTO_IP and kind == IP_RECVERR and len(data) >= _ERR.size + 8:
            _, origin, icmp_type, code, *_ = _ERR.unpack_from(data)
            if (origin, icmp_type, code) == (ORIGIN_ICMP, TIME_EXCEEDED, 0):
                return socket.inet_ntoa(data[_ERR.size + 4 : _ERR.size + 8])
    return None


def probe(src_ip: str, wanted: list[tuple[str, int]]) -> dict[tuple[str, int], str]:
    """{(dst_ip, sport): answering address} for this batch; unanswered ones are missing."""
    found: dict[tuple[str, int], str] = {}
    socks: dict[int, tuple[socket.socket, tuple[str, int]]] = {}
    poll = select.poll()
    try:
        for dst_ip, sport in wanted:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            s.setsockopt(socket.IPPROTO_IP, IP_RECVERR, 1)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 2)
            s.setsockopt(socket.IPPROTO_IP, IP_MTU_DISCOVER, IP_PMTUDISC_DO)
            s.bind((src_ip, sport))
            socks[s.fileno()] = (s, (dst_ip, sport))
            poll.register(s, 0)  # errors are always reported
            s.sendto(PAYLOAD, (dst_ip, ROCE_PORT))
        end = time.monotonic() + WAIT_S
        while len(found) < len(socks) and (left := end - time.monotonic()) > 0:
            for fd, _ in poll.poll(left * 1000):
                s, key = socks[fd]
                if (spine := answer(s)) is not None:
                    found[key] = spine
                    poll.unregister(fd)
    finally:
        for s, _ in socks.values():
            s.close()
    return found


def main() -> int:
    src_ip = sys.argv[1]
    todo = [(dst, sport) for dst, sport in json.load(sys.stdin)]
    found: dict[tuple[str, int], str] = {}
    for _ in range(TRIES):
        missing = [key for key in todo if key not in found]
        for i in range(0, len(missing), BATCH):
            found |= probe(src_ip, missing[i : i + BATCH])
            time.sleep(PAUSE_S)
    json.dump([[dst, sport, spine] for (dst, sport), spine in found.items()], sys.stdout)
    lost = [
        f"{dst} port {sport}" for dst, sport in dict.fromkeys(todo) if (dst, sport) not in found
    ]
    if lost:
        print(f"no spine answered {TRIES} probes to {', '.join(lost)}", file=sys.stderr)
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())

"""Calibration traffic, run inside a GPU container: python3 -m afb.agent.calib blast|sink."""

from __future__ import annotations

import argparse
import json
import os
import select
import sys
import time
from pathlib import Path

from afb.agent.sockets import qp_socket, rx_socket
from afb.wire.bth import ROCE_PORT, WRITE_MIDDLE, Bth
from afb.wire.icrc import seal

DEST_QP = 0x1FFFFF
FIRST_SPORT = 49152
PAYLOAD = bytes(1024)
FRAME = 42 + 12 + len(PAYLOAD) + 4
MAX_LAG_FRAMES = 8


def blast(
    src: str, dsts: list[str], rate_bps: int, seconds: float, frames: int
) -> dict[str, float]:
    """Send WRITE_MIDDLE frames round robin to dsts, paced at rate_bps in total (0: flat out)."""
    flows = [(qp_socket(src, FIRST_SPORT + i), d, FIRST_SPORT + i) for i, d in enumerate(dsts)]
    frame_ns = FRAME * 8 * 10**9 // rate_bps if rate_bps else 0
    cpu, start = time.process_time(), time.monotonic_ns()
    stop = start + int(seconds * 1e9)
    now = next_tx = start
    sent = 0
    while now < stop if not frames else sent < frames:
        if next_tx > now:
            time.sleep((next_tx - now) / 1e9)
            now = time.monotonic_ns()
        sock, dst, sport = flows[sent % len(flows)]
        body = Bth(WRITE_MIDDLE, DEST_QP, sent // len(flows) & 0xFFFFFF).pack() + PAYLOAD
        sock.sendto(seal(src, dst, sport, body), (dst, ROCE_PORT))
        sent += 1
        # Section 3.9 pacing: a late loop catches up, but by at most 8 frame times.
        next_tx = max(next_tx, now - MAX_LAG_FRAMES * frame_ns) + frame_ns
        now = time.monotonic_ns()
    wall = (now - start) / 1e9
    return {"frames": sent, "wall_s": wall, "cpu_fraction": (time.process_time() - cpu) / wall}


def sink(seconds: float, frames: int) -> dict[str, float]:
    """Count frames on UDP 4791 for some seconds, or until `frames` have arrived."""
    sock = rx_socket()
    sock.setblocking(False)
    poller = select.poll()
    poller.register(sock, select.POLLIN)
    print("ready", flush=True)
    got = received = first = last = 0
    cpu = 0.0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not (frames and got >= frames):
        if not poller.poll(50):
            continue
        if not got:
            first, cpu = time.monotonic_ns(), time.process_time()
        try:
            while True:
                received += len(sock.recv(2048))
                got += 1
        except BlockingIOError:
            last = time.monotonic_ns()
    busy = max(last - first, 1) / 1e9
    return {
        "frames": got,
        "bytes": received,
        "first_ns": first,
        "last_ns": last,
        "cpu_fraction": (time.process_time() - cpu) / busy if got else 0.0,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="calib")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--owner", required=True, help="uid:gid that gets the output file")
    sub = parser.add_subparsers(dest="mode", required=True)
    b = sub.add_parser("blast")
    b.add_argument("--src", required=True)
    b.add_argument("--dst", required=True, nargs="+")
    b.add_argument("--rate-bps", type=int, required=True, help="total over all dsts, 0: flat out")
    s = sub.add_parser("sink")
    for p in (b, s):
        p.add_argument("--seconds", type=float, default=0)
        p.add_argument("--frames", type=int, default=0)
    args = parser.parse_args(argv)

    if args.mode == "blast":
        result = blast(args.src, args.dst, args.rate_bps, args.seconds, args.frames)
    else:
        result = sink(args.seconds, args.frames)
    args.out.write_text(json.dumps(result) + "\n")
    uid, gid = args.owner.split(":")
    os.chown(args.out, int(uid), int(gid))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

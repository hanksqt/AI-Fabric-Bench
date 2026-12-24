"""Write every port's queue depth to a CSV until standard input closes.

One tc process stays open in batch mode, which costs about a tenth of starting tc per sample.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import subprocess
import sys
import time

CLASSES = {"1:10": "control", "1:20": "data"}


def main() -> int:
    parser = argparse.ArgumentParser(prog="afb.sampler")
    parser.add_argument("--out", required=True)
    parser.add_argument("--owner", required=True, help="uid:gid that gets the output file")
    parser.add_argument("--period-ms", type=float, default=20)
    args = parser.parse_args()
    period = args.period_ms / 1000

    tc = subprocess.Popen(
        ["tc", "-s", "-j", "-batch", "-"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert tc.stdin is not None and tc.stdout is not None
    with open(args.out, "w") as out:
        uid, gid = (int(x) for x in args.owner.split(":"))
        os.chown(args.out, uid, gid)
        out.write("t_ns,dev,class,backlog_bytes,qlen,drops,marked\n")
        due = time.monotonic()
        while True:
            tc.stdin.write("qdisc show\n")
            line = tc.stdout.readline()
            if not line:
                print("tc ended early", file=sys.stderr)
                return 1
            now = time.monotonic_ns()
            for q in json.loads(line):
                name = CLASSES.get(q.get("parent", ""))
                if name:
                    out.write(
                        f"{now},{q['dev']},{name},{q['backlog']},{q['qlen']},"
                        f"{q['drops']},{q.get('marked', 0)}\n"
                    )
            due = max(due + period, time.monotonic())
            if select.select([sys.stdin], [], [], max(due - time.monotonic(), 0))[0]:
                break  # the orchestrator closed our input: the run is over
    tc.stdin.close()
    return tc.wait()


if __name__ == "__main__":
    sys.exit(main())

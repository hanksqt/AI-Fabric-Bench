"""The queue sampler against a stand-in for tc that answers slower than the sampling period."""

import csv
import os
import subprocess
import sys
import time

SLOW_TC = """#!/usr/bin/env python3
import json, sys, time
for line in sys.stdin:
    time.sleep(0.03)
    q = {"parent": "1:20", "dev": "eth1", "backlog": 2164, "qlen": 2, "drops": 0, "marked": 7}
    print(json.dumps([q, {"parent": "1:10", **{k: v for k, v in q.items() if k != "parent"}},
                      {"root": True, "dev": "eth1"}]), flush=True)
"""


def test_a_sample_that_comes_late_does_not_end_the_sampler(tmp_path):
    tc = tmp_path / "tc"
    tc.write_text(SLOW_TC)
    tc.chmod(0o755)
    out = tmp_path / "queues.csv"
    sampler = subprocess.Popen(
        [sys.executable, "-m", "afb.sampler", f"--out={out}", "--period-ms=5"]
        + [f"--owner={os.getuid()}:{os.getgid()}"],
        env=os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}"},
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(0.6)
    _, stderr = sampler.communicate(timeout=10)  # closes its input, which ends it
    assert (sampler.returncode, stderr) == (0, "")
    rows = list(csv.DictReader(out.open()))
    assert len(rows) >= 6 and len(rows) % 2 == 0
    assert {(r["dev"], r["class"], r["backlog_bytes"], r["marked"]) for r in rows} == {
        ("eth1", "data", "2164", "7"),
        ("eth1", "control", "2164", "7"),
    }
    times = [int(r["t_ns"]) for r in rows]
    assert times == sorted(times)

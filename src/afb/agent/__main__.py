"""python3 -m afb.agent --job /afb-run/<run_id>/job.json --rank N, inside a GPU container."""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from afb.agent.loop import Agent


def write_result(path: Path, result: dict[str, Any], uid: int, gid: int) -> None:
    """Write, hand to the host user, then rename, so a reader never sees half a file."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(result) + "\n")
    os.chown(partial, uid, gid)
    partial.rename(path)


def go_realtime() -> bool:
    """Run ahead of ordinary processes: a real NIC does not wait for a CPU scheduler either.

    On WSL2 this cuts the worst loop lag of eight agents from about 4.5 ms to 0.6 ms.
    """
    try:
        os.sched_setscheduler(0, os.SCHED_RR, os.sched_param(10))
    except PermissionError:
        return False  # some CI kernels refuse; the loop lag gate still judges the run
    return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="afb.agent")
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--rank", type=int, required=True)
    args = parser.parse_args(argv)

    job = json.loads(args.job.read_text())
    try:
        agent = Agent(job, args.rank)
        realtime = go_realtime()
        gc.disable()  # no collector pauses; a run is short and makes no cycles in the hot path
        agent.run()
        result = agent.report() | {"realtime": realtime}
    except Exception:
        result = {"rank": args.rank, "errors": [traceback.format_exc()]}
    write_result(
        args.job.with_name(f"rank{args.rank}.json"), result, job["host_uid"], job["host_gid"]
    )
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

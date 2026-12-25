"""python -m afb.checks pN runs one phase, all runs every phase, ci the smoke test of CI."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from afb.checks.report import run_checks


def phases() -> list[str]:
    names = [p.stem for p in Path(__file__).parent.glob("p[0-9]*.py")]
    return sorted(names, key=lambda n: int(n[1:]))


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in [*phases(), "all", "ci"]:
        print(f"usage: python -m afb.checks {{{'|'.join(phases())}|all|ci}}", file=sys.stderr)
        return 64
    wanted = phases() if argv[0] == "all" else argv
    return max(run_checks(p, importlib.import_module(f"afb.checks.{p}").CHECKS) for p in wanted)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

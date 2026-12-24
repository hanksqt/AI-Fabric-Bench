"""The afb command. Each phase adds its subcommands."""

from __future__ import annotations

import argparse

from afb.checks.__main__ import main as checks_main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="afb", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="run the acceptance check of one phase, or all")
    check.add_argument("phase", help="p0, p1, ... or all")
    args = parser.parse_args(argv)
    return checks_main([args.phase])

"""The afb command. Each phase adds its subcommands."""

from __future__ import annotations

import argparse

from afb.checks.__main__ import main as checks_main
from afb.lab import calibrate, gen
from afb.orchestrate import run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="afb", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="run the acceptance check of one phase, or all")
    check.add_argument("phase", help="p0, p1, ... or all")
    generate = sub.add_parser("gen", help="write the lab files from lab/fabric.yaml")
    generate.add_argument("--check", action="store_true", help="only report files that differ")
    sub.add_parser("calibrate", help="find the rate at which the links are the bottleneck")
    one = sub.add_parser("run", help="run one scenario once and print where the results are")
    one.add_argument("scenario")
    one.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    if args.command == "check":
        return checks_main([args.phase])
    if args.command == "calibrate":
        return 0 if calibrate.calibrate()["passed"] else 1
    if args.command == "run":
        print(run.run(run.load_scenario(args.scenario, gen.load_fabric()), args.seed))
        return 0
    if not args.check:
        gen.write(gen.render(gen.load_fabric()))
    stale = gen.stale_files()
    print(f"differs from lab/fabric.yaml: {' '.join(stale)}" if stale else "lab files up to date")
    return 1 if stale else 0

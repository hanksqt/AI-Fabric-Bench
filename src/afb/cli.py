"""The afb command. Each phase adds its subcommands."""

from __future__ import annotations

import argparse

from afb.checks.__main__ import main as checks_main
from afb.lab import calibrate, gen
from afb.orchestrate import run, suite
from afb.report import build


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
    whole = sub.add_parser("bench", help="run every scenario of scenarios/suite.yaml")
    whole.add_argument("--resume", action="store_true", help="skip what this code already ran")
    whole.add_argument("--quick", action="store_true", help="3 seeds, 10 measured iterations")
    sub.add_parser("report", help="write REPORT.md, its pictures and the README table")
    again = sub.add_parser("rerun", help="run the scenario and seed of a stored run once more")
    again.add_argument("run_id")
    args = parser.parse_args(argv)

    if args.command == "check":
        return checks_main([args.phase])
    if args.command == "calibrate":
        return 0 if calibrate.calibrate()["passed"] else 1
    if args.command == "run":
        print(run.run(run.load_scenario(args.scenario, gen.load_fabric()), args.seed))
        return 0
    if args.command == "bench":
        return 1 if suite.bench(resume=args.resume, quick=args.quick) else 0
    if args.command == "report":
        build.write()
        return 0
    if args.command == "rerun":
        old, new = suite.rerun(args.run_id)
        for r in (old, new):
            shown = f"mean JCT ratio {r['kpi']['jct_ratio']:.4f}" if "jct_ratio" in r["kpi"] else ""
            print(f"{r['run_id']} {shown or r['kpi'] or 'invalid: ' + '; '.join(r['reasons'])}")
        return 0 if new["valid"] else 1
    if not args.check:
        gen.write(gen.render(gen.load_fabric()))
    stale = gen.stale_files()
    print(f"differs from lab/fabric.yaml: {' '.join(stale)}" if stale else "lab files up to date")
    return 1 if stale else 0

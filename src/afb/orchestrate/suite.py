"""make bench: every scenario of scenarios/suite.yaml, and where the report finds its runs."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, replace
from statistics import fmean
from typing import Any

import yaml

from afb import ROOT, RUNS
from afb.lab.gen import Fabric, load_fabric
from afb.orchestrate.run import (
    find_run,
    judge,
    kpi_code,
    load_scenario,
    run,
    run_code,
    run_once,
    usable,
)
from afb.sim import whatif

QUICK_SEEDS, QUICK_ITERATIONS = 3, 10

type Record = dict[str, Any]
type Suite = dict[str, dict[str, list[int]]]  # {section: {scenario: seeds}}


def load_suite() -> Suite:
    suite: Suite = yaml.safe_load((ROOT / "scenarios/suite.yaml").read_text())
    return suite


def is_sim(name: str) -> bool:
    return name.startswith("sim-")


def stored(name: str, seed: int, fabric: Fabric) -> Record | None:
    """The run the report uses: today's code on today's lab, or None."""
    if is_sim(name):
        return whatif.find_sim(name, seed)
    folder = find_run(load_scenario(name, fabric), seed, same_code=True)
    return json.loads((folder / "run.json").read_text()) if folder else None


def stored_runs(fabric: Fabric) -> tuple[dict[str, list[Record]], list[str]]:
    """({scenario: its runs}, what is missing) for the whole suite."""
    runs: dict[str, list[Record]] = {}
    missing = []
    for section in load_suite().values():
        for name, seeds in section.items():
            found = {seed: stored(name, seed, fabric) for seed in seeds}
            runs[name] = [r for r in found.values() if r]
            missing += [f"{name} seed {seed}" for seed, r in found.items() if not r]
    return runs, missing


def invalid_runs() -> tuple[list[Record], int]:
    """(rejected runs of today's code, how many older versions of the code had rejected).

    Reruns, live checks and quick runs are not part of the benchmark, so they are not listed.
    """
    fabric, rejected = load_fabric(), []
    for path in sorted(RUNS.glob("*/run.json")):
        record = json.loads(path.read_text())
        if not record.get("valid") and record.get("run_code") == run_code():
            if record["kpi_code"] != kpi_code():  # the gates have changed since
                judge(path.parent)
                record = json.loads(path.read_text())
        if "valid" in record and not usable(record):  # the first runs of all were never judged
            rejected.append(record)
    current = [r for r in rejected if r.get("run_code") == run_code()]
    names = {name for section in load_suite().values() for name in section if not is_sim(name)}
    planned = {name: json.loads(json.dumps(asdict(load_scenario(name, fabric)))) for name in names}
    listed = [
        r
        for r in current
        if r["run_id"].startswith(r["scenario"]["id"])  # others have a prefix, such as rerun-
        and r["scenario"] == planned.get(r["scenario"]["id"])
    ]
    return listed, len(rejected) - len(current)


def bench(resume: bool = True, quick: bool = False, say: Callable[[str], None] = print) -> int:
    """Run the suite. Returns how many runs ended invalid."""
    fabric, bad = load_fabric(), 0
    for section in load_suite().values():
        for name, seeds in section.items():
            if is_sim(name):
                if not quick:  # it replays full lab runs, which a quick bench does not have
                    say(f"{name}: {len(whatif.run_sim(name, fabric))} simulated")
                continue
            scn = load_scenario(name, fabric)
            if quick:
                iterations = min(scn.iterations, QUICK_ITERATIONS)
                scn, seeds = replace(scn, iterations=iterations), seeds[:QUICK_SEEDS]
            ratios = []
            for seed in seeds:
                folder = (find_run(scn, seed, same_code=True) if resume else None) or run(scn, seed)
                record = json.loads((folder / "run.json").read_text())
                if not usable(record):
                    bad += 1
                    say(f"{record['run_id']} is invalid: {'; '.join(record['reasons'][:3])}")
                elif record.get("did_not_finish"):
                    say(f"{record['run_id']} did not finish, senders kept resending")
                elif "jct_ratio" in record["kpi"]:
                    ratios.append(record["kpi"]["jct_ratio"])
            shown = f"mean JCT ratio {fmean(ratios):.3f}" if ratios else "done"
            say(f"{name}: {len(seeds)} seeds, {shown}")
    return bad


def rerun(run_id: str) -> tuple[Record, Record]:
    """(the stored run, the same scenario and seed run again now).

    The new one gets a name of its own, so the report keeps using the run it was made from.
    """
    path = RUNS / run_id / "run.json"
    if not path.exists():
        raise SystemExit(f"runs/{run_id}/run.json does not exist")
    old: Record = json.loads(path.read_text())
    name, fabric = old["scenario"]["id"], load_fabric()
    if is_sim(name):
        raise SystemExit("simulator runs repeat exactly; make bench runs them again if needed")
    folder = run_once(load_scenario(name, fabric), old["seed"], prefix="rerun-")
    new: Record = json.loads((folder / "run.json").read_text())
    return old, new

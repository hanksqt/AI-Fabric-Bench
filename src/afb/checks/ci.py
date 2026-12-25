"""make ci-lab: does a freshly deployed lab behave? Correctness only, on a noisy shared runner."""

from __future__ import annotations

from dataclasses import replace

from afb.checks import p0, p1, p2, p3
from afb.checks.report import Check
from afb.orchestrate.run import load_scenario, run
from afb.orchestrate.validate import load_run

MAX_RATIO = 1.3  # far above any correct ring, far below a broken one


def smoke() -> tuple[bool, str]:
    """A small ring that must finish untouched by loss."""
    p0.initial_rate()  # writes runs/machine.json, which every run copies
    scn = load_scenario("ring-rail", p1.fabric())
    record, _ = load_run(run(replace(scn, bytes=1 << 20, iterations=10, seeds=(1,)), 1))
    if not record["valid"]:
        return False, f"{record['run_id']} is invalid: {'; '.join(record['reasons'][:3])}"
    drops, ratio = sum(record["kpi"]["drops"].values()), record["kpi"]["jct_ratio"]
    return drops == 0 and ratio <= MAX_RATIO, (
        f"ring-rail 1 MiB x 10 iterations complete, {drops} drops, JCT ratio {ratio:.2f} "
        f"(must be <= {MAX_RATIO})"
    )


def only(checks: list[Check], *names: str) -> list[Check]:
    found = dict(checks)
    return [(name, found[name]) for name in names]


CHECKS: list[Check] = [
    *p1.CHECKS,
    *only(p2.CHECKS, "tc.apply", "tc.red"),
    *only(p3.CHECKS, "lab.capture", "tshark.protocol", "tshark.fields", "netsniff.agree"),
    ("ring.smoke", smoke),
]

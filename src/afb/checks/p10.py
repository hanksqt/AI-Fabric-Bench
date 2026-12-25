"""Phase 10: every run is there, and the report says what they measured and what kind each is."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from afb import ROOT, RUNS
from afb.checks.p1 import fabric
from afb.checks.report import Check
from afb.orchestrate.suite import rerun, stored, stored_runs
from afb.report import build, plots

RERUN = ("ring-rail", 1)
LABEL = re.compile(r"\[(REAL|EMULATED|SIMULATED)\]")
# Sections about the setup, not about results.
SETUP = {"Ranks and rails", "Scaling", "Machine and versions", "Read this before quoting a number"}
# Columns that name a run or say what was asked for.
NAMES = {
    *("Scenario", "Seeds", "Seed", "Run", "Repeats", "Profile", "Kmin", "Senders", "DCQCN", "PFC"),
    *("Lab scenario", "Watched for, s"),
    *("Test", "Passed"),
}


def unlabelled(report: str) -> list[str]:
    """Every result in REPORT.md without [REAL], [EMULATED] or [SIMULATED]."""
    bad = []
    for section in report.split("\n## ")[1:]:
        name, _, body = section.partition("\n")
        if name in SETUP:
            continue
        for block in body.split("\n\n"):
            lines = block.strip().splitlines()
            if lines and lines[0].startswith("|"):
                rows = [[c.strip() for c in line.strip("|").split("|")] for line in lines]
                for head, *cells in zip(*rows[:1], *rows[2:], strict=True):
                    fine = head in NAMES or LABEL.search(head)
                    if not fine and any(re.search(r"\d", c) and not LABEL.search(c) for c in cells):
                        bad.append(f"{name}: column {head}")
            else:  # a decimal number in a sentence is a result
                text = " ".join(
                    re.sub(r"`[^`]*`|\]\([^)]*\)|Section [\d.]+", "", line) for line in lines
                )
                for item in re.split(r"(?:^|\s)- ", text):
                    if re.search(r"\d\.\d", item) and not LABEL.search(item):
                        bad.append(f"{name}: {item.strip()}")
    return bad


def complete() -> tuple[bool, str]:
    runs, missing = stored_runs(fabric())
    n = sum(map(len, runs.values()))
    detail = f"{n}/{n + len(missing)} scenario and seed pairs in suite.yaml have a valid run"
    if endless := sum(bool(r.get("did_not_finish")) for group in runs.values() for r in group):
        detail += f", {endless} of them did not finish because the incast collapsed"
    return not missing, "; missing ".join([detail, *missing[:3]])


def labels() -> tuple[bool, str]:
    text = build.REPORT.read_text()
    bad, n = unlabelled(text), len(LABEL.findall(text))
    if bad:
        return False, f"{len(bad)} without a label: {'; '.join(bad[:3])}"
    return n > 0, f"every KPI in REPORT.md carries [REAL], [EMULATED] or [SIMULATED] ({n} labels)"


def run_ids() -> tuple[bool, str]:
    ids = set(re.findall(r"`([a-z][\w-]*-s\d+-\d{8}T\d{6})`", build.REPORT.read_text()))
    good = 0
    for run_id in ids:
        path = RUNS / run_id / "run.json"
        good += path.exists() and json.loads(path.read_text())["run_id"] == run_id
    return good == len(ids) > 0, (
        f"{good}/{len(ids)} run ids in REPORT.md resolve to runs/<id>/run.json"
    )


def fresh() -> tuple[bool, str]:
    text = build.build()
    old = [] if text == build.REPORT.read_text() else ["REPORT.md"]
    if build.with_headline(build.README.read_text(), text) != build.README.read_text():
        old.append("README.md")
    with TemporaryDirectory() as tmp, patch.object(plots, "FOLDER", Path(tmp)):
        plots.draw(stored_runs(fabric())[0])
        for new in sorted(Path(tmp).iterdir()):
            kept = ROOT / "docs/img" / new.name
            if not kept.exists() or kept.read_bytes() != new.read_bytes():
                old.append(f"docs/img/{new.name}")
    if old:
        return False, f"run make report, these are out of date: {' '.join(old)}"
    return True, "regenerating REPORT.md from runs/ changes nothing (pictures and README neither)"


def again() -> tuple[bool, str]:
    record = stored(*RERUN, fabric())
    if record is None:
        return False, "ring-rail seed 1 has no stored run"
    old, new = rerun(record["run_id"])
    if not new["valid"]:
        return False, f"{new['run_id']} is invalid: {'; '.join(new['reasons'][:2])}"
    a, b = new["kpi"]["jct_ratio"], old["kpi"]["jct_ratio"]
    return abs(a / b - 1) <= 0.03, (
        f"ring-rail seed 1 rerun mean ratio {a:.3f} vs {b:.3f} (within 3%)"
    )


def readme() -> tuple[bool, str]:
    text = build.README.read_text()
    wanted = {
        "the topology": all(name in text for name in ("spine4", "leaf1", "gpu31")),
        "the label table": all(f"[{x}]" in text for x in ("REAL", "EMULATED", "SIMULATED")),
        "the limits section": "## Limits" in text,
    }
    absent = [what for what, there in wanted.items() if not there]
    if absent:
        return False, f"README.md lacks {' and '.join(absent)}"
    return True, "README.md contains the topology, the label table and the limits section"


def ci() -> tuple[bool, str]:
    query = ["gh", "run", "list", "--workflow", "ci.yml", "--branch", "main", "--limit", "1"]
    out = subprocess.run(
        [*query, "--json", "conclusion,headSha,status"], capture_output=True, text=True, cwd=ROOT
    )
    if out.returncode != 0 or not (found := json.loads(out.stdout)):
        return False, f"no CI run found: {out.stderr.strip()}"
    last = found[0]
    result = last["conclusion"] or last["status"]
    return result == "success", f"latest main run {result} at {last['headSha'][:7]}"


CHECKS: list[Check] = [
    ("suite.complete", complete),
    ("report.labels", labels),
    ("report.runids", run_ids),
    ("report.fresh", fresh),
    ("rerun", again),
    ("readme", readme),
    ("ci", ci),
]

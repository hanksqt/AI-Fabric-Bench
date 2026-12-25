"""The report on a made-up suite: complete, labelled, repeatable, and never quiet about gaps."""

import json
import random
from dataclasses import asdict

import pytest

from afb.checks.p10 import complete, unlabelled
from afb.lab.gen import load_fabric
from afb.orchestrate import run as lab_runs
from afb.orchestrate import suite
from afb.report import build, plots
from afb.sim import whatif

FABRIC = load_fabric()
RATE = 100_000_000
PORTS = [f"{k.leaf} {k.leaf_if}" for k in FABRIC.fabric_links] + ["leaf0 eth5"]


def lab_kpi(scn, rng):
    if scn.collective == "converge":
        return {"convergence_s": 1.5, "ce_to_rate_cut_median_ns": 200_000}
    ratio = 1 + rng.random()
    times = [ratio * rng.uniform(0.99, 1.01) for _ in range(scn.iterations)]
    links = {"mmr": 2.0, "jfi": 0.5, "planned_mmr": 2.0}
    return {
        "jct_s": times,
        "jct": {"mean": ratio, "p50": ratio, "p95": ratio, "p99": ratio},
        "roofline_s": 1.0 - scn.compute_ms / 1000,
        "jct_ratio": ratio,
        "comm_ratio": ratio,
        "warmup_comm_ratios": [2.0, 1.5],
        "busbw_bps": 9e7,
        "busbw_over_line": 0.9,
        "busbw_over_b_eff": 0.95,
        "fluid_ratio": ratio * rng.uniform(0.98, 1.02),
        "uplinks": {"leaf0": {**links, "planned_mmr": None, "mmr": None}, "leaf1": links},
        "drops": {"leaf0 eth5": 12},
        "lost_data": 11,
        "ecn_marks": {"leaf0 eth5": 520},
        "ce_seen": 520,
        "agents": dict.fromkeys(
            ("tx_packets", "retx_packets", "naks_rx", "rto_events", "cnps_sent"), 3000
        ),
        "queues": dict.fromkeys(PORTS, {"p99": 90_000.0, "peak": 100_000}),
        "busiest_queue": {
            "port": "leaf0 eth5",
            "cdf_bytes": sorted(rng.random() * 1e6 for _ in range(101)),
        },
        "delay_us": {"p50": 900, "p99": 4000},
        "delay_cdf_us": sorted(rng.random() * 80_000 for _ in range(101)),
        "ce_to_rate_cut_median_ns": 200_000,
        "ooo_per_s": 120.0,
    }


COLLAPSED = ("incast4-nocc", "incast7-nocc", "sim-xval-incast4-nocc")


def cut_off(kpi):
    """The KPIs of a run that hit its time limit: no times, only a lower bound."""
    gone = ("jct_s", "jct", "jct_ratio", "comm_ratio", "warmup_comm_ratios")
    kpi = {k: v for k, v in kpi.items() if k not in gone}
    return kpi | {"iterations_done": 2, "jct_ratio_above": 47.2, "comm_ratio_above": 53.1}


def sim_kpi(name, rng):
    if name == "sim-victim":
        one = {"victim_share": 0.2, "incast_share": 1.0, "drops": 0, "pause_frames": 9}
        return dict.fromkeys(("nodcqcn-pfc", "nodcqcn-lossy", "tuned-pfc", "tuned-lossy"), one)
    shared = {"drops": 0, "paused_share": 0.5}
    if name.startswith("sim-star"):
        n = int(name.rsplit("-", 1)[1])
        return shared | {"senders": n, "pause_per_s": 160_000 / n, "goodput_share": 1.0}
    return shared | {"jct_ratio": 1 + rng.random(), "pause_frames": 500}


@pytest.fixture
def runs(tmp_path, monkeypatch):
    """A runs folder with every run of the suite, made up."""
    rng = random.Random(1)
    for module in (lab_runs, suite, whatif):
        monkeypatch.setattr(module, "RUNS", tmp_path)
    monkeypatch.setattr(lab_runs, "current_rate", lambda: RATE)
    code = {
        "lab_code": lab_runs.lab_code(),
        "run_code": lab_runs.run_code(),
        "kpi_code": lab_runs.kpi_code(),
        "git_commit": "0123456789abcdef",
        "machine": dict.fromkeys(
            "cpu_model cpus mem_gib os kernel docker containerlab python uv gcc tshark".split(), "x"
        ),
        "calibration": {
            "finished_at": "2026-12-24T13:57:45",
            "tests": {"accuracy": [True, "99.9% delivered"]},
        },
        "images": ["base digest"],
        "rate_bps": RATE,
    }
    for section in suite.load_suite().values():
        for name, seeds in section.items():
            for seed in seeds:
                record = {"run_id": f"{name}-s{seed}-20270101T000000", "seed": seed}
                record |= {"valid": True, "reasons": []}
                if suite.is_sim(name):
                    record |= {"kpi": sim_kpi(name, rng), "sim_code": whatif.sim_code()}
                    record |= {"input_sha256": "0", "git_commit": "0123456789abcdef"}
                    record["scenario"] = {"id": name}
                    if twin := whatif.settings(name).get("replay"):
                        record["lab_run"] = f"{twin}-s{seed}-20270101T000000"
                else:
                    scn = lab_runs.load_scenario(name, FABRIC)
                    record |= code | {"scenario": asdict(scn), "kpi": lab_kpi(scn, rng)}
                    crossing = [(1, 2), (3, 4), (5, 6), (7, 0)]
                    record["sports"] = [[a, b, 0, 50_000 + a] for a, b in crossing]
                    record["probe_map"] = [
                        [a, b, 50_000 + a, f"spine{1 + a // 4}"] for a, b in crossing
                    ]
                if name in COLLAPSED:
                    record["kpi"] = cut_off(record["kpi"])
                    if not suite.is_sim(name):
                        reasons = ["rank 0: timed out: 204 sends and 208 receives open"]
                        record |= {"valid": False, "did_not_finish": True, "reasons": reasons}
                put(tmp_path, record)
    return tmp_path


def put(folder, record):
    path = folder / record["run_id"] / "run.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record))
    return path


def test_the_suite_has_every_scenario_file_with_its_own_seeds():
    listed = {name: seeds for part in suite.load_suite().values() for name, seeds in part.items()}
    files = {f.stem for f in (suite.ROOT / "scenarios").glob("*.yaml")} - {"suite"}
    assert listed.keys() == files
    for name, seeds in listed.items():
        own = (
            whatif.settings(name)["seeds"]
            if suite.is_sim(name)
            else lab_runs.load_scenario(name, FABRIC).seeds
        )
        assert seeds == list(own), name


def test_the_report_is_complete_labelled_and_the_same_every_time(runs):
    text = build.build()
    assert text == build.build()
    ids = [p.name for p in runs.iterdir()]
    assert all(f"`{i}`" in text for i in ids)
    assert unlabelled(text) == []


def test_the_check_does_not_call_a_run_without_an_end_valid(runs):
    ok, detail = complete()
    assert ok and "262/262" in detail and "6 of them did not finish" in detail


def test_a_scenario_that_only_counts_marks_has_no_ratio_in_the_report(runs):
    text = build.build()
    assert rows(text, "dcqcn-check-2to1 | 1") == []
    (line,) = rows(text, "`dcqcn-check-2to1-s1-20270101T000000`")
    assert "accounting only" in line and not any(ch == "." for ch in line)
    assert "marked 520 packets [REAL] and the receiver counted 520 [EMULATED]" in text


def test_a_missing_run_is_an_error_and_not_a_smaller_table(runs):
    (runs / "ecmp-worst-s2-20270101T000000/run.json").unlink()
    with pytest.raises(SystemExit, match=r"1 runs missing .*ecmp-worst seed 2"):
        build.build()


def test_an_invalid_run_is_listed_with_its_reason_and_not_counted(runs):
    path = runs / "ring-rail-s1-20270101T000000/run.json"
    record = json.loads(path.read_text())
    record |= {"valid": False, "reasons": ["rank 7 loop lag 6.3 ms"], "kpi": {}}
    put(runs, record | {"run_id": "ring-rail-s1-20270102T000000"})
    text = build.build()
    assert "- `ring-rail-s1-20270102T000000`: rank 7 loop lag 6.3 ms [REAL]" in text
    assert unlabelled(text) == []
    assert "ring-rail-s1-20270101T000000" in text


@pytest.mark.parametrize("made_by", ["make rerun", "make check-p5", "make bench-quick"])
def test_a_rejected_run_that_is_not_from_the_benchmark_does_not_change_the_report(runs, made_by):
    before = build.build()
    path = runs / "ring-rail-s1-20270101T000000/run.json"
    record = json.loads(path.read_text()) | {"valid": False, "reasons": ["late"], "kpi": {}}
    prefix = {"make rerun": "rerun-", "make check-p5": "check-"}.get(made_by, "")
    if made_by == "make bench-quick":
        record["scenario"]["iterations"] = 10
    put(runs, record | {"run_id": f"{prefix}ring-rail-s1-20270102T000000"})
    assert build.build() == before


def test_every_kind_of_reason_is_told_once_and_in_one_line():
    crash = "Traceback (most recent call last):\n  File x\nOSError: Address already in use\n"
    reasons = [f"rank {r}: timed out: {39 + r} sends open" for r in range(8)]
    reasons += [f"rank 1: {crash}", f"rank 2: {crash}", "gpu01 SndbufErrors rose by 73273"]
    assert build.in_short(reasons) == (
        "rank 0: timed out: 39 sends open (and 7 like it); "
        "rank 1: OSError: Address already in use (and 1 like it); "
        "gpu01 SndbufErrors rose by 73273"
    )


def test_a_rejected_run_is_judged_again_by_the_gates_of_today(runs, monkeypatch):
    path = runs / "ring-rail-s1-20270101T000000/run.json"
    old = json.loads(path.read_text()) | {"run_id": "ring-rail-s1-20260601T000000"}
    put(runs, old | {"valid": False, "reasons": ["a rule of old"], "kpi_code": "older"})
    monkeypatch.setattr(suite, "judge", lambda folder: put(runs, old))
    assert suite.invalid_runs() == ([], 0)


def test_a_run_from_before_the_gates_was_never_rejected(runs):
    path = runs / "ring-rail-s1-20270101T000000/run.json"
    record = json.loads(path.read_text())
    for field in ("valid", "reasons", "run_code"):
        del record[field]
    put(runs, record | {"run_id": "ring-rail-s1-20260101T000000"})
    assert suite.invalid_runs() == ([], 0)
    assert "Earlier versions of the code produced 0" in build.build()


def rows(text, start):
    return [line for line in text.splitlines() if line.startswith(f"| {start} |")]


def test_a_run_that_did_not_finish_is_a_result_with_a_lower_bound(runs):
    text = build.build()
    invalid = text.split("## Invalid runs")[1].split("\n## ")[0]
    assert "incast4-nocc" not in invalid and "produced none" in invalid
    (headline,) = rows(text, "Incast 4:1, no congestion control")
    assert "did not finish, above 47 [EMULATED]" in headline
    (spread,) = rows(text, "incast4-nocc | 1 to 3")
    assert "above 47" in spread and spread.count("did not finish") >= 1
    (every,) = rows(text, "`incast4-nocc-s1-20270101T000000`")
    assert "above 47" in every
    replays = [line for line in rows(text, "incast4-nocc | 1") if "above" in line]
    assert len(replays) == 1 and "neither finished" in replays[0]


def test_one_seed_without_an_end_makes_the_mean_a_lower_bound(runs):
    path = runs / "incast2-nocc-s2-20270101T000000/run.json"
    record = json.loads(path.read_text())
    record |= {"valid": False, "did_not_finish": True, "kpi": cut_off(record["kpi"])}
    path.write_text(json.dumps(record))
    (spread,) = rows(build.build(), "incast2-nocc | 1 to 3")
    assert "above 1" in spread and "1 of 3 did not finish" in spread


def incasts(paper, first, lost):
    def one(ratio, first=1.1, lost=0):
        kpi = {"jct_ratio": ratio, "warmup_comm_ratios": [first], "lost_data": lost}
        return [{"kpi": kpi | {"agents": {"tx_packets": 450_811}}}]

    names = ("incast4-paper", "incast4-paper-8m", "incast2-tuned", "incast4-tuned")
    return dict(
        zip(names, (one(paper, first), one(1.08), one(1.08), one(1.09, lost=lost)), strict=True)
    )


def test_targets_of_the_plan_that_were_missed_are_said_in_words():
    text = " ".join(build.surprises(incasts(paper=1.09, first=3.59, lost=7)))
    assert "did not over-react here" in text
    assert "1.09 [EMULATED]" in text and "3.59 [EMULATED]" in text
    assert "At 4:1 they lost 7 of 450811 data packets in 1 runs [EMULATED]" in text
    assert "At 2:1" not in text and "Without an end" not in text


def test_targets_that_were_met_need_no_words():
    assert build.surprises(incasts(paper=3.1, first=3.5, lost=0)) == []


def test_runs_by_older_code_do_not_count(runs):
    path = runs / "ring-rail-s1-20270101T000000/run.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"run_code": "older"}))
    with pytest.raises(SystemExit, match="ring-rail seed 1"):
        build.build()


def test_a_number_without_a_label_is_found():
    table = "| Scenario | JCT ratio |\n| --- | --- |\n| ring | 1.02 |\n"
    head = "# x\n\n## Baseline\n\n"
    assert unlabelled(head + table) == ["Baseline: column JCT ratio"]
    predicted = table.replace("JCT ratio", "Predicted ratio")
    assert unlabelled(head + predicted) == ["Baseline: column Predicted ratio"]
    assert unlabelled(head + table.replace("JCT ratio", "JCT ratio [EMULATED]")) == []
    assert unlabelled(head + "The mean ratio is 1.02 here.\n") == [
        "Baseline: The mean ratio is 1.02 here."
    ]


def test_the_readme_gets_the_headline_table_between_its_marks(runs):
    start, end = build.MARKS
    text = build.build()
    readme = build.with_headline(f"# Title\n{start}\nold\n{end}\nrest\n", text)
    assert "old" not in readme and readme.endswith(f"{end}\nrest\n")
    assert readme.count("| Ring along the rails") == 1
    with pytest.raises(ValueError, match="headline"):
        build.with_headline("# no marks", text)


def test_the_pictures_are_the_same_bytes_every_time(runs, tmp_path, monkeypatch):
    monkeypatch.setattr(plots, "FOLDER", tmp_path / "img")
    found, missing = suite.stored_runs(FABRIC)
    assert not missing
    plots.draw(found)
    first = {p.name: p.read_bytes() for p in (tmp_path / "img").iterdir()}
    plots.draw(found)
    assert {p.name: p.read_bytes() for p in (tmp_path / "img").iterdir()} == first
    assert len(first) == len(plots.PICTURES) == 7

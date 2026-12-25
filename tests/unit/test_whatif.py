"""Simulator scenarios leave run.json files that are reused only for the same input."""

import shutil
import subprocess
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from afb import ROOT
from afb.lab.gen import load_fabric
from afb.sim import parse, whatif

FABRIC = load_fabric()
SIMS = sorted(f.stem for f in (ROOT / "scenarios").glob("sim-*.yaml"))

needs_gcc = pytest.mark.skipif(shutil.which("gcc") is None, reason="no C compiler")


@pytest.fixture
def simulator(tmp_path, monkeypatch):
    """A freshly built binary, an empty runs folder and a lab that is never asked to run."""
    binary = tmp_path / "afbsim"
    sources = sorted((ROOT / "sim/src").glob("*.c"))
    subprocess.run(["gcc", "-std=c11", "-O1", "-o", binary, *sources, "-lm"], check=True)
    monkeypatch.setattr(parse, "BINARY", binary)
    monkeypatch.setattr(whatif, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(whatif, "current_rate", lambda: 100_000_000)
    monkeypatch.setattr(whatif, "latency_ps", lambda: 200_000_000)
    monkeypatch.setattr(whatif, "jitter_ps", lambda: 500_000_000)
    lab_run = {
        "run_id": "incast-of-the-lab",
        "sports": [[r, 0, 0, 50000] for r in range(1, 8)],
        "probe_map": [[r, 0, 50000, f"spine{r // 2 + 1}"] for r in (1, 3, 5, 7)],
        "kpi": {"jct_ratio": 1.0},
    }
    monkeypatch.setattr(whatif, "lab", lambda *_: dict.fromkeys(range(1, 21), lab_run))


def test_latency_and_jitter_are_medians_over_the_lab_runs(monkeypatch):
    def lab(name):
        cuts = (400_000, None) if name == "dcqcn-check-2to1" else (600_000, 500_000)
        return {
            i: {"kpi": {"ce_to_rate_cut_median_ns": cut, "delay_us": {"p50": 480, "p99": p99}}}
            for i, (cut, p99) in enumerate(zip(cuts, (1170, 1190), strict=True))
        }

    monkeypatch.setattr(whatif, "lab", lab)
    for measured in (whatif.latency_ps, whatif.jitter_ps):
        measured.cache_clear()
    # 400 us once, and 500 and 600 us from each of the six incasts
    assert whatif.latency_ps() == 500_000_000
    assert whatif.jitter_ps() == 700_000_000
    for measured in (whatif.latency_ps, whatif.jitter_ps):
        measured.cache_clear()


def test_lab_runs_that_did_not_finish_come_with_their_time_limit(tmp_path, monkeypatch):
    records = {
        1: {"run_id": "good", "valid": True, "did_not_finish": False},
        2: {"run_id": "cut", "valid": False, "did_not_finish": True},
        3: {"run_id": "bad", "valid": False, "did_not_finish": False},
    }
    (tmp_path / "cut").mkdir()
    (tmp_path / "cut/job.json").write_text(
        '{"t_start_ns": 1000000000, "deadline_ns": 164500000000}'
    )
    monkeypatch.setattr(whatif, "RUNS", tmp_path)
    monkeypatch.setattr(whatif, "ensure", lambda _: records)
    whatif.lab.cache_clear()
    runs = whatif.lab("incast4-nocc")
    whatif.lab.cache_clear()
    assert sorted(runs) == [1, 2]
    assert runs[2]["time_limit_s"] == 163.5 and "time_limit_s" not in runs[1]


def test_the_scenario_files_are_those_of_the_catalogue():
    pfc = [f"sim-pfc-incast{n}-{p}" for n in (2, 4, 7) for p in ("nodcqcn", "paper", "tuned")]
    star = [f"sim-star-{n}" for n in (2, 4, 8, 16, 32, 64)]
    checked = ["ecmp-random-q1", "incast4-nocc", "incast4-paper", "incast4-tuned"]
    assert sorted([*pfc, *star, "sim-victim", *(f"sim-xval-{x}" for x in checked)]) == SIMS
    assert {whatif.settings(name)["kind"] for name in SIMS} == set(whatif.KINDS)


@needs_gcc
def test_two_senders_at_40_gbps_are_each_paused_half_of_the_time(simulator):
    record = whatif.run_sim("sim-star-2", FABRIC)[1]
    kpi = record["kpi"]
    assert kpi["paused_share"] == pytest.approx(0.5, abs=0.03)
    assert kpi["goodput_share"] == pytest.approx(1.0, abs=0.01)
    assert kpi["drops"] == 0 and kpi["pause_per_s"] > 0
    assert set(record["kpi_labels"].values()) == {"[SIMULATED]"}
    assert record["kpi_labels"].keys() == kpi.keys()


@needs_gcc
def test_a_run_is_reused_until_its_input_changes(simulator, monkeypatch):
    first = whatif.run_sim("sim-star-2", FABRIC)[1]
    assert whatif.run_sim("sim-star-2", FABRIC)[1] == first
    old = whatif.settings("sim-star-2")
    monkeypatch.setattr(whatif, "settings", lambda _: {**old, "xoff": 30000})
    monkeypatch.setattr(whatif, "datetime", Later)
    assert whatif.run_sim("sim-star-2", FABRIC)[1]["run_id"] != first["run_id"]


class Later:
    @staticmethod
    def now():
        return datetime.now() + timedelta(seconds=5)


@needs_gcc
def test_pfc_makes_an_incast_lossless_and_names_the_lab_run_it_repeats(simulator, monkeypatch):
    scn = whatif.load_scenario("incast7-nocc", FABRIC)
    short = replace(scn, warmup=1, iterations=2, bytes=512 * 1024)
    monkeypatch.setattr(whatif, "load_scenario", lambda *_: short)
    with_pfc = whatif.replay("sim-pfc-incast7-nodcqcn", 1, FABRIC)
    assert with_pfc["lab_run"] == "incast-of-the-lab"
    assert with_pfc["kpi"]["drops"] == 0 and with_pfc["kpi"]["pause_frames"] > 0
    assert with_pfc["kpi"]["jct_ratio"] == pytest.approx(1.0, abs=0.02)
    without = whatif.replay("sim-xval-incast4-nocc", 1, FABRIC)
    assert without["kpi"]["drops"] > 0 and without["kpi"]["pause_frames"] == 0


@needs_gcc
def test_a_lab_run_that_did_not_finish_is_cut_off_at_the_same_time(simulator, monkeypatch):
    cut = {
        "run_id": "collapsed",
        "did_not_finish": True,
        "time_limit_s": 20.0,
        "sports": [[3, 0, 0, 50000], [5, 0, 0, 50000]],
        "probe_map": [[3, 0, 50000, "spine1"], [5, 0, 50000, "spine1"]],
        "kpi": {},
    }
    monkeypatch.setattr(whatif, "lab", lambda *_: {1: cut})
    kpi = whatif.replay("sim-xval-incast4-nocc", 1, FABRIC)["kpi"]
    # 4 x 2 MiB take 0.7 s, so 20 s are enough for 25 iterations with the compute time.
    assert kpi["iterations_done"] <= 1 and kpi["jct_ratio_above"] >= 20.0 / 2 / 0.81
    assert "jct_ratio" not in kpi and kpi["drops"] > 100_000
    # With PFC nothing is lost, so the same incast ends well before that.
    assert whatif.replay("sim-pfc-incast4-nodcqcn", 1, FABRIC)["kpi"]["jct_ratio"] < 1.05


@needs_gcc
def test_a_paused_uplink_holds_back_a_flow_to_somebody_else(simulator):
    kpi = whatif.run_sim("sim-victim", FABRIC)[1]["kpi"]
    assert kpi["nodcqcn-pfc"]["drops"] == 0 and kpi["nodcqcn-pfc"]["pause_frames"] > 0
    assert kpi["nodcqcn-lossy"]["drops"] > 0 and kpi["nodcqcn-lossy"]["pause_frames"] == 0
    # gpu01 and gpu11 share the way up, so 50% would be fair
    assert kpi["nodcqcn-pfc"]["victim_share"] < 0.4


def test_the_simulator_must_be_built_from_the_current_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(parse, "BINARY", tmp_path / "missing")
    with pytest.raises(RuntimeError, match="make sim"):
        parse.simulate(tmp_path / "in.txt", "")

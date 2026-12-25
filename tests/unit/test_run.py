"""The job runner: job files out, results in, and no result ever taken from an older run."""

import json
import subprocess
import sys
from dataclasses import asdict

import pytest

from afb.checks import p5
from afb.collectives.schedule import Transfer
from afb.dcqcn import profiles
from afb.lab.gen import load_fabric
from afb.orchestrate import run

RATE = 100_000_000


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "RUNS", tmp_path)
    fabric = load_fabric()
    transfers = [Transfer(0, 0, 2, 4096)]
    qps = run.qp_table(fabric, transfers, RATE, lambda s, d, q: 50_000)
    return fabric, run.make_job("job", transfers, qps, RATE, limit_s=1)


def agent_that(code):
    """Stands in for docker exec: a local process running this code."""

    def start(node, module, *argv):
        cmd = [sys.executable, "-c", code]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    return start


def test_a_dead_agent_is_an_error_even_if_an_older_run_left_a_result(job, tmp_path, monkeypatch):
    fabric, body = job
    (tmp_path / "job").mkdir()
    for rank in (0, 2):
        (tmp_path / "job" / f"rank{rank}.json").write_text(json.dumps({"rank": rank, "errors": []}))
    monkeypatch.setattr(run, "start_module", agent_that("import sys; sys.exit('killed')"))
    results = run.execute(fabric, body)
    assert {r: x["errors"] for r, x in results.items()} == {
        0: ["no result file: killed"],
        2: ["no result file: killed"],
    }


def test_nvlink_is_used_inside_a_server_and_the_fabric_between_servers():
    fabric = load_fabric()
    transfers = [Transfer(0, 0, 1, 4096), Transfer(1, 0, 2, 4096)]
    near, far = run.qp_table(fabric, transfers, RATE, lambda s, d, q: 50_000 + d)
    assert (near["src_ip"], near["dst_ip"], near["line_bps"]) == ("10.3.0.0", "10.3.0.1", 2 * RATE)
    assert (far["src_ip"], far["dst_ip"], far["line_bps"]) == ("10.2.0.1", "10.2.0.3", RATE)
    assert (far["qpn"], far["peer_qpn"], far["sport"]) == (0x100200, 0x102000, 50_002)


def test_the_retransmission_timeout_scales_with_the_link_rate():
    assert (
        profiles.scale_time(profiles.RTO_REFERENCE_NS, 100_000_000) == 100_000_000
    )  # spec 3.9: 100 ms


def test_the_timeout_outlasts_a_full_queue_and_is_the_specs_100_ms_elsewhere():
    deep = run.load_scenario("ecmp-worst", load_fabric())
    assert run.rto_ns(deep, RATE) == 480_000_000
    for name in ("ring-rail", "converge-tuned", "dcqcn-check-2to1"):
        assert run.rto_ns(run.load_scenario(name, load_fabric()), RATE) == 100_000_000


def test_every_scenario_file_loads_under_its_own_name():
    files = sorted((run.ROOT / "scenarios").glob("*.yaml"))
    assert {"dcqcn-check-2to1", "converge-paper", "converge-tuned"} <= {f.stem for f in files}
    for f in files:
        if f.stem != "suite" and not f.stem.startswith("sim-"):  # those are for the simulator
            assert run.load_scenario(f.stem, load_fabric()).id == f.stem


def test_the_dcqcn_check_scenario_is_the_one_in_the_spec():
    scn = run.load_scenario("dcqcn-check-2to1", load_fabric())
    assert (scn.senders, scn.target, scn.bytes) == ((2, 3), 0, 4 << 20)
    assert (scn.warmup, scn.iterations, scn.seeds, scn.cc_profile) == (0, 10, (1,), "paper")


def test_a_misspelled_scenario_field_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "ROOT", tmp_path)
    (tmp_path / "scenarios").mkdir()
    (tmp_path / "scenarios/x.yaml").write_text("collective: incast\nsize: 4\n")
    with pytest.raises(ValueError, match=r"x.yaml: unknown field size"):
        run.load_scenario("x", load_fabric())


def test_a_repeated_run_keeps_its_prefix_and_a_check_stays_out_of_the_report(tmp_path, monkeypatch):
    tried = []

    def once(scn, seed, prefix=""):
        folder = tmp_path / f"{prefix}{scn.id}-s{seed}-2027010{len(tried)}T000000"
        folder.mkdir()
        tried.append(folder.name)
        verdict = {"valid": len(tried) > 1, "reasons": ["loop lag"]}
        (folder / "run.json").write_text(json.dumps(verdict))
        return folder

    monkeypatch.setattr(run, "RUNS", tmp_path)
    monkeypatch.setattr(run, "run_once", once)
    monkeypatch.setattr(run, "load_run", lambda f: (json.loads((f / "run.json").read_text()), {}))
    monkeypatch.setattr(p5, "require_nodes", lambda nodes: None)
    monkeypatch.setattr(p5, "load_run", run.load_run)
    p5.one_run("dcqcn-check-2to1", 1)
    assert [name.split("-s1-")[0] for name in tried] == ["check-dcqcn-check-2to1"] * 2
    assert run.find_run(run.load_scenario("dcqcn-check-2to1", load_fabric()), 1) is None


def test_an_interrupted_run_stops_its_agents(job, monkeypatch):
    fabric, work = job
    stopped = []

    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(run, "start_module", agent_that("pass"))
    monkeypatch.setattr(run, "_read_result", interrupt)
    monkeypatch.setattr(run, "stop_agent", lambda node, run_id: stopped.append((node, run_id)))
    with pytest.raises(KeyboardInterrupt):
        run.execute(fabric, work)
    assert stopped == [("gpu00", "job"), ("gpu10", "job")]


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """A runs/ folder and a way to put a finished run into it."""
    monkeypatch.setattr(run, "RUNS", tmp_path)
    monkeypatch.setattr(run, "current_rate", lambda: RATE)
    scn = run.load_scenario("ring-rail", load_fabric())

    def store(stamp, **change):
        record = {
            "scenario": json.loads(json.dumps(asdict(scn))),
            "rate_bps": RATE,
            "valid": True,
            "lab_code": run.lab_code(),
            "run_code": run.run_code(),
            "kpi_code": run.kpi_code(),
        }
        folder = tmp_path / f"ring-rail-s1-{stamp}"
        folder.mkdir()
        (folder / "run.json").write_text(json.dumps(record | change))
        return folder

    return scn, store


def test_the_newest_matching_run_is_reused(stored):
    scn, store = stored
    store("20261224T100000")
    newest = store("20261224T110000")
    assert run.find_run(scn, 1) == newest
    assert run.find_run(scn, 2) is None


@pytest.mark.parametrize(
    "change",
    [{"lab_code": "older lab"}, {"valid": False}, {"rate_bps": RATE // 2}, {"scenario": {}}],
)
def test_a_run_from_another_lab_rate_or_scenario_is_never_reused(stored, change):
    scn, store = stored
    store("20261224T100000", **change)
    assert run.find_run(scn, 1) is None


def test_a_run_that_collapsed_is_a_result_and_not_repeated(stored):
    scn, store = stored
    folder = store("20261224T100000", valid=False, did_not_finish=True)
    assert run.find_run(scn, 1) == folder


def test_a_stored_run_is_judged_by_todays_gates_before_it_is_used(stored, monkeypatch):
    scn, store = stored
    folder = store("20261224T100000", valid=False, kpi_code="older gates")

    def judge(folder):
        record = json.loads((folder / "run.json").read_text())
        (folder / "run.json").write_text(json.dumps(record | {"did_not_finish": True}))

    monkeypatch.setattr(run, "judge", judge)
    assert run.find_run(scn, 1) == folder


def test_a_run_from_earlier_agent_code_is_only_reused_when_allowed(stored):
    scn, store = stored
    old = store("20261224T100000", run_code="older agent")
    assert run.find_run(scn, 1) == old
    assert run.find_run(scn, 1, same_code=True) is None


def test_an_agent_that_died_without_a_result_is_on_record_for_the_validity_gates(tmp_path):
    result = run._read_result(tmp_path, 6, "Killed")
    assert result == {"rank": 6, "errors": ["no result file: Killed"]}
    assert json.loads((tmp_path / "rank6.json").read_text()) == result

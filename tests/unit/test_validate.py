"""One spoiled counter must be enough to reject a run."""

import json

import pytest

from afb.orchestrate.validate import validate


def port(drops=0):
    return {name: {"drops": drops, "bytes": 0} for name in ("control", "data")}


def counters():
    return {
        "queues": {"leaf0": {"eth5": port()}, "gpu00": {"eth1": port(), "eth2": port()}},
        "udp": {"gpu00": {"RcvbufErrors": 3, "SndbufErrors": 0}},
    }


@pytest.fixture
def run():
    record = {
        "counters_before": counters(),
        "counters_after": counters(),
        "host_cpu_idle": 0.5,
        "ecmp_width": {"leaf0": 4, "leaf1": 4},
        "errors": [],
    }
    ranks = {
        r: {"rank": r, "errors": [], "max_loop_lag_ns": 900_000, "icrc_errors": 0, "malformed": 0}
        for r in range(8)
    }
    return record, ranks


def verdict(run, tmp_path):
    record, ranks = run
    (tmp_path / "run.json").write_text(json.dumps(record))
    for r, result in ranks.items():
        (tmp_path / f"rank{r}.json").write_text(json.dumps(result))
    return validate(tmp_path)


def test_a_clean_run_is_valid(run, tmp_path):
    assert verdict(run, tmp_path) == (True, [])


def after(path, value):
    def change(record, ranks):
        node = record["counters_after"]
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return change


SPOILED = [
    (lambda rec, ranks: ranks[3]["errors"].append("boom"), "rank 3: boom"),
    (after(["queues", "gpu00", "eth1", "data", "drops"], 1), "gpu00 eth1 dropped 1 data"),
    (after(["queues", "gpu00", "eth2", "data", "drops"], 2), "gpu00 eth2 dropped 2 data"),
    (after(["queues", "leaf0", "eth5", "control", "drops"], 1), "leaf0 eth5 dropped 1 control"),
    (after(["udp", "gpu00", "RcvbufErrors"], 4), "gpu00 RcvbufErrors rose by 1"),
    (after(["udp", "gpu00", "SndbufErrors"], 7), "gpu00 SndbufErrors rose by 7"),
    (lambda rec, ranks: ranks[5].update(max_loop_lag_ns=5_100_000), "rank 5 loop lag 5.1 ms"),
    (lambda rec, ranks: ranks[1].update(icrc_errors=2), "rank 1: 2 ICRC errors"),
    (lambda rec, ranks: ranks[1].update(malformed=1), "rank 1: 1 malformed packets"),
    (lambda rec, ranks: rec.update(host_cpu_idle=0.14), "host CPU idle 14%"),
    (lambda rec, ranks: rec["ecmp_width"].update(leaf1=3), "leaf1 has 3 ECMP next hops"),
]


@pytest.mark.parametrize(("spoil", "reason"), SPOILED, ids=[reason for _, reason in SPOILED])
def test_each_gate_rejects_the_run_and_says_why(run, tmp_path, spoil, reason):
    spoil(*run)
    valid, reasons = verdict(run, tmp_path)
    assert not valid
    assert len(reasons) == 1 and reason in reasons[0]


def test_drops_in_a_switch_data_queue_are_a_result_not_a_fault(run, tmp_path):
    after(["queues", "leaf0", "eth5", "data", "drops"], 500)(*run)
    assert verdict(run, tmp_path) == (True, [])


def test_a_rank_that_wrote_nothing_but_errors_is_reported_once(run, tmp_path):
    run[1][2] = {"rank": 2, "errors": ["no result file: killed"]}
    assert verdict(run, tmp_path) == (False, ["rank 2: no result file: killed"])

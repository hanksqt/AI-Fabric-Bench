"""One spoiled counter must be enough to reject a run."""

import json

import pytest

from afb.orchestrate.validate import did_not_finish, validate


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
        "sports": [[0, 1, 0, 50002]],
        "probe_map": [],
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


def probed(on_wire, drops=0):
    """GPUs 1 and 3 (leaf1) each sent 1 MB; the probes saw both go over spine2 and spine3."""

    def change(record, ranks):
        record["probe_map"] = [[1, 2, 50000, "spine2"], [3, 4, 50001, "spine3"]]
        record["sports"] = [[1, 2, 0, 50000], [3, 4, 0, 50001], [0, 1, 0, 50002]]
        for r, dst in ((1, 2), (3, 4), (0, 1)):
            ranks[r]["requesters"] = [{"src": r, "dst": dst, "q": 0, "tx_bytes": 1_000_000}]
        for when, sent in (("counters_before", (0, 0, 0, 0)), ("counters_after", on_wire)):
            queues = record[when]["queues"]
            queues["leaf0"] |= {f"eth{i}": port() for i in range(1, 5)}
            queues["leaf1"] = {f"eth{i}": port() for i in range(1, 5)}
            for i, n in enumerate(sent, 1):
                queues["leaf1"][f"eth{i}"]["data"]["bytes"] = n
        record["counters_after"]["queues"]["leaf1"]["eth2"]["data"]["drops"] = drops

    return change


def test_a_probed_run_is_valid_when_the_bytes_took_the_probed_paths(run, tmp_path):
    probed((700, 1_000_000, 1_000_000, 0))(*run)
    assert verdict(run, tmp_path) == (True, [])


def test_packets_dropped_at_the_uplink_did_take_that_path(run, tmp_path):
    probed((0, 1_000_000 - 100 * 1082, 1_000_000, 0), drops=100)(*run)
    assert verdict(run, tmp_path) == (True, [])


@pytest.mark.parametrize(
    "on_wire", [(0, 2_000_000, 0, 0), (0, 950_000, 1_000_000, 50_000), (0, 0, 0, 0)]
)
def test_a_probed_run_is_rejected_when_the_bytes_went_elsewhere(run, tmp_path, on_wire):
    probed(on_wire)(*run)
    valid, reasons = verdict(run, tmp_path)
    assert not valid
    assert all("the probes say" in reason and reason.startswith("leaf1") for reason in reasons)


def test_a_probed_run_is_rejected_when_the_other_leaf_sent_data_too(run, tmp_path):
    probed((0, 1_000_000, 1_000_000, 0))(*run)
    run[0]["counters_after"]["queues"]["leaf0"]["eth3"]["data"]["bytes"] = 60_000
    valid, reasons = verdict(run, tmp_path)
    assert not valid and len(reasons) == 1 and reasons[0].startswith("leaf0 to spine3")


def test_drops_in_a_switch_data_queue_are_a_result_not_a_fault(run, tmp_path):
    after(["queues", "leaf0", "eth5", "data", "drops"], 500)(*run)
    assert verdict(run, tmp_path) == (True, [])


LATE = "timed out: 204 sends and 208 receives open"


def collapsed(cc_profile="nocc", drops=3041196, error=LATE, lag=900_000):
    def change(record, ranks):
        record["scenario"] = {"cc_profile": cc_profile}
        record["counters_after"]["queues"]["leaf0"]["eth5"]["data"]["drops"] = drops
        ranks[0]["errors"].append(error)
        ranks[0]["max_loop_lag_ns"] = lag

    return change


def unfinished(run, tmp_path, change):
    change(*run)
    valid, reasons = verdict(run, tmp_path)
    assert not valid  # it has no completion time, so it never enters a mean
    return did_not_finish(run[0], reasons)


def test_senders_without_congestion_control_that_only_ran_out_of_time_are_a_result(run, tmp_path):
    assert unfinished(run, tmp_path, collapsed())


@pytest.mark.parametrize(
    "change",
    [
        collapsed(cc_profile="tuned"),  # DCQCN has to finish
        collapsed(drops=0),  # nothing was lost, so something hung
        collapsed(error="OSError: Address already in use"),
        collapsed(lag=7_600_000),
    ],
)
def test_any_other_run_without_an_end_is_a_fault(run, tmp_path, change):
    assert not unfinished(run, tmp_path, change)


def test_a_valid_run_did_finish(run, tmp_path):
    run[0]["scenario"] = {"cc_profile": "nocc"}
    assert not did_not_finish(run[0], verdict(run, tmp_path)[1])


def test_a_rank_that_wrote_nothing_but_errors_is_reported_once(run, tmp_path):
    run[1][2] = {"rank": 2, "errors": ["no result file: killed"]}
    assert verdict(run, tmp_path) == (False, ["rank 2: no result file: killed"])


@pytest.mark.parametrize(
    ("on_wire", "ok"),
    [((250_000, 250_000, 1_250_000, 250_000), True), ((0, 0, 2_000_000, 0), False)],
)
def test_a_sprayed_qp_owes_every_spine_the_same_share(run, tmp_path, on_wire, ok):
    probed(on_wire)(*run)
    record, _ = run
    ports = {50010: "spine1", 50011: "spine2", 50012: "spine3", 50013: "spine4"}
    record["sports"] = [[1, 2, 0, port] for port in ports] + [[3, 4, 0, 50001]]
    record["probe_map"] += [[1, 2, port, spine] for port, spine in ports.items()]
    assert verdict(run, tmp_path).valid is ok

"""The simulator gets the same transfers, paths, queues and timers the lab runs."""

import json
import shutil
import subprocess
from dataclasses import replace

import pytest

from afb import ROOT
from afb.collectives.schedule import Scenario, Transfer, schedule
from afb.lab.gen import load_fabric
from afb.sim.export import Pfc, headroom, render
from afb.sim.parse import jct_s, parse

FABRIC = load_fabric()
RATE = 100_000_000
INCAST = Scenario(
    id="x",
    collective="incast",
    cc_profile="paper",
    bytes=64 * 1024,
    senders=(2, 3),
    target=0,
    iterations=2,
    compute_ms=1,
)
FLAT = Scenario(
    id="y", collective="ring_allreduce", cc_profile="nocc-deep", bytes=1 << 20, order="flat"
)


def lines(text, start):
    return [line for line in text.splitlines() if line.startswith(start)]


def text(scn, spines, **more):
    return render(FABRIC, scn, RATE, spines, latency_ps=500_000_000, seed=7, **more)


def test_a_cross_rail_qp_lists_its_switch_egress_ports_both_ways():
    # the example of spec Section 3.11 item 9: gpu01 to gpu10 through spine2
    flat = text(FLAT, dict.fromkeys([(1, 2, 0), (3, 4, 0), (5, 6, 0), (7, 0, 0)], "spine2"))
    assert (
        "qp 1053184 src gpu01 dst gpu10 path leaf1:eth2,spine2:eth1,leaf0:eth6"
        " rpath leaf0:eth2,spine2:eth2,leaf1:eth5"
    ) in flat.splitlines()
    # gpu00 to gpu01 is the NVLink cable, no switch in between
    assert "qp 1048832 src gpu00 dst gpu01 path - rpath -" in flat.splitlines()


def test_an_incast_ignores_nvlink_and_uses_the_leaf_when_it_can():
    out = text(INCAST, {(3, 0, 0): "spine4"})
    assert "path leaf0:eth5 rpath leaf0:eth6" in lines(out, f"qp {0x100000 | 2 << 12}")[0]
    assert "path leaf1:eth4,spine4:eth1,leaf0:eth5" in lines(out, f"qp {0x100000 | 3 << 12}")[0]


def test_queues_timers_and_links_are_those_of_the_lab():
    out = text(INCAST, {(3, 0, 0): "spine4"})
    assert "port leaf0 eth5 limit 1000000 red 5000 200000 0.01 pfc 0 xoff 0 xon 0 headroom 0" in out
    assert (
        "dcqcn enabled 1 g 0.00390625 k_ps 22000000000 t_ps 22000000000 bc 10000000 f 5"
        " rai_bps 100000.0 rhai_bps 1000000.0 cnp_ps 20000000000 min_bps 2500.0 alpha0 1.0"
    ) in out
    assert "param rto_ps 100000000000" in out and "param seed 7" in out
    assert "link gpu00 eth2 gpu01 eth2 rate_bps 200000000 prop_ps 10000000" in out
    assert len(lines(out, "link")) == 8 + 8 + 4  # fabric, GPU and NVLink cables
    assert len(lines(out, "port")) == 24
    deep = text(FLAT, dict.fromkeys([(1, 2, 0), (3, 4, 0), (5, 6, 0), (7, 0, 0)], "spine1"))
    assert "limit 6000000 red 0 0 0 pfc 0" in deep and "dcqcn enabled 0" in deep
    assert "param rto_ps 480000000000" in deep


def test_every_transfer_is_there_with_its_dependencies():
    out = lines(text(INCAST, {(3, 0, 0): "spine4"}), "transfer")
    want = schedule(INCAST, range(8), RATE)
    assert len(out) == len(want) == 2 * 2 + 2
    assert out[2].endswith("bytes 0 deps 0,1 compute_ps 1000000000")  # a token


def test_headroom_formula_of_the_spec():
    assert headroom(RATE, 10_000_000) == 2478
    assert "pfc 1 xoff 20000 xon 10000 headroom 2478" in text(
        INCAST, {(3, 0, 0): "spine4"}, pfc=Pfc(20_000, 10_000, 2478)
    )


def test_iteration_times_use_the_definition_of_the_lab():
    transfers = schedule(INCAST, range(8), RATE)
    ends = {0: 5, 1: 9, 2: 11, 3: 12, 4: 20, 5: 21}
    out = parse(
        "\n".join(
            json.dumps({"type": "transfer", "id": i, "start_ps": 0, "end_ps": e * 10**12})
            for i, e in ends.items()
        )
        + '\n{"type":"summary","open_transfers":0}'
    )
    assert jct_s(INCAST, transfers, out) == [9.0, 12.0]


@pytest.fixture
def simulate(tmp_path):
    if shutil.which("gcc") is None:
        pytest.skip("no C compiler")
    binary, file = tmp_path / "afbsim", tmp_path / "in.txt"
    sources = sorted((ROOT / "sim/src").glob("*.c"))
    subprocess.run(["gcc", "-std=c11", "-O1", "-o", binary, *sources, "-lm"], check=True)

    def run(content):
        file.write_text(content)
        done = subprocess.run([binary, file], check=True, capture_output=True, text=True)
        return parse(done.stdout)

    return run


def test_jitter_delays_frames_by_at_most_that_much_and_loses_none(simulate):
    one = [Transfer(0, 1, 2, 64 * 1024)]
    jitter = 300_000_000  # 300 us, more than three frame times
    path = {(1, 2, 0): "spine1"}
    calm = simulate(text(INCAST, path, transfers=one))
    rough = simulate(text(INCAST, path, transfers=one, jitter_ps=jitter))
    late = rough.transfers[0]["end_ps"] - calm.transfers[0]["end_ps"]
    assert 0 < late <= jitter
    (qp,) = rough.qps.values()
    assert qp["ooo_drops"] == 0 and qp["retx_packets"] == 0
    assert (
        simulate(text(INCAST, path, transfers=one, jitter_ps=jitter)).transfers == rough.transfers
    )


def test_resent_packets_are_the_ones_sent_beyond_what_the_transfers_need(simulate):
    small = replace(INCAST, cc_profile="nocc")
    three = [Transfer(i, src, 0, 1 << 20) for i, src in enumerate((2, 4, 6))]
    out = simulate(text(small, {}, transfers=three))
    resent = [q["retx_packets"] for q in out.qps.values()]
    assert resent == [q["tx_packets"] - 1024 for q in out.qps.values()] and sum(resent) > 0


def test_the_simulator_reads_what_the_exporter_writes(simulate):
    out = simulate(text(INCAST, {(3, 0, 0): "spine4"}))
    assert out.summary["open_transfers"] == 0 and len(out.transfers) == 6
    # 2 x 64 frames and 20 bytes each through one port, at least
    assert jct_s(INCAST, schedule(INCAST, range(8), RATE), out)[0] >= 2 * (64 * 1082 + 20) * 8 / 1e8

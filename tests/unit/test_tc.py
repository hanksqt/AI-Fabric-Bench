"""tc batches rendered per node (spec Section 3.6)."""

from pathlib import Path

import pytest

from afb.lab.gen import load_fabric
from afb.lab.tc import drain_ns, fmt_rate, render

GOLDEN = Path(__file__).parents[1] / "golden"
FABRIC = load_fabric()


def port_lines(profile, node, dev, rate=100_000_000, oversub=1.0):
    text = render(FABRIC, profile, rate, oversub)[node]
    return [line for line in text.splitlines() if f" dev {dev} " in line]


def test_leaf0_paper_batch_is_the_hand_written_golden_file():
    batch = render(FABRIC, "paper", 100_000_000)["leaf0"]
    assert batch == (GOLDEN / "tc_leaf0_paper_100m.txt").read_text()


def test_every_node_and_every_port_gets_a_batch():
    batches = render(FABRIC, "paper", 100_000_000)
    assert sorted(batches) == sorted(FABRIC.nodes)
    roots = [line for text in batches.values() for line in text.splitlines() if " root " in line]
    assert len(roots) == 40


@pytest.mark.parametrize(
    ("profile", "qdisc"),
    [
        ("nocc", "bfifo limit 1000000"),
        ("nocc-deep", "bfifo limit 6000000"),
        (
            "late",
            "red limit 1000000 min 750000 max 950000 avpkt 1082 burst 694"
            " probability 0.01 bandwidth 100mbit ecn",
        ),
        (
            "tuned",
            "red limit 1000000 min 5000 max 50000 avpkt 1082 burst 5"
            " probability 0.2 bandwidth 100mbit ecn",
        ),
        (
            "admission",
            "red limit 1000000 min 5000 max 50000 avpkt 1082 burst 5"
            " probability 0.2 bandwidth 100mbit ecn",
        ),
        (
            "sweep-5000",
            "red limit 12000000 min 5000 max 200000 avpkt 1082 burst 5"
            " probability 0.01 bandwidth 100mbit ecn",
        ),
        (
            "sweep-5000000",
            "red limit 12000000 min 5000000 max 10000000 avpkt 1082 burst 4622"
            " probability 0.01 bandwidth 100mbit ecn",
        ),
    ],
)
def test_switch_data_queue_per_profile(profile, qdisc):
    assert f"qdisc add dev eth5 parent 1:20 handle 20: {qdisc}" in port_lines(
        profile, "leaf0", "eth5"
    )


def test_a_nic_never_marks_and_nvlink_runs_at_twice_the_rate():
    nic, nvlink = port_lines("paper", "gpu00", "eth1"), port_lines("paper", "gpu00", "eth2")
    assert "qdisc add dev eth1 parent 1:20 handle 20: pfifo limit 10000" in nic
    assert "rate 95mbit ceil 100mbit" in nic[3]
    assert "qdisc add dev eth2 parent 1:20 handle 20: pfifo limit 10000" in nvlink
    assert "rate 190mbit ceil 200mbit" in nvlink[3]


def test_oversubscription_slows_uplinks_only():
    def rate_of(node, dev):
        return port_lines("nocc-deep", node, dev, oversub=2.0)[1].split(" rate ")[1].split()[0]

    assert [rate_of("leaf0", "eth1"), rate_of("spine1", "eth2")] == ["50mbit", "50mbit"]
    assert [rate_of("leaf0", "eth5"), rate_of("gpu00", "eth1")] == ["100mbit", "100mbit"]


@pytest.mark.parametrize(
    ("bps", "text"),
    [(100_000_000, "100mbit"), (5_000_000, "5mbit"), (1_250_000, "1250kbit"), (2_500, "2500bit")],
)
def test_rates_are_written_without_rounding(bps, text):
    assert fmt_rate(bps) == text


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="profile"):
        render(FABRIC, "papre", 100_000_000)


def test_the_time_to_empty_a_full_queue_sets_the_shortest_useful_timeout():
    # 6 MB at 100 Mbit/s, and through an uplink of half that rate
    assert drain_ns("nocc-deep", 100_000_000) == 480_000_000
    assert drain_ns("nocc-deep", 100_000_000, oversub=2) == 960_000_000
    assert drain_ns("paper", 100_000_000) == 80_000_000

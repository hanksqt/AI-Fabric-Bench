"""BGP and ECMP checks against JSON captured from the running lab (FRR 10.4.4, iproute2 6.15)."""

import json
from pathlib import Path

import pytest

from afb.lab.checks_bgp import bgp_established, ecmp_width, kernel_multipath_width

FIXTURES = Path(__file__).parents[1] / "fixtures"
SPINES = ["10.1.0.0", "10.1.0.2", "10.1.0.4", "10.1.0.6"]


def load(name):
    return json.loads((FIXTURES / name).read_text())


def test_leaf_with_all_four_sessions_up_passes():
    assert bgp_established(load("bgp_summary_leaf0.json"), SPINES) == (True, "4/4 Established")


def test_spine_with_both_sessions_up_passes():
    summary = load("bgp_summary_spine1.json")
    assert bgp_established(summary, ["10.1.0.1", "10.1.1.1"]) == (True, "2/2 Established")


def test_a_session_that_is_not_established_is_named():
    summary = load("bgp_summary_leaf0.json")
    summary["ipv4Unicast"]["peers"]["10.1.0.2"]["state"] = "Active"
    assert bgp_established(summary, SPINES) == (False, "3/4 Established; 10.1.0.2=Active")


def test_a_missing_neighbor_is_named():
    summary = load("bgp_summary_leaf0.json")
    del summary["ipv4Unicast"]["peers"]["10.1.0.6"]
    assert bgp_established(summary, SPINES) == (False, "3/4 Established; 10.1.0.6=not configured")


def test_empty_summary_fails():
    assert bgp_established({}, SPINES)[0] is False


@pytest.mark.parametrize(
    ("prefix", "width"),
    [
        ("10.2.1.0/31", 4),  # a remote GPU link, over every spine
        ("10.2.0.0/31", 0),  # directly connected, no next hop address
        ("10.0.1.1/32", 1),  # one spine's loopback
        ("10.9.9.0/24", 0),  # unknown
    ],
)
def test_width_of_captured_routes(prefix, width):
    assert ecmp_width(load("ip_route_leaf0.json"), prefix) == width
    assert kernel_multipath_width(load("kernel_route_leaf0.json"), prefix) == width


def test_a_next_hop_zebra_did_not_install_does_not_count():
    routes = load("ip_route_leaf0.json")
    del routes["10.2.1.0/31"][0]["nexthops"][0]["fib"]
    assert ecmp_width(routes, "10.2.1.0/31") == 3


def test_a_dead_next_hop_does_not_count_even_though_frr_still_says_fib():
    assert ecmp_width(load("ip_route_leaf0_link_down.json"), "10.2.1.0/31") == 3

"""The generator turns lab/fabric.yaml into exactly the files spec Sections 3.3 to 3.5 show."""

from pathlib import Path

import pytest
import yaml

from afb import ROOT
from afb.lab.gen import FabricError, load_fabric, parse_fabric, render

GOLDEN = Path(__file__).parents[1] / "golden"


@pytest.fixture(scope="module")
def raw():
    return yaml.safe_load((ROOT / "lab/fabric.yaml").read_text())


@pytest.fixture(scope="module")
def files():
    return render(load_fabric())


@pytest.mark.parametrize("node", ["leaf0", "spine1"])
def test_frr_config_equals_the_text_in_the_spec(files, node):
    assert files[f"configs/{node}/frr.conf"] == (GOLDEN / f"frr_{node}.conf").read_text()


def test_leaf1_and_spine4_use_their_own_addresses(files):
    leaf1, spine4 = files["configs/leaf1/frr.conf"], files["configs/spine4/frr.conf"]
    assert "router bgp 65002\n bgp router-id 10.0.2.2\n" in leaf1
    assert " neighbor 10.1.1.6 peer-group SPINES\n" in leaf1
    assert "interface eth8\n description to-gpu31\n ip address 10.2.1.6/31\n" in leaf1
    assert "router bgp 65000\n bgp router-id 10.0.1.4\n" in spine4
    assert " neighbor 10.1.0.7 remote-as 65001\n" in spine4
    assert " neighbor 10.1.1.7 remote-as 65002\n" in spine4


def test_topology_matches_the_shape_in_the_spec_and_is_complete(files):
    shape = yaml.safe_load((GOLDEN / "clab_shape.yml").read_text())
    topo = yaml.safe_load(files["afb.clab.yml"])
    assert (topo["name"], topo["mgmt"]) == (shape["name"], shape["mgmt"])
    for node, body in shape["topology"]["nodes"].items():
        assert topo["topology"]["nodes"][node] == body
    links = topo["topology"]["links"]
    for link in shape["topology"]["links"]:
        assert link in links
    assert len(topo["topology"]["nodes"]) == 14
    assert len(links) == 20
    ends = [end for link in links for end in link["endpoints"]]
    assert len(set(ends)) == 40


def test_every_switch_port_keeps_frames_in_order(files):
    """GRO on gives a veth one ordered ring; without it two CPUs can swap two frames."""
    topo = yaml.safe_load(files["afb.clab.yml"])["topology"]
    ends = [end.split(":") for link in topo["links"] for end in link["endpoints"]]
    for node, body in topo["nodes"].items():
        ordered = {c.split()[2] for c in body["exec"] if c.endswith("gro on")}
        want = set() if node.startswith("gpu") else {dev for name, dev in ends if name == node}
        assert ordered == want, node


def test_every_gpu_port_hands_a_flow_to_one_cpu(files):
    nodes = yaml.safe_load(files["afb.clab.yml"])["topology"]["nodes"]
    for node, body in nodes.items():
        steered = [c for c in body["exec"] if "rps_cpus" in c]
        assert len(steered) == (1 if node.startswith("gpu") else 0), node
        assert "$" not in str(body["exec"]), "containerlab expands $ itself"


def test_spines_do_not_pin_the_hash_seed(files):
    nodes = yaml.safe_load(files["afb.clab.yml"])["topology"]["nodes"]
    pinned = [n for n, body in nodes.items() if "hash_seed" in str(body.get("exec", ""))]
    assert pinned == ["leaf0", "leaf1"]


def test_only_bgp_runs_and_vtysh_stays_quiet(files):
    daemons = files["configs/spine2/daemons"].splitlines()
    assert "bgpd=yes" in daemons
    assert [line for line in daemons if line.endswith("d=yes")] == ["bgpd=yes"]
    assert files["configs/leaf0/vtysh.conf"] == "service integrated-vtysh-config\n"


def broken(raw, edit):
    data = yaml.safe_load(yaml.safe_dump(raw))
    edit(data)
    return data


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda d: d["gpus"]["gpu10"].update(rank=5), "gpu10: rank"),
        (lambda d: d["gpus"]["gpu10"].update(ip="10.2.0.9"), "gpu10 to leaf0: 10.2.0.2"),
        (lambda d: d["gpus"]["gpu10"].update(leaf_ip="10.2.0.1", ip="10.2.0.2"), "even"),
        (lambda d: d["gpus"]["gpu10"].update(ip="10.2.0.1", leaf_ip="10.2.0.0"), "used twice"),
        (lambda d: d["gpus"]["gpu10"].update(leaf="leaf1"), "gpu10: leaf1 is rail 1"),
        (lambda d: d["gpus"]["gpu10"].update(leaf_if="eth5"), "leaf0:eth5 used twice"),
        (lambda d: d["gpus"]["gpu10"].update(nvlink_peer="gpu21"), "nvlink"),
        (lambda d: d["fabric_links"][0].update(spine_if="eth2"), "spine1:eth2 used twice"),
    ],
)
def test_a_broken_fabric_file_is_rejected_with_the_reason(raw, edit, message):
    with pytest.raises(FabricError, match=message):
        parse_fabric(broken(raw, edit))

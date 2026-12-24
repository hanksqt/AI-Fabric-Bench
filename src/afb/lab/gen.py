"""lab/fabric.yaml in, containerlab topology and FRR configuration out."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import yaml

from afb import ROOT

LAB = ROOT / "lab"
HASH_SEED = 2026
RP_FILTER_OFF = {"net.ipv4.conf.all.rp_filter": 0, "net.ipv4.conf.default.rp_filter": 0}
SWITCH_SYSCTLS = {
    "net.ipv4.ip_forward": 1,
    "net.ipv4.fib_multipath_hash_policy": 1,
    "net.ipv4.icmp_ratelimit": 0,
    "net.ipv4.icmp_errors_use_inbound_ifaddr": 1,
    **RP_FILTER_OFF,
}
# In exec, not sysctls: a kernel without this sysctl would refuse to start the container.
PIN_HASH_SEED = (
    "sh -c 'test -e /proc/sys/net/ipv4/fib_multipath_hash_seed"
    f" && sysctl -w net.ipv4.fib_multipath_hash_seed={HASH_SEED} || true'"
)


class FabricError(ValueError):
    """lab/fabric.yaml breaks one of the rules in spec Section 3.3."""


@dataclass(frozen=True)
class Switch:
    name: str
    asn: int
    loopback: str
    rail: int | None = None


@dataclass(frozen=True)
class Gpu:
    name: str
    rank: int
    server: int
    rail: int
    ip: str
    leaf: str
    leaf_if: str
    leaf_ip: str
    nvlink_ip: str
    nvlink_peer: str


@dataclass(frozen=True)
class FabricLink:
    leaf: str
    leaf_if: str
    leaf_ip: str
    spine: str
    spine_if: str
    spine_ip: str


@dataclass(frozen=True)
class NvLink:
    a: str
    a_if: str
    b: str
    b_if: str


@dataclass(frozen=True)
class Fabric:
    lab: str
    rate_bps: int
    nvlink_factor: int
    mgmt_network: str
    mgmt_subnet: str
    images: dict[str, str]
    spines: list[Switch]
    leaves: list[Switch]
    gpus: list[Gpu]  # in rank order
    fabric_links: list[FabricLink]
    nvlinks: list[NvLink]

    @property
    def switches(self) -> list[str]:
        return [s.name for s in [*self.spines, *self.leaves]]

    @property
    def nodes(self) -> list[str]:
        return [*self.switches, *(g.name for g in self.gpus)]

    def gpu(self, name: str) -> Gpu:
        return next(g for g in self.gpus if g.name == name)

    def path(self, src: int, dst: int, nvlink: bool = True) -> str:
        """How two ranks reach each other: "nvlink", "leaf" (one leaf) or "spine"."""
        a, b = self.gpus[src], self.gpus[dst]
        if nvlink and a.server == b.server:
            return "nvlink"
        return "leaf" if a.leaf == b.leaf else "spine"

    def leaf_ports(self, leaf: str) -> tuple[list[FabricLink], list[Gpu]]:
        """The uplinks and the GPU downlinks of one leaf."""
        return (
            [k for k in self.fabric_links if k.leaf == leaf],
            [g for g in self.gpus if g.leaf == leaf],
        )

    def spine_ports(self, spine: str) -> list[FabricLink]:
        return [k for k in self.fabric_links if k.spine == spine]


def load_fabric(path: Path = LAB / "fabric.yaml") -> Fabric:
    return parse_fabric(yaml.safe_load(path.read_text()))


def parse_fabric(data: dict[str, Any]) -> Fabric:
    try:
        fabric = Fabric(
            **{
                **data,
                "spines": [Switch(n, **v) for n, v in data["spines"].items()],
                "leaves": [Switch(n, **v) for n, v in data["leaves"].items()],
                "gpus": sorted(
                    (Gpu(n, **v) for n, v in data["gpus"].items()), key=lambda g: g.rank
                ),
                "fabric_links": [FabricLink(**v) for v in data["fabric_links"]],
                "nvlinks": [NvLink(**v) for v in data["nvlinks"]],
            }
        )
    except (KeyError, TypeError) as exc:
        raise FabricError(f"missing or unknown field: {exc}") from exc
    _validate(fabric)
    return fabric


def _validate(f: Fabric) -> None:
    rails = {s.name: s.rail for s in f.leaves}
    ips: list[str] = [s.loopback for s in [*f.spines, *f.leaves]]
    ports: list[str] = []

    def pair(what: str, even: str, odd: str) -> None:
        if int(IPv4Address(even)) % 2 or int(IPv4Address(odd)) != int(IPv4Address(even)) + 1:
            raise FabricError(f"{what}: {even} and {odd} are not an (even, even plus 1) /31 pair")
        ips.extend([even, odd])

    for g in f.gpus:
        if g.rank != 2 * g.server + g.rail:
            raise FabricError(f"{g.name}: rank {g.rank} is not 2 x server + rail")
        if rails.get(g.leaf) != g.rail:
            raise FabricError(f"{g.name}: {g.leaf} is rail {rails.get(g.leaf)}, not {g.rail}")
        pair(f"{g.name} to {g.leaf}", g.leaf_ip, g.ip)
        ports += [f"{g.leaf}:{g.leaf_if}", f"{g.name}:eth1"]
    for k in f.fabric_links:
        pair(f"{k.spine} to {k.leaf}", k.spine_ip, k.leaf_ip)
        ports += [f"{k.leaf}:{k.leaf_if}", f"{k.spine}:{k.spine_if}"]
    if [g.rank for g in f.gpus] != list(range(len(f.gpus))):
        raise FabricError(f"ranks {[g.rank for g in f.gpus]} have a gap or a duplicate")
    for n in f.nvlinks:
        a, b = f.gpu(n.a), f.gpu(n.b)
        if (a.nvlink_peer, b.nvlink_peer, a.server) != (b.name, a.name, b.server):
            raise FabricError(f"nvlink {n.a} to {n.b}: peers or servers do not match")
        pair(f"nvlink {n.a} to {n.b}", a.nvlink_ip, b.nvlink_ip)
        ports += [f"{n.a}:{n.a_if}", f"{n.b}:{n.b_if}"]

    for items in (ips, ports):
        for item in items:
            if items.count(item) > 1:
                raise FabricError(f"{item} used twice")


def _interfaces(loopback: str, ports: list[tuple[str, str, str]]) -> list[str]:
    lines = ["interface lo", f" ip address {loopback}/32", "!"]
    for name, peer, ip in ports:
        lines += [f"interface {name}", f" description to-{peer}", f" ip address {ip}/31", "!"]
    return lines


def _frr_conf(hostname: str, body: list[str]) -> str:
    head = ["frr version 10.4.4", "frr defaults traditional", f"hostname {hostname}"]
    return "\n".join([*head, "no ipv6 forwarding", "!", *body]) + "\n"


def _leaf_conf(f: Fabric, leaf: Switch) -> str:
    up, down = f.leaf_ports(leaf.name)
    ports = [(k.leaf_if, k.spine, k.leaf_ip) for k in up]
    ports += [(g.leaf_if, g.name, g.leaf_ip) for g in down]
    return _frr_conf(
        leaf.name,
        [
            *_interfaces(leaf.loopback, ports),
            f"router bgp {leaf.asn}",
            f" bgp router-id {leaf.loopback}",
            " ! RFC 8212: without this FRR accepts and sends nothing on eBGP sessions.",
            " no bgp ebgp-requires-policy",
            " neighbor SPINES peer-group",
            f" neighbor SPINES remote-as {f.spines[0].asn}",
            " neighbor SPINES timers 3 9",
            *(f" neighbor {k.spine_ip} peer-group SPINES" for k in up),
            " !",
            " address-family ipv4 unicast",
            f"  network {leaf.loopback}/32",
            *(f"  network {g.leaf_ip}/31" for g in down),
            f"  maximum-paths {len(up)}",
            " exit-address-family",
            "!",
        ],
    )


def _spine_conf(f: Fabric, spine: Switch) -> str:
    links = f.spine_ports(spine.name)
    asn = {s.name: s.asn for s in f.leaves}
    neighbors = []
    for k in links:
        neighbors += [
            f" neighbor {k.leaf_ip} remote-as {asn[k.leaf]}",
            f" neighbor {k.leaf_ip} timers 3 9",
        ]
    return _frr_conf(
        spine.name,
        [
            *_interfaces(spine.loopback, [(k.spine_if, k.leaf, k.spine_ip) for k in links]),
            f"router bgp {spine.asn}",
            f" bgp router-id {spine.loopback}",
            " no bgp ebgp-requires-policy",
            *neighbors,
            " !",
            " address-family ipv4 unicast",
            f"  network {spine.loopback}/32",
            " exit-address-family",
            "!",
        ],
    )


# Receive packet steering: a flow always lands on the same CPU, so its frames cannot swap there.
# A GPU port cannot use the switches' ordered ring, because that needs GRO on.
STEER_FLOWS = (
    "python3 -c 'import os; "
    '[open(f"/sys/class/net/{d}/queues/rx-0/rps_cpus", "w")'
    '.write(f"{(1 << min(os.cpu_count(), 32)) - 1:x}") for d in ("eth1", "eth2")]\''
)


def _topology(f: Fabric) -> str:
    shared = ["../src:/afb/src:ro", "../runs:/afb-run"]
    nodes: dict[str, Any] = {}
    for name in f.switches:
        nodes[name] = {
            "kind": "linux",
            "image": f.images["switch"],
            "binds": shared
            + [
                f"configs/{name}/{file}:/etc/frr/{file}"
                for file in ("frr.conf", "daemons", "vtysh.conf")
            ],
            "sysctls": dict(SWITCH_SYSCTLS),
        }
    for leaf in f.leaves:
        nodes[leaf.name]["exec"] = [PIN_HASH_SEED]
    for g in f.gpus:
        nodes[g.name] = {
            "kind": "linux",
            "image": f.images["gpu"],
            "binds": list(shared),
            "sysctls": dict(RP_FILTER_OFF),
            "exec": [
                f"ip addr add {g.ip}/31 dev eth1",
                f"ip addr add {g.nvlink_ip}/31 dev eth2",
                f"ip route add 10.2.0.0/16 via {g.leaf_ip} dev eth1",
                "ethtool -K eth1 gro off",
                "ethtool -K eth2 gro off",
                STEER_FLOWS,
            ],
        }
    ends = [(f"{k.leaf}:{k.leaf_if}", f"{k.spine}:{k.spine_if}") for k in f.fabric_links]
    ends += [(f"{g.leaf}:{g.leaf_if}", f"{g.name}:eth1") for g in f.gpus]
    ends += [(f"{n.a}:{n.a_if}", f"{n.b}:{n.b_if}") for n in f.nvlinks]
    for node, dev in (end.split(":") for pair in ends for end in pair):
        if node in f.switches:
            # GRO gives a veth one ordered receive ring. Without it two CPUs can swap two frames
            # of a flow, which Go-Back-N takes for a loss. Plain UDP frames are never merged.
            nodes[node].setdefault("exec", []).append(f"ethtool -K {dev} gro on")
    topology = {
        "name": f.lab,
        "mgmt": {"network": f.mgmt_network, "ipv4-subnet": f.mgmt_subnet},
        "topology": {"nodes": nodes, "links": [{"endpoints": list(e)} for e in ends]},
    }
    text: str = yaml.safe_dump(topology, sort_keys=False, width=1000)
    return "# Generated from lab/fabric.yaml by make gen. Do not edit.\n" + text


def render(f: Fabric) -> dict[str, str]:
    """Every generated file as {path relative to lab/: content}."""
    files = {"afb.clab.yml": _topology(f)}
    confs = {s.name: _spine_conf(f, s) for s in f.spines}
    confs |= {s.name: _leaf_conf(f, s) for s in f.leaves}
    # Copied from Routing-Lab-as-Code configs/edge1/daemons (commit 5c5ff3c), ospfd turned off.
    daemons = (Path(__file__).parent / "daemons").read_text()
    for name, conf in confs.items():
        files[f"configs/{name}/frr.conf"] = conf
        files[f"configs/{name}/daemons"] = daemons
        files[f"configs/{name}/vtysh.conf"] = "service integrated-vtysh-config\n"
    return files


def write(files: dict[str, str]) -> None:
    for name, content in files.items():
        path = LAB / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def stale_files() -> list[str]:
    """Committed lab files that differ from what fabric.yaml generates now."""
    fresh = render(load_fabric())
    present = {"afb.clab.yml"} | {
        str(p.relative_to(LAB)) for p in (LAB / "configs").rglob("*") if p.is_file()
    }
    return sorted(
        name
        for name in fresh.keys() | present
        if name not in fresh or not (LAB / name).exists() or (LAB / name).read_text() != fresh[name]
    )

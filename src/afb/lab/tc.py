"""Shaping and queueing for all 40 ports: HTB with a control and a data class (spec Section 3.6)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from math import ceil

from afb.lab.frrjson import NodeCommandError, docker_exec
from afb.lab.gen import Fabric

FRAME = 1082  # a full data packet on the wire, and RED's avpkt
NIC_QUEUE = "pfifo limit 10000"  # a NIC does not mark
MTU_BURST = "burst 1600 cburst 1600 quantum 1600"


def _red(limit: int, kmin: int, kmax: int, pmax: float) -> str:
    # burst = ceil(min / avpkt) makes tc pick Wlog 1, the closest RED gets to an instant queue (D7).
    return (
        f"red limit {limit} min {kmin} max {kmax} avpkt {FRAME} burst {ceil(kmin / FRAME)}"
        f" probability {pmax} bandwidth {{bandwidth}} ecn"
    )


def _sweep(kmin: int) -> str:
    return _red(12_000_000, kmin, max(2 * kmin, 200_000), 0.01)


# Data class queue of every switch port. Bytes do not scale with the link rate (Section 2.6).
SWITCH_QUEUE = {
    "nocc": "bfifo limit 1000000",
    "nocc-deep": "bfifo limit 6000000",
    "late": _red(1_000_000, 750_000, 950_000, 0.01),
    "paper": _red(1_000_000, 5_000, 200_000, 0.01),
    "tuned": _red(1_000_000, 5_000, 50_000, 0.2),
    "admission": _red(1_000_000, 5_000, 50_000, 0.2),
    **{f"sweep-{k}": _sweep(k) for k in (5_000, 100_000, 1_000_000, 5_000_000)},
}


def drain_ns(profile: str, rate_bps: int, oversub: float = 1.0) -> int:
    """How long a packet can wait in the slowest switch queue when that queue is full."""
    limit = int(SWITCH_QUEUE[profile].split("limit ")[1].split()[0])
    return int(limit * 8e9 * oversub / rate_bps)


def fmt_rate(bps: int) -> str:
    for unit, size in (("mbit", 10**6), ("kbit", 10**3)):
        if bps % size == 0:
            return f"{bps // size}{unit}"
    return f"{bps}bit"


def _whole(value: float) -> int:
    if value != int(value):
        raise ValueError(f"{value} bit/s is not a whole number, pick a rate that divides evenly")
    return int(value)


def _port(dev: str, bps: int, data_queue: str) -> list[str]:
    rate, control, data = (fmt_rate(_whole(bps * share / 100)) for share in (100, 5, 95))
    return [
        f"qdisc add dev {dev} root handle 1: htb default 20 r2q 100",
        f"class add dev {dev} parent 1: classid 1:1 htb rate {rate} ceil {rate} {MTU_BURST}",
        f"class add dev {dev} parent 1:1 classid 1:10 htb rate {control} ceil {rate}"
        f" {MTU_BURST} prio 0",
        f"class add dev {dev} parent 1:1 classid 1:20 htb rate {data} ceil {rate}"
        f" {MTU_BURST} prio 1",
        f"qdisc add dev {dev} parent 1:10 handle 10: pfifo limit 1000",
        f"qdisc add dev {dev} parent 1:20 handle 20: {data_queue.format(bandwidth=rate)}",
        f"filter add dev {dev} parent 1: protocol ip prio 1 u32 match ip tos 0xc0 0xfc flowid 1:10",
    ]


def ports(fabric: Fabric) -> dict[str, list[str]]:
    """Every shaped port of every node; the management port eth0 is never touched."""
    devs = {s.name: [k.spine_if for k in fabric.spine_ports(s.name)] for s in fabric.spines}
    for leaf in fabric.leaves:
        up, down = fabric.leaf_ports(leaf.name)
        devs[leaf.name] = [k.leaf_if for k in up] + [g.leaf_if for g in down]
    return devs | {g.name: ["eth1", "eth2"] for g in fabric.gpus}


def render(fabric: Fabric, profile: str, rate_bps: int, oversub: float = 1.0) -> dict[str, str]:
    """One `tc -batch` text per node."""
    if profile not in SWITCH_QUEUE:
        raise ValueError(f"unknown queue profile {profile!r}, know {', '.join(SWITCH_QUEUE)}")
    queue = SWITCH_QUEUE[profile]
    uplink = _whole(rate_bps / oversub)
    downlinks = {(g.leaf, g.leaf_if) for g in fabric.gpus}

    def lines(node: str, dev: str) -> list[str]:
        if node.startswith("gpu"):
            speed = rate_bps * (fabric.nvlink_factor if dev == "eth2" else 1)
            return _port(dev, speed, NIC_QUEUE)
        return _port(dev, rate_bps if (node, dev) in downlinks else uplink, queue)

    return {
        node: "\n".join(line for dev in devs for line in lines(node, dev)) + "\n"
        for node, devs in ports(fabric).items()
    }


def clear(node: str, devs: list[str]) -> None:
    """Drop the root qdiscs. -force, because a fresh port has none and answers with an error."""
    docker_exec(
        node,
        ["tc", "-force", "-batch", "-"],
        stdin="".join(f"qdisc del dev {dev} root\n" for dev in devs),
    )


def apply(fabric: Fabric, profile: str, rate_bps: int, oversub: float = 1.0) -> None:
    batches = render(fabric, profile, rate_bps, oversub)
    devs = ports(fabric)

    def one(node: str) -> None:
        clear(node, devs[node])
        out = docker_exec(node, ["tc", "-batch", "-"], stdin=batches[node])
        if out.returncode != 0 or out.stderr.strip():
            raise NodeCommandError(f"{node}: tc {profile}: {out.stderr.strip()}")

    with ThreadPoolExecutor(len(batches)) as pool:
        list(pool.map(one, batches))

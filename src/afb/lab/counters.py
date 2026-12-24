"""Kernel counters read from the nodes and the host."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from afb.lab.frrjson import output


def qdisc_stats(node: str) -> list[dict[str, Any]]:
    """Every qdisc of a node with its options and counters.

    iproute2 6.15 (images/images.lock) prints RED's marked, early, pdrop and other as JSON,
    which settles open item 1 of the spec without parsing text.
    """
    stats: list[dict[str, Any]] = json.loads(output(node, ["tc", "-s", "-j", "qdisc", "show"]))
    return stats


def port_queues(node: str) -> dict[str, dict[str, dict[str, int]]]:
    """{port: {"control" or "data": counters}} of the two classes tc.py puts on every port."""
    ports: dict[str, dict[str, dict[str, int]]] = {}
    for q in qdisc_stats(node):
        name = {"1:10": "control", "1:20": "data"}.get(q.get("parent", ""))
        if name:
            keys = ("bytes", "packets", "drops", "backlog", "marked")
            ports.setdefault(q["dev"], {})[name] = {k: q[k] for k in keys if k in q}
    return ports


def link_stats(node: str) -> dict[str, dict[str, Any]]:
    links = json.loads(output(node, ["ip", "-s", "-j", "link", "show"]))
    return {link["ifname"]: link["stats64"] for link in links}


def snmp_udp(node: str) -> dict[str, int]:
    """The Udp counters of one network namespace, such as RcvbufErrors and SndbufErrors."""
    lines = output(node, ["cat", "/proc/net/snmp"]).splitlines()
    names, values = (line.split()[1:] for line in lines if line.startswith("Udp:"))
    return dict(zip(names, map(int, values), strict=True))


def cpu_times() -> tuple[int, int]:
    """(idle, total) jiffies of the host since boot; iowait counts as idle."""
    fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    return fields[3] + fields[4], sum(fields)


def idle_fraction(before: tuple[int, int], after: tuple[int, int]) -> float:
    return (after[0] - before[0]) / max(1, after[1] - before[1])


def host_cpu_idle(seconds: float) -> float:
    before = cpu_times()
    time.sleep(seconds)
    return idle_fraction(before, cpu_times())

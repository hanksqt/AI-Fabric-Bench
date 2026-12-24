"""BGP and ECMP assertions over parsed JSON, in the style of Routing-Lab-as-Code verify/checks.py.

Every function is pure: no Docker, no network, so the unit tests run them on captured output.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def bgp_established(
    summary_json: dict[str, Any], expected_peers: Sequence[str]
) -> tuple[bool, str]:
    """Every expected peer is Established; the detail names each one that is not."""
    peers = (summary_json.get("ipv4Unicast") or {}).get("peers") or {}
    states = {p: peers.get(p, {}).get("state", "not configured") for p in expected_peers}
    problems = [f"{peer}={state}" for peer, state in states.items() if state != "Established"]
    good = f"{len(states) - len(problems)}/{len(states)} Established"
    return not problems, "; ".join([good, *problems])


def ecmp_width(route_json: dict[str, Any], prefix: str) -> int:
    """How many live gateways zebra installed for the selected route to this prefix.

    A next hop whose link died keeps "fib": true for a while; only "active" goes away.
    """
    for route in route_json.get(prefix, []):
        if route.get("selected"):
            return sum(
                1
                for hop in route["nexthops"]
                if hop.get("fib") and hop.get("active") and "ip" in hop
            )
    return 0


def kernel_multipath_width(ip_route_json: list[dict[str, Any]], prefix: str) -> int:
    """How many gateways the kernel holds for this prefix (`ip -j route show`)."""
    for route in ip_route_json:
        if route["dst"] == prefix.removesuffix("/32"):
            return sum(1 for hop in route.get("nexthops", [route]) if "gateway" in hop)
    return 0

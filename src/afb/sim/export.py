"""Write a scenario as input for build/afbsim (spec Section 3.11 item 9)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from afb.collectives.schedule import CONTROL_QP, Scenario, Transfer, schedule
from afb.dcqcn.admission import ROUND, WINDOW
from afb.dcqcn.profiles import PROFILES, Profile, scaled
from afb.lab.gen import Fabric
from afb.lab.probe import Qp
from afb.lab.tc import FRAME, SWITCH_QUEUE
from afb.orchestrate.run import qpn, rto_ns

PROP_PS = 10_000_000  # 10 us per cable
PS_PER_NS = 1000


@dataclass(frozen=True)
class Pfc:
    """Per ingress port, in bytes."""

    xoff: int
    xon: int
    headroom: int


class Queue(NamedTuple):
    limit: int
    kmin: int = 0
    kmax: int = 0
    pmax: float = 0


def headroom(rate_bps: int, prop_ps: int) -> int:
    """What can still arrive after a port asks for a pause: 2Cd + 2 MTU + 64 (Section 2.4)."""
    return round(2 * rate_bps / 8 * prop_ps / 1e12) + 2 * FRAME + 64


def queue(profile: str) -> Queue:
    """The numbers in the tc line of a switch port."""
    kind, *words = SWITCH_QUEUE[profile].split()
    values = dict(zip(words[::2], words[1::2], strict=False))
    if kind == "bfifo":
        return Queue(int(values["limit"]))
    return Queue(
        int(values["limit"]), int(values["min"]), int(values["max"]), float(values["probability"])
    )


def egress(fabric: Fabric, src: int, dst: int, spine: str | None, nvlink: bool) -> str:
    """The switch ports a packet leaves by on its way from one rank to another."""
    a, b = fabric.gpus[src], fabric.gpus[dst]
    kind = fabric.path(src, dst, nvlink)
    if kind == "nvlink":
        return "-"
    last = f"{b.leaf}:{b.leaf_if}"
    if kind == "leaf":
        return last
    up = next(k for k in fabric.fabric_links if (k.leaf, k.spine) == (a.leaf, spine))
    down = next(k for k in fabric.fabric_links if (k.leaf, k.spine) == (b.leaf, spine))
    return f"{up.leaf}:{up.leaf_if},{down.spine}:{down.spine_if},{last}"


def dcqcn_line(profile: Profile | None) -> str:
    p = profile or PROFILES["paper"]
    return (
        f"dcqcn enabled {int(profile is not None)} g {p.g} k_ps {p.k_ns * PS_PER_NS}"
        f" t_ps {p.t_ns * PS_PER_NS} bc {p.bc_bytes} f {p.f} rai_bps {p.rai_bps}"
        f" rhai_bps {p.rhai_bps} cnp_ps {p.cnp_interval_ns * PS_PER_NS}"
        f" min_bps {p.min_rate_bps} alpha0 {p.alpha0}"
    )


def cables(fabric: Fabric, rate_bps: int, oversub: float) -> Iterator[str]:
    def cable(a: str, a_if: str, b: str, b_if: str, bps: float) -> str:
        if bps != int(bps):
            raise ValueError(f"{bps} bit/s is not a whole number")
        return f"link {a} {a_if} {b} {b_if} rate_bps {int(bps)} prop_ps {PROP_PS}"

    for g in fabric.gpus:
        yield cable(g.leaf, g.leaf_if, g.name, "eth1", rate_bps)
    for k in fabric.fabric_links:
        yield cable(k.leaf, k.leaf_if, k.spine, k.spine_if, rate_bps / oversub)
    for n in fabric.nvlinks:
        yield cable(n.a, n.a_if, n.b, n.b_if, rate_bps * fabric.nvlink_factor)


def render(
    fabric: Fabric,
    scn: Scenario,
    rate_bps: int,
    spines: Mapping[Qp, str],
    latency_ps: int,
    seed: int,
    pfc: Pfc | None = None,
    transfers: list[Transfer] | None = None,
    jitter_ps: int = 0,
) -> str:
    """spines names the spine of every data QP that crosses one, as the probes of a run found."""
    nvlink = scn.collective not in ("incast", "converge")
    transfers = transfers or schedule(scn, range(len(fabric.gpus)), rate_bps)
    profile = PROFILES.get(scn.cc_profile)
    p, q = pfc or Pfc(0, 0, 0), queue(scn.cc_profile)

    out = ["afbsim 1", f"param seed {seed}", f"param duration_ps {scn.duration_ms * 10**9}"]
    out.append(f"param host_ctrl_latency_ps {latency_ps}")
    out.append(f"param rto_ps {rto_ns(scn, rate_bps) * PS_PER_NS}")
    if jitter_ps:
        out.append(f"param jitter_ps {jitter_ps}")
    if scn.cc_profile == "admission":
        out += [f"param admission_window {WINDOW}", f"param admission_round {ROUND}"]
    out += [f"node host {g.name}" for g in fabric.gpus]
    out += [f"node switch {s}" for s in fabric.switches]
    out += cables(fabric, rate_bps, scn.oversub)
    ports = [(g.leaf, g.leaf_if) for g in fabric.gpus]
    ports += [(k.leaf, k.leaf_if) for k in fabric.fabric_links]
    ports += [(k.spine, k.spine_if) for k in fabric.fabric_links]
    out += [
        f"port {node} {dev} limit {q.limit} red {q.kmin} {q.kmax} {q.pmax} pfc {int(bool(pfc))}"
        f" xoff {p.xoff} xon {p.xon} headroom {p.headroom}"
        for node, dev in ports
    ]
    out.append(dcqcn_line(scaled(profile, rate_bps) if profile else None))

    for key in dict.fromkeys((t.src, t.dst, t.q) for t in transfers):
        src, dst, index = key
        # A token goes back the way the data came. Its class never queues, so any spine would do.
        spine = spines.get(key) or (spines.get((dst, src, 0)) if index == CONTROL_QP else None)
        path = egress(fabric, src, dst, spine, nvlink)
        back = egress(fabric, dst, src, spine, nvlink)
        out.append(
            f"qp {qpn(*key)} src {fabric.gpus[src].name} dst {fabric.gpus[dst].name}"
            f" path {path} rpath {back}"
        )
    for t in transfers:
        deps = ",".join(map(str, t.deps)) or "-"
        out.append(
            f"transfer {t.id} qp {qpn(t.src, t.dst, t.q)} bytes {t.bytes} deps {deps}"
            f" compute_ps {t.compute_ns * PS_PER_NS}"
        )
    return "\n".join([*out, "end", ""])

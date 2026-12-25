"""DCQCN settings at the paper's 40 Gbps, stretched to the lab's rate when loaded."""

from __future__ import annotations

from dataclasses import dataclass, replace

REFERENCE_BPS = 40_000_000_000
RTO_REFERENCE_NS = 250_000  # retransmission timeout, not part of DCQCN but scaled with it


@dataclass(frozen=True, slots=True)
class Profile:
    g: float
    k_ns: int  # alpha timer
    t_ns: int  # rate increase timer
    bc_bytes: int  # byte counter
    f: int  # fast recovery steps
    rai_bps: float
    rhai_bps: float
    cnp_interval_ns: int
    min_rate_bps: float
    alpha0: float


PAPER = Profile(
    g=1 / 256,
    k_ns=55_000,
    t_ns=55_000,
    bc_bytes=10_000_000,
    f=5,
    rai_bps=40e6,
    rhai_bps=400e6,
    cnp_interval_ns=50_000,
    min_rate_bps=1e6,
    alpha0=1.0,
)
PROFILES = {
    "paper": PAPER,
    "tuned": replace(
        PAPER,
        g=1 / 16,
        k_ns=1_000,
        t_ns=13_750,
        rai_bps=400e6,
        rhai_bps=4e9,
        cnp_interval_ns=10_000,
    ),
    "late": PAPER,  # same end points; the switch starts marking at 75% of the buffer
}
PROFILES["admission"] = PROFILES["tuned"]  # and the target grants what may be sent
PROFILES |= {f"sweep-{kmin}": PAPER for kmin in (5_000, 100_000, 1_000_000, 5_000_000)}


def scale_time(reference_ns: int, rate_bps: int) -> int:
    """A time constant at 40 Gbps, stretched to the lab's link rate (spec Section 2.6)."""
    return reference_ns * REFERENCE_BPS // rate_bps


def scaled(profile: Profile, rate_bps: int) -> Profile:
    """Times get longer and rates smaller by the same factor; bytes and probabilities stay."""

    def rate(reference_bps: float) -> float:
        return reference_bps * rate_bps / REFERENCE_BPS

    return replace(
        profile,
        k_ns=scale_time(profile.k_ns, rate_bps),
        t_ns=scale_time(profile.t_ns, rate_bps),
        cnp_interval_ns=scale_time(profile.cnp_interval_ns, rate_bps),
        rai_bps=rate(profile.rai_bps),
        rhai_bps=rate(profile.rhai_bps),
        min_rate_bps=rate(profile.min_rate_bps),
    )

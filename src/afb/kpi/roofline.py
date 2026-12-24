"""The best possible time of a collective on this fabric (spec Section 2.1)."""

from __future__ import annotations

from afb.collectives.schedule import Scenario
from afb.wire.bth import ICRC, OUTER, PAYLOAD

HEADERS = OUTER + 12 + ICRC


def wire_bytes(message: int) -> int:
    """What a message puts on the link: every frame, plus one RETH and one immediate."""
    packets = -(-message // PAYLOAD)
    return message + packets * HEADERS + 16 + 4


def roofline_s(scn: Scenario, rate_bps: int) -> float:
    """Seconds per iteration without compute time, or the length of a converge run."""
    if scn.collective == "incast":  # the target's downlink carries every byte
        return len(scn.senders) * wire_bytes(scn.bytes) * 8 / rate_bps
    if scn.collective == "converge":
        return scn.duration_ms / 1000
    raise ValueError(f"no roofline for {scn.collective}")

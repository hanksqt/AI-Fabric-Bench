"""The best possible time of a collective on this fabric (spec Section 2.1)."""

from __future__ import annotations

from afb.collectives.schedule import RANKS, Scenario
from afb.wire.bth import ICRC, OUTER, PAYLOAD

HEADERS = OUTER + 12 + ICRC
ACK_FRAME = 62
# One ACK per 32 data frames. It only costs data bandwidth on a NIC that sends both.
ACK_SHARE = ACK_FRAME / (32 * (PAYLOAD + HEADERS) + ACK_FRAME)


def wire_bytes(message: int) -> int:
    """What a message puts on the link: every frame, plus one RETH and one immediate."""
    packets = -(-message // PAYLOAD)
    return message + packets * HEADERS + 16 + 4


def ring_s(nbytes: int, n: int, qps: int, rate_bps: int, acks_share_nic: bool) -> float:
    """2(n - 1) steps in which every rank sends one chunk of nbytes / n."""
    step = qps * wire_bytes(nbytes // n // qps) * 8 / rate_bps
    return 2 * (n - 1) * step / (1 - ACK_SHARE if acks_share_nic else 1)


def roofline_s(scn: Scenario, rate_bps: int) -> float:
    """Seconds per iteration without compute time, or the length of a converge run."""
    q = scn.qps_per_flow
    if scn.collective == "ring_allreduce":
        # In both rings here a GPU that sends data on the fabric receives over NVLink, so its ACKs
        # leave on the other port. The spec's formula assumes they share a NIC, and measured
        # runs beat it by 0.1%, which a bound must not allow.
        return ring_s(scn.bytes, RANKS, q, rate_bps, acks_share_nic=False)
    if scn.collective == "alltoall":  # 6 of 7 chunks leave through the NIC, and ACKs with them
        chunk = q * wire_bytes(scn.bytes // RANKS // q)
        return 6 * chunk * 8 / rate_bps / (1 - ACK_SHARE)
    if scn.collective == "incast":  # the target's downlink carries every byte
        return len(scn.senders) * wire_bytes(scn.bytes) * 8 / rate_bps
    return scn.duration_ms / 1000

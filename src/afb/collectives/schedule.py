"""A scenario as transfers with dependencies. The emulator runs it, the simulator imports it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from afb.dcqcn.profiles import PROFILES

COLLECTIVES = ("ring_allreduce", "alltoall", "incast", "converge")
RANKS = 8  # every GPU of the fabric takes part in a ring or an AllToAll
CC_PROFILES = ("nocc", "nocc-deep", *PROFILES)
SPORT_MODES = ("random", "aware", "worst", "spray")
TRANSPORTS = ("gbn", "rud")  # Go-Back-N as RoCEv2 has it, or unordered delivery (Phase 11)
# QP indexes of single control packets, which are never acknowledged
ADMISSION_QP = 253  # RTS and grants
RESEND_QP = 254  # unordered delivery asks for one PSN
CONTROL_QP = 255  # incast tokens
MS = 1_000_000


@dataclass(frozen=True, slots=True)
class Transfer:
    """One message on one QP, from rank src to rank dst.

    It starts compute_ns after every transfer in deps has completed on the source rank
    (received by it, or sent by it and acknowledged). Without deps the clock starts at t_start.
    """

    id: int
    src: int
    dst: int
    bytes: int
    q: int = 0
    deps: tuple[int, ...] = ()
    iteration: int = 0
    step: int = 0
    compute_ns: int = 0

    @property
    def imm(self) -> int:
        """ImmDt of the last packet, so the receiver can tell which message it got."""
        return self.iteration << 12 | self.step << 4 | self.q & 0xF


@dataclass(frozen=True, slots=True)
class Scenario:
    """scenarios/<id>.yaml with GPU names turned into ranks (spec Section 3.12)."""

    id: str
    collective: str
    cc_profile: str
    bytes: int = 0  # per rank (AllReduce, AllToAll) or per sender (incast)
    iterations: int = 1  # measured ones, after the warm-up
    warmup: int = 0
    compute_ms: int = 0
    order: str = "rail"  # rings only
    qps_per_flow: int = 1
    senders: tuple[int, ...] = ()
    target: int = 0
    joiners: tuple[int, ...] = ()  # converge: these start join_ms later
    join_ms: int = 0
    duration_ms: int = 0
    sport_mode: str = "random"
    transport: str = "gbn"
    oversub: float = 1.0
    seeds: tuple[int, ...] = (1,)

    def __post_init__(self) -> None:
        def need(ok: bool, field: str) -> None:
            if not ok:
                raise ValueError(f"{self.id}: {field} is {getattr(self, field)!r}")

        need(self.collective in COLLECTIVES, "collective")
        need(self.cc_profile in CC_PROFILES, "cc_profile")
        need(self.sport_mode in SPORT_MODES, "sport_mode")
        need(self.transport in TRANSPORTS, "transport")
        need(self.order in ("rail", "flat"), "order")
        need(1 <= self.qps_per_flow <= 16, "qps_per_flow")
        need(self.iterations >= 1, "iterations")
        need(self.warmup >= 0 and self.compute_ms >= 0, "warmup")
        if self.collective == "converge":
            need(self.duration_ms > self.join_ms >= 0, "duration_ms")
        else:
            parts = RANKS * self.qps_per_flow if self.collective != "incast" else 1
            need(self.bytes > 0 and self.bytes % (4 * parts) == 0, "bytes")
        if self.collective in ("incast", "converge"):
            everyone = self.senders + self.joiners
            need(bool(self.senders) and len(set(everyone)) == len(everyone), "senders")
            need(self.target not in everyone, "target")


def ring_order(order: str, ranks: Sequence[int]) -> list[int]:
    """rail turns every second server around, so hops between servers stay on one leaf."""
    return [r ^ (r >> 1 & 1) if order == "rail" else r for r in ranks]


def schedule(scn: Scenario, ranks: Sequence[int], rate_bps: int = 0) -> list[Transfer]:
    """Every transfer of a scenario. On one QP, list order is sending order."""
    out: list[Transfer] = []

    def add(src: int, dst: int, nbytes: int, **rest: int | tuple[int, ...]) -> int:
        out.append(Transfer(len(out), src, dst, nbytes, **rest))  # type: ignore[arg-type]
        return len(out) - 1

    unknown = {*scn.senders, *scn.joiners, scn.target} - set(ranks)
    if unknown:
        raise ValueError(f"{scn.id}: no such ranks {sorted(unknown)}")

    if scn.collective == "converge":
        # One message too long to finish; the agents stop at duration_ms.
        endless = (rate_bps * scn.duration_ms // 8000 // 4096 + 1) * 4096
        for src in scn.senders:
            add(src, scn.target, endless)
        for src in scn.joiners:
            add(src, scn.target, endless, compute_ns=scn.join_ms * MS)
        return out

    if scn.collective in ("ring_allreduce", "alltoall"):
        n, qps = len(ranks), scn.qps_per_flow
        if scn.collective == "ring_allreduce":
            ring = ring_order(scn.order, ranks)
            flows = [(r, ring[(i + 1) % n]) for i, r in enumerate(ring)]
            steps = 2 * (n - 1)
        else:
            flows = [(a, b) for a in ranks for b in ranks if a != b]
            steps = 1
        # What each rank received in the step before. Its next sends wait for all of it.
        got: dict[int, tuple[int, ...]] = dict.fromkeys(ranks, ())
        for i in range(scn.warmup + scn.iterations):
            for step in range(steps):
                now: dict[int, tuple[int, ...]] = dict.fromkeys(ranks, ())
                for src, dst in flows:
                    for q in range(qps):
                        part = add(
                            src,
                            dst,
                            scn.bytes // n // qps,
                            q=q,
                            deps=got[src],
                            iteration=i,
                            step=step,
                            compute_ns=scn.compute_ms * MS if step == 0 else 0,
                        )
                        now[dst] += (part,)
                got = now
        return out

    arrived: tuple[int, ...] = ()
    for i in range(scn.warmup + scn.iterations):
        start: dict[int, tuple[int, ...]] = dict.fromkeys(scn.senders, ())
        if i:
            for dst in scn.senders:
                token = add(
                    scn.target,
                    dst,
                    0,
                    q=CONTROL_QP,
                    deps=arrived,
                    iteration=i,
                    compute_ns=scn.compute_ms * MS,
                )
                start[dst] = (token,)
        arrived = tuple(
            add(src, scn.target, scn.bytes, deps=start[src], iteration=i) for src in scn.senders
        )
    return out

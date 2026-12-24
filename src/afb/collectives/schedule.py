"""A scenario as transfers with dependencies. The emulator runs it, the simulator imports it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

COLLECTIVES = ("incast", "converge")
CC_PROFILES = ("nocc", "nocc-deep", "late", "paper", "tuned")
SPORT_MODES = ("random",)
CONTROL_QP = 255  # incast tokens; single control packets, never acknowledged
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
    senders: tuple[int, ...] = ()
    target: int = 0
    joiners: tuple[int, ...] = ()  # converge: these start join_ms later
    join_ms: int = 0
    duration_ms: int = 0
    sport_mode: str = "random"
    oversub: float = 1.0
    seeds: tuple[int, ...] = (1,)

    def __post_init__(self) -> None:
        def need(ok: bool, field: str) -> None:
            if not ok:
                raise ValueError(f"{self.id}: {field} is {getattr(self, field)!r}")

        need(self.collective in COLLECTIVES, "collective")
        need(self.cc_profile in CC_PROFILES, "cc_profile")
        need(self.sport_mode in SPORT_MODES, "sport_mode")
        need(self.iterations >= 1, "iterations")
        need(self.warmup >= 0 and self.compute_ms >= 0, "warmup")
        if self.collective == "converge":
            need(self.duration_ms > self.join_ms >= 0, "duration_ms")
        else:
            need(self.bytes > 0 and self.bytes % 4 == 0, "bytes")
        if self.collective in ("incast", "converge"):
            everyone = self.senders + self.joiners
            need(bool(self.senders) and len(set(everyone)) == len(everyone), "senders")
            need(self.target not in everyone, "target")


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

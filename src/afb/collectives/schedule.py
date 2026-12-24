"""A scenario as transfers with dependencies. The emulator runs it, the simulator imports it."""

from __future__ import annotations

from dataclasses import dataclass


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
        return self.iteration << 12 | self.step << 4 | self.q

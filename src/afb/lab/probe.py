"""Source ports for the QPs, and later the spines they hash to (spec Section 3.5)."""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable, Mapping

type Qp = tuple[int, int, int]  # (source rank, destination rank, QP index)

FIRST_SPORT = 49152
SPORTS = 16384


def choose_sports(
    mode: str, qps: Iterable[Qp], probe_map: Mapping[tuple[int, int, int], str], seed: int
) -> dict[Qp, int]:
    """One source port per QP, distinct per GPU, the same for the same seed."""
    if mode != "random":
        raise ValueError(f"unknown source port mode {mode!r}")
    rng = random.Random(seed)
    used: dict[int, set[int]] = defaultdict(set)
    chosen = {}
    for qp in qps:
        while (port := FIRST_SPORT + rng.randrange(SPORTS)) in used[qp[0]]:
            pass
        used[qp[0]].add(port)
        chosen[qp] = port
    return chosen

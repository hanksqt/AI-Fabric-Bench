"""Receiver-driven admission: the target hands out the right to send (spec 3.10 item 11).

It keeps the queue in front of a GPU short because at most WINDOW packets are ever on their way
to it, however many senders there are.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Hashable, Iterable

WINDOW = 64  # packets granted and not yet received, over all QPs into one GPU
ROUND = 16  # packets per grant
RTS, GRANT = 1, 2  # RETH address of a control packet on QP 253, so nobody confuses the two

type Key = Hashable
type Grant = tuple[Key, int]  # (QP, it may send every PSN below this one)


class Admission:
    """The granting side of one GPU."""

    def __init__(self, keys: Iterable[Key], window: int = WINDOW, round_: int = ROUND) -> None:
        if not 1 <= round_ <= window:
            raise ValueError(f"a round of {round_} packets does not fit a window of {window}")
        self.window, self.round = window, round_
        self._turns = deque(keys)
        self._demand = dict.fromkeys(self._turns, 0)  # packets announced so far, a PSN
        self._granted = dict.fromkeys(self._turns, 0)
        self.outstanding = 0

    def on_rts(self, key: Key, packets: int) -> list[Grant]:
        """A sender wants to send this many more packets."""
        self._demand[key] += packets
        return self._give()

    def on_received(self, packets: int) -> list[Grant]:
        """This many new packets arrived in order."""
        self.outstanding -= packets
        return self._give()

    def _give(self) -> list[Grant]:
        """One round per QP in turn, as long as the window has room."""
        grants: list[Grant] = []
        while (turn := self._next_in_line()) is not None:
            key, n = turn
            if self.outstanding + n > self.window:
                break  # it stays next in line
            self._turns.rotate(-1 - self._turns.index(key))
            self._granted[key] += n
            self.outstanding += n
            grants.append((key, self._granted[key]))
        return grants

    def _next_in_line(self) -> tuple[Key, int] | None:
        """The first QP after the last one served that waits for packets, and how many."""
        for key in self._turns:
            if n := min(self._demand[key] - self._granted[key], self.round):
                return key, n
        return None

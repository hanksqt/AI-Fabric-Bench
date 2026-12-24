"""Notification point: when a marked packet makes the receiver send a CNP."""

from __future__ import annotations


class DcqcnNp:
    def __init__(self, interval_ns: int) -> None:
        self.interval_ns = interval_ns
        self.last_ns: int | None = None

    def on_ce(self, now_ns: int) -> bool:
        """True for the first marked packet of a QP, then at most once per interval."""
        if self.last_ns is not None and now_ns - self.last_ns < self.interval_ns:
            return False
        self.last_ns = now_ns
        return True

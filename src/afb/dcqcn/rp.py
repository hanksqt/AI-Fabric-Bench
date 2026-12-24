"""Reaction point: the sending rate of one QP.

Timers are lazy: an expiry is applied when something next looks at the state. The order of the
floating point operations is part of the contract with the C simulator, so keep it.
"""

from __future__ import annotations

from afb.dcqcn.profiles import Profile


class DcqcnRp:
    def __init__(self, profile: Profile, line_bps: float) -> None:
        self.p = profile
        self.line = float(line_bps)
        self.rc = self.rt = self.line
        self.alpha = profile.alpha0
        self.t_count = self.b_count = 0
        self.bytes_since = 0
        self.last_cnp_ns: int | None = None  # no timer runs before the first CNP
        self.next_k_ns = self.next_t_ns = 0

    def _advance(self, now_ns: int) -> None:
        """Apply every timer that expired strictly before now, alpha first on a tie."""
        if self.last_cnp_ns is None:
            return
        while min(self.next_k_ns, self.next_t_ns) < now_ns:
            if self.next_k_ns <= self.next_t_ns:
                self.alpha *= 1 - self.p.g
                self.next_k_ns += self.p.k_ns
            else:
                self.t_count += 1
                self._increase()
                self.next_t_ns += self.p.t_ns

    def _increase(self) -> None:
        p = self.p
        if self.t_count < p.f and self.b_count < p.f:
            pass  # fast recovery: halve the distance to the old rate
        elif self.t_count > p.f and self.b_count > p.f:
            steps = min(self.t_count, self.b_count) - p.f
            self.rt = min(self.line, self.rt + steps * p.rhai_bps)
        else:
            self.rt = min(self.line, self.rt + p.rai_bps)
        self.rc = min(self.line, (self.rt + self.rc) / 2)

    def on_cnp(self, now_ns: int) -> None:
        self._advance(now_ns)
        p = self.p
        self.rt = self.rc
        self.rc = max(self.rc * (1 - self.alpha / 2), p.min_rate_bps)
        self.alpha = (1 - p.g) * self.alpha + p.g
        self.t_count = self.b_count = 0
        self.bytes_since = 0
        self.last_cnp_ns = now_ns
        self.next_k_ns = now_ns + p.k_ns
        self.next_t_ns = now_ns + p.t_ns

    def on_sent(self, nbytes: int, now_ns: int) -> None:
        if self.last_cnp_ns is None:
            return
        self._advance(now_ns)
        self.bytes_since += nbytes
        while self.bytes_since >= self.p.bc_bytes:
            self.bytes_since -= self.p.bc_bytes
            self.b_count += 1
            self._increase()

    def rate_bps(self, now_ns: int) -> float:
        self._advance(now_ns)
        return self.rc

    def state(self) -> tuple[float, float, float, int]:
        """(rc, rt, alpha, t_count) as of the last call that carried a time."""
        return self.rc, self.rt, self.alpha, self.t_count

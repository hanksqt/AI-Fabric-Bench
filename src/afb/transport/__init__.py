"""RC queue pairs with Go-Back-N. Pure state machines: events in, packets out, no sockets."""

from __future__ import annotations

from dataclasses import dataclass

from afb.wire.bth import ICRC, OUTER, Headers, ext_len


@dataclass(frozen=True, slots=True)
class OutPacket:
    """A packet to send. Control packets go in the strict priority class (DSCP 48)."""

    headers: Headers
    payload_len: int
    control: bool = False

    @property
    def frame_bytes(self) -> int:
        """Size on the wire from the Ethernet header to the ICRC, which is what HTB counts."""
        return OUTER + 12 + ext_len(self.headers.bth.opcode) + self.payload_len + ICRC

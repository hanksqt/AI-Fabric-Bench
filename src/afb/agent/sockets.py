"""UDP sockets that put RoCEv2-shaped IP packets on the wire (spec Section 3.7 item 1)."""

from __future__ import annotations

import socket

from afb.wire.bth import ROCE_PORT

# Python's socket module lacks some of these; the fallbacks are the Linux values.
SO_NO_CHECK = getattr(socket, "SO_NO_CHECK", 11)
SO_SNDBUFFORCE = getattr(socket, "SO_SNDBUFFORCE", 32)
SO_RCVBUFFORCE = getattr(socket, "SO_RCVBUFFORCE", 33)
IP_MTU_DISCOVER = getattr(socket, "IP_MTU_DISCOVER", 10)
IP_RECVERR = getattr(socket, "IP_RECVERR", 11)
IP_PMTUDISC_DO = getattr(socket, "IP_PMTUDISC_DO", 2)

TOS_DATA = 0x6A  # DSCP 26, ECT(0)
TOS_CONTROL = 0xC0  # DSCP 48, not ECT

SEND_BUFFER = 128 * 1024
RECEIVE_BUFFER = 8 * 1024 * 1024


def qp_socket(local_ip: str, sport: int, tos: int = TOS_DATA) -> socket.socket:
    """An unconnected sender socket: DF set, IP ID 0, UDP checksum 0, as a RoCE NIC sends."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, IP_MTU_DISCOVER, IP_PMTUDISC_DO)
    s.setsockopt(socket.SOL_SOCKET, SO_NO_CHECK, 1)
    s.setsockopt(socket.SOL_SOCKET, SO_SNDBUFFORCE, SEND_BUFFER)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
    s.bind((local_ip, sport))
    return s


def rx_socket() -> socket.socket:
    """The one receive socket of a GPU: every RoCEv2 packet arrives on UDP port 4791."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, SO_RCVBUFFORCE, RECEIVE_BUFFER)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_RECVTOS, 1)
    s.bind(("0.0.0.0", ROCE_PORT))
    return s

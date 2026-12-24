"""The answer to a path probe, as Linux puts it on the socket's error queue."""

import io
import json
import socket
import struct

import pytest

from afb.agent import probe
from afb.agent.probe import answer

IP_RECVERR = 11


class Queue:
    """One message on the error queue: struct sock_extended_err, then the offender's address."""

    def __init__(self, origin, icmp_type, code, offender="10.1.2.1"):
        self.data = struct.pack("=IBBBBII", 113, origin, icmp_type, code, 0, 0, 0)
        self.data += struct.pack("=HH4s8x", socket.AF_INET, 0, socket.inet_aton(offender))

    def recvmsg(self, size, control, flags):
        assert flags == socket.MSG_ERRQUEUE
        return b"AFBPROBE", [(socket.IPPROTO_IP, IP_RECVERR, self.data)], flags, ("", 0)


def test_time_exceeded_names_the_router_that_sent_it():
    assert answer(Queue(2, 11, 0)) == "10.1.2.1"


@pytest.mark.parametrize(
    ("origin", "icmp_type", "code"),
    [(2, 3, 3), (2, 3, 1), (2, 11, 1), (1, 11, 0)],
    ids=["port unreachable", "host unreachable", "reassembly timeout", "local error"],
)
def test_any_other_error_is_not_an_answer(origin, icmp_type, code):
    assert answer(Queue(origin, icmp_type, code)) is None


def run_main(monkeypatch, wanted, silent=()):
    """main() with a clock that only moves when it sleeps. Returns (exit code, probes by time)."""
    clock, sent = [0.0], []

    def fake_probe(src_ip, batch):
        sent.extend((clock[0], port) for _, port in batch)
        return {key: "10.0.0.1" for key in batch if key[1] not in silent}

    monkeypatch.setattr(probe, "probe", fake_probe)
    monkeypatch.setattr(probe.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(probe.sys, "argv", ["probe", "10.1.0.1"])
    monkeypatch.setattr(probe.sys, "stdin", io.StringIO(json.dumps(wanted)))
    return probe.main(), sent


def test_eight_gpus_stay_below_what_a_spine_may_answer(monkeypatch, capsys):
    """Linux sends at most 1000 ICMP errors per second and node, 50 at once."""
    code, sent = run_main(monkeypatch, [["10.2.0.1", 50000 + i] for i in range(96)])
    assert code == 0 and len(json.loads(capsys.readouterr().out)) == 96
    for start, _ in sent:
        for window in (0.0, 0.1, 0.2):
            per_gpu = sum(start <= at <= start + window for at, _ in sent)
            assert per_gpu * 8 / 4 <= 50 + 1000 * window


def test_ports_without_an_answer_are_named(monkeypatch, capsys):
    code, _ = run_main(monkeypatch, [["10.2.0.1", 50000], ["10.2.0.1", 50001]], silent={50001})
    assert code == 1
    assert "10.2.0.1 port 50001" in capsys.readouterr().err

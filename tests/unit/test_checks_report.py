"""The check output format and exit codes that every phase relies on (spec Section 5)."""

import subprocess

import pytest

from afb import LabNotReady
from afb.checks import p3
from afb.checks.report import run_checks


def run(checks, capsys):
    code = run_checks("p0", checks)
    return code, capsys.readouterr().out.splitlines()


def test_all_passing_prints_each_item_then_the_count_and_exits_0(capsys):
    code, out = run([("a.b", lambda: (True, "fine")), ("c", lambda: (True, "ok"))], capsys)
    assert out == ["PASS a.b: fine", "PASS c: ok", "check-p0: PASS (2/2)"]
    assert code == 0


def test_one_failure_fails_the_phase_and_exits_1(capsys):
    code, out = run([("a", lambda: (True, "x")), ("b", lambda: (False, "y"))], capsys)
    assert out == ["PASS a: x", "FAIL b: y", "check-p0: FAIL (1/2)"]
    assert code == 1


def test_info_lines_are_printed_but_never_counted(capsys):
    code, out = run([("a", lambda: (None, "note")), ("b", lambda: (True, "y"))], capsys)
    assert out == ["INFO a: note", "PASS b: y", "check-p0: PASS (1/1)"]
    assert code == 0


def test_a_crashing_check_is_a_failure_and_the_rest_still_run(capsys):
    def crash():
        raise ValueError("bad output")

    code, out = run([("a", crash), ("b", lambda: (True, "y"))], capsys)
    assert out == ["FAIL a: ValueError: bad output", "PASS b: y", "check-p0: FAIL (1/2)"]
    assert code == 1


def test_lab_not_deployed_stops_and_exits_2(capsys):
    def missing():
        raise LabNotReady("clab-afb-leaf0 is not running")

    code, out = run([("a", missing), ("b", lambda: (True, "never reached"))], capsys)
    assert out == ["FAIL a: lab not ready: clab-afb-leaf0 is not running", "check-p0: FAIL (0/1)"]
    assert code == 2


def test_no_checks_is_not_a_pass(capsys):
    code, out = run([], capsys)
    assert out == ["check-p0: FAIL (0/0)"]
    assert code == 1


@pytest.mark.parametrize("detail", ["two\nlines", "tail\n"])
def test_a_check_always_prints_exactly_one_line(detail, capsys):
    _, out = run([("a", lambda: (True, detail))], capsys)
    assert len(out) == 2


@pytest.mark.parametrize(
    ("code", "said", "ok"),
    [
        (0, "34 passed in 0.10s", True),
        (0, "39 passed in 0.10s", True),  # a later phase added some
        (0, "33 passed, 1 skipped in 0.10s", False),
        (0, "4 passed, 34 deselected in 0.10s", False),
        (1, "1 failed, 34 passed in 0.10s", False),
        (5, "no tests ran in 0.01s", False),
    ],
)
def test_a_check_insists_on_how_many_unit_tests_passed(monkeypatch, code, said, ok):
    done = subprocess.CompletedProcess([], code, stdout=said, stderr="")
    monkeypatch.setattr(p3.subprocess, "run", lambda *a, **k: done)
    assert p3.pytest_passes("tests/unit/test_x.py", 34) is ok

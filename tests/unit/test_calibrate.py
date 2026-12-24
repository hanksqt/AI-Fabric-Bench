"""Choosing the link rate: halve until every test passes, never below 25 Mbit/s."""

import json

import pytest

from afb.lab import calibrate


@pytest.fixture
def runs(tmp_path, monkeypatch):
    (tmp_path / "machine.json").write_text('{"initial_rate_bps": 100000000}')
    monkeypatch.setattr(calibrate, "RUNS", tmp_path)
    monkeypatch.setattr(calibrate, "FILE", tmp_path / "calibration.json")
    monkeypatch.delenv("AFB_RATE_BPS", raising=False)
    return tmp_path


def passes_at(limit):
    return lambda fabric, rate, run_id: {"cpu": (rate <= limit, "x"), "accuracy": (True, "y")}


@pytest.mark.parametrize(
    ("limit", "rate", "tried", "passed"),
    [
        (100_000_000, 100_000_000, 1, True),
        (50_000_000, 50_000_000, 2, True),
        (25_000_000, 25_000_000, 3, True),
        (0, 25_000_000, 3, False),
    ],
)
def test_rate_is_halved_until_all_tests_pass(runs, limit, rate, tried, passed):
    report = calibrate.calibrate(measure=passes_at(limit))
    assert (report["rate_bps"], report["passed"], len(report["attempts"])) == (rate, passed, tried)
    assert json.loads((runs / "calibration.json").read_text())["rate_bps"] == rate
    assert calibrate.current_rate() == rate


def test_ci_override_beats_the_calibrated_rate(runs, monkeypatch):
    calibrate.calibrate(measure=passes_at(100_000_000))
    monkeypatch.setenv("AFB_RATE_BPS", "25000000")
    assert calibrate.current_rate() == 25_000_000


def test_no_calibration_is_an_error_not_a_default(runs):
    with pytest.raises(RuntimeError, match="make calibrate"):
        calibrate.current_rate()

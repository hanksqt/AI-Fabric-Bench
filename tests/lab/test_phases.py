"""uv run pytest -m lab: the same phase checks make check-pN runs, against the deployed fabric."""

import pytest

from afb.checks.__main__ import main, phases


@pytest.mark.lab
@pytest.mark.timeout(1800)
@pytest.mark.parametrize("phase", phases())
def test_phase_check_passes(phase):
    assert main([phase]) == 0

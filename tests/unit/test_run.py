"""The job runner: job files out, results in, and no result ever taken from an older run."""

import json
import subprocess
import sys

import pytest

from afb.collectives.schedule import Transfer
from afb.lab.gen import load_fabric
from afb.orchestrate import run

RATE = 100_000_000


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "RUNS", tmp_path)
    fabric = load_fabric()
    transfers = [Transfer(0, 0, 2, 4096)]
    qps = run.qp_table(fabric, transfers, RATE, lambda s, d, q: 50_000)
    return fabric, run.make_job("job", transfers, qps, RATE, limit_s=1)


def agent_that(code):
    """Stands in for docker exec: a local process running this code."""

    def start(node, module, *argv):
        cmd = [sys.executable, "-c", code]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    return start


def test_a_dead_agent_is_an_error_even_if_an_older_run_left_a_result(job, tmp_path, monkeypatch):
    fabric, body = job
    (tmp_path / "job").mkdir()
    for rank in (0, 2):
        (tmp_path / "job" / f"rank{rank}.json").write_text(json.dumps({"rank": rank, "errors": []}))
    monkeypatch.setattr(run, "start_module", agent_that("import sys; sys.exit('killed')"))
    results = run.execute(fabric, body)
    assert {r: x["errors"] for r, x in results.items()} == {
        0: ["no result file: killed"],
        2: ["no result file: killed"],
    }


def test_nvlink_is_used_inside_a_server_and_the_fabric_between_servers():
    fabric = load_fabric()
    transfers = [Transfer(0, 0, 1, 4096), Transfer(1, 0, 2, 4096)]
    near, far = run.qp_table(fabric, transfers, RATE, lambda s, d, q: 50_000 + d)
    assert (near["src_ip"], near["dst_ip"], near["line_bps"]) == ("10.3.0.0", "10.3.0.1", 2 * RATE)
    assert (far["src_ip"], far["dst_ip"], far["line_bps"]) == ("10.2.0.1", "10.2.0.3", RATE)
    assert (far["qpn"], far["peer_qpn"], far["sport"]) == (0x100200, 0x102000, 50_002)


def test_the_retransmission_timeout_scales_with_the_link_rate():
    assert run.scale_time(run.RTO_REFERENCE_NS, 100_000_000) == 100_000_000  # spec 3.9: 100 ms

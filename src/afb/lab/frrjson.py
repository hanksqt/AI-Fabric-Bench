"""Run commands inside containerlab nodes, and FRR show commands as parsed JSON.

Copied from Routing-Lab-as-Code verify/frrjson.py, commit
5c5ff3c7fd1d42038e2679770b93d73418903764. Changed: DEFAULT_LAB is afb, docker_exec is
public, accepts standard input and raises LabNotReady itself, LabNotReady lives in afb,
and the ping helper takes the interface.

One environment note that shapes this module: the FRR image ships no
/etc/frr/vtysh.conf, and without it every vtysh invocation writes two warnings
to stderr. The lab ships that file per node, so stderr stays empty and any
stderr output here is a genuine error worth surfacing.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterable, Sequence
from typing import Any

from afb import LabNotReady

DEFAULT_LAB = "afb"
DEFAULT_TIMEOUT = 15

# Substrings docker uses when the container simply is not there. These mean
# "the lab is not deployed", which is a different failure from "a check failed".
_MISSING_MARKERS = (
    "no such container",
    "no such object",
    "is not running",
    "cannot connect to the docker daemon",
)


class NodeCommandError(RuntimeError):
    """The command reached the node but did not succeed."""


def container_name(node: str) -> str:
    """containerlab names runtime containers clab-<lab>-<node>."""
    return f"clab-{DEFAULT_LAB}-{node}"


def docker_exec(
    node: str, argv: Sequence[str], timeout: float = DEFAULT_TIMEOUT, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command in a node. A non-zero exit is returned, a missing container raises."""
    cmd = ["docker", "exec", *(["-i"] if stdin is not None else []), container_name(node), *argv]
    try:
        out = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:  # docker itself is absent
        raise LabNotReady(f"docker not found on PATH: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise NodeCommandError(f"{node}: {' '.join(argv)} timed out after {timeout}s") from exc
    if out.returncode != 0 and any(m in out.stderr.lower() for m in _MISSING_MARKERS):
        raise LabNotReady(f"{container_name(node)}: {out.stderr.strip()}")
    return out


def output(node: str, argv: Sequence[str], timeout: float = DEFAULT_TIMEOUT) -> str:
    """The standard output of a command that must succeed."""
    out = docker_exec(node, argv, timeout)
    if out.returncode != 0:
        raise NodeCommandError(f"{node}: {' '.join(argv)}: {out.stderr.strip()}")
    return out.stdout


def show(node: str, command: str) -> dict[str, Any]:
    """The parsed JSON of `<command> json` in vtysh on this node."""
    body = output(node, ["vtysh", "-c", f"{command} json"]).strip()
    try:
        # A command that prints nothing is often just an empty table.
        parsed: dict[str, Any] = json.loads(body or "{}")
    except json.JSONDecodeError as exc:
        raise NodeCommandError(f"{node}: {command}: not JSON: {body[:200]}") from exc
    return parsed


def ping(node: str, dest: str, interface: str, count: int = 2, wait: int = 1) -> bool:
    argv = ["ping", "-c", str(count), "-W", str(wait), "-I", interface, dest]
    return docker_exec(node, argv, timeout=count * wait + 10).returncode == 0


def require_nodes(nodes: Iterable[str]) -> None:
    """Fail fast with LabNotReady if any expected container is absent."""
    try:
        listing = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            timeout=DEFAULT_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise LabNotReady(f"cannot query docker: {exc}") from exc
    if listing.returncode != 0:
        raise LabNotReady(f"cannot query docker: {listing.stderr.strip()}")

    running = set(listing.stdout.split())
    missing = [container_name(n) for n in nodes if container_name(n) not in running]
    if missing:
        raise LabNotReady(f"not running: {', '.join(missing)} (deploy first: make deploy)")

"""Phase 0: what the machine can do, and that the repo rules are in place."""

from __future__ import annotations

import gzip
import json
import os
import platform
import re
import stat
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

from afb import ROOT, RUNS
from afb.checks.report import Check

CONTAINERLAB = "0.83.0"
UV = "0.14.0"
PYTHON = "3.14.11"
QDISC_MODULES = {
    "sch_htb": "NET_SCH_HTB",
    "sch_red": "NET_SCH_RED",
    "sch_tbf": "NET_SCH_TBF",
    "sch_netem": "NET_SCH_NETEM",
    "sch_prio": "NET_SCH_PRIO",
    "cls_u32": "NET_CLS_U32",
}


def sh(*argv: str) -> str:
    """Output of a command, or an empty string when it is missing or fails."""
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd=ROOT)
    except FileNotFoundError:
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def find(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.M)
    return m.group(1) if m else ""


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


@cache
def kernel_config() -> dict[str, str]:
    path = Path("/proc/config.gz")
    if not path.exists():
        return {}
    text = gzip.decompress(path.read_bytes()).decode()
    return dict(re.findall(r"^CONFIG_(\w+)=(\S+)", text, re.M))


@cache
def facts() -> dict[str, Any]:
    """Everything recorded about this machine; also saved to runs/machine.json."""
    cpus = os.cpu_count() or 0
    config = kernel_config()
    return {
        "cpus": cpus,
        "cpu_model": find(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text()),
        "mem_gib": round(
            int(find(r"MemTotal:\s*(\d+)", Path("/proc/meminfo").read_text())) / 2**20, 1
        ),
        "kernel": platform.release(),
        "os": platform.freedesktop_os_release()["PRETTY_NAME"],
        "kernel_config": {
            k: config.get(k, "not set")
            for k in [*QDISC_MODULES.values(), "IP_ROUTE_MULTIPATH", "VETH", "INFINIBAND"]
        },
        "docker": sh("docker", "version", "--format", "{{.Server.Version}}"),
        "docker_os": sh("docker", "info", "--format", "{{.OperatingSystem}}"),
        "containerlab": find(r"version:\s*(\S+)", sh("containerlab", "version")),
        "tshark": find(r"^TShark \(Wireshark\) (\d+\.\d+\.\d+)", sh("tshark", "--version")),
        "gcc": sh("gcc", "-dumpfullversion"),
        "uv": find(r"^uv (\S+)", sh("uv", "--version")),
        "python": platform.python_version(),
        "initial_rate_bps": 100_000_000 if cpus >= 8 else 50_000_000 if cpus >= 4 else 25_000_000,
    }


def cpus() -> tuple[bool, str]:
    n = facts()["cpus"]
    return n >= 4, f"{n} logical CPUs (need >= 4)"


def mem() -> tuple[bool, str]:
    gib = facts()["mem_gib"]
    return gib >= 8, f"{gib} GiB (need >= 8)"


def kernel_version() -> tuple[bool, str]:
    release = facts()["kernel"]
    kind = "WSL2" if "microsoft" in release.lower() else "not WSL"
    # 4.12 is the first kernel with 5-tuple multipath hashing (hash policy 1).
    return version_tuple(release) >= (4, 12), f"{release.split('-')[0]} {kind}"


def qdiscs() -> tuple[bool, str]:
    missing = [
        module
        for module, option in QDISC_MODULES.items()
        if kernel_config().get(option) != "y" and not sh("modinfo", "-n", module)
    ]
    if missing:
        return False, f"missing {' '.join(missing)} (Appendix A: wsl --update, restart WSL)"
    return True, f"{' '.join(QDISC_MODULES)} present (built in or module)"


def multipath() -> tuple[bool, str]:
    value = facts()["kernel_config"]["IP_ROUTE_MULTIPATH"]
    return value == "y", f"CONFIG_IP_ROUTE_MULTIPATH={value}"


def hash_seed() -> tuple[None, str]:
    if Path("/proc/sys/net/ipv4/fib_multipath_hash_seed").exists():
        return None, "fib_multipath_hash_seed present (leaves pin it to 2026 in Phase 1)"
    return None, "fib_multipath_hash_seed absent; leaves skip it and probes still find every path"


def rdma() -> tuple[None, str]:
    value = facts()["kernel_config"]["INFINIBAND"]
    if value == "not set":
        return None, "CONFIG_INFINIBAND not set, no Soft-RoCE"
    return None, f"CONFIG_INFINIBAND={value}; Soft-RoCE may be possible, design unchanged (D1)"


def docker() -> tuple[bool, str]:
    version, system = facts()["docker"], facts()["docker_os"]
    if "Docker Desktop" in system:
        return False, (
            "Docker Desktop: install Docker Engine inside WSL Ubuntu and turn off WSL "
            "integration for this distro in Docker Desktop"
        )
    return bool(version), f"{version} native engine on {system}" if version else "no Docker server"


def containerlab() -> tuple[bool, str]:
    version = facts()["containerlab"]
    if version != CONTAINERLAB:
        return False, f"found {version or 'none'}, need {CONTAINERLAB} (Phase 0 step 4.4)"
    st = os.stat(sh("which", "containerlab"))
    if not (st.st_uid == 0 and st.st_mode & stat.S_ISUID):
        return False, f"{version}, but the binary is not SUID root"
    if "clab_admins" not in sh("id", "-nG").split():
        return False, f"{version}, but this login is not in clab_admins (Phase 0 step 4.3)"
    return True, f"{version}, SUID root, user in clab_admins"


def tshark() -> tuple[bool, str]:
    version = facts()["tshark"]
    if not version:
        return False, "not found: sudo apt-get install -y tshark"
    return version_tuple(version) >= (4, 2, 2), (
        f"TShark (Wireshark) {version} (need 4.2.2 or newer)"
    )


def gcc() -> tuple[bool, str]:
    version = facts()["gcc"]
    return bool(version), version or "not found: sudo apt-get install -y build-essential"


def uv() -> tuple[bool, str]:
    version, python = facts()["uv"], facts()["python"]
    synced = subprocess.run(
        ["uv", "sync", "--locked", "--check"], capture_output=True, text=True, cwd=ROOT
    )
    clean = synced.returncode == 0
    ok = version == UV and python == PYTHON and clean
    return ok, f"{version}, Python {python}, uv sync {'clean' if clean else 'NOT clean'}"


def claude_md() -> tuple[bool, str]:
    ignored = sh("git", "check-ignore", "-v", "CLAUDE.md").startswith(".gitignore:")
    in_history = sh("git", "log", "--all", "--oneline", "--", "CLAUDE.md")
    tracked = bool(sh("git", "ls-files", "CLAUDE.md") or in_history)
    if ignored and not tracked:
        return True, "CLAUDE.md ignored by .gitignore and not tracked"
    return False, f"CLAUDE.md ignored by .gitignore: {ignored}, tracked or in history: {tracked}"


def initial_rate() -> tuple[bool, str]:
    RUNS.mkdir(exist_ok=True)
    path = RUNS / "machine.json"
    path.write_text(json.dumps(facts(), indent=2) + "\n")
    rate = json.loads(path.read_text())["initial_rate_bps"]
    return rate > 0, f"{rate // 10**6} Mbit/s written to runs/machine.json"


CHECKS: list[Check] = [
    ("machine.cpus", cpus),
    ("machine.mem", mem),
    ("kernel.version", kernel_version),
    ("kernel.qdiscs", qdiscs),
    ("kernel.multipath", multipath),
    ("kernel.hash_seed", hash_seed),
    ("kernel.rdma", rdma),
    ("docker", docker),
    ("containerlab", containerlab),
    ("tshark", tshark),
    ("gcc", gcc),
    ("uv", uv),
    ("git.claude_md", claude_md),
    ("rate.initial", initial_rate),
]

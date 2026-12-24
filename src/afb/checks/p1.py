"""Phase 1: the fabric is up, routed by eBGP with 4-way ECMP, and nothing was set by hand."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import cache

from afb import ROOT
from afb.checks.report import Check
from afb.lab import checks_bgp, frrjson
from afb.lab.gen import HASH_SEED, Fabric, load_fabric, stale_files

CONVERGE_S = 90


@cache
def fabric() -> Fabric:
    return load_fabric()


def parallel[T, R](fn: Callable[[T], R], items: Iterable[T]) -> list[R]:
    with ThreadPoolExecutor(16) as pool:
        return list(pool.map(fn, items))


def docker(*argv: str) -> str:
    return subprocess.run(["docker", *argv], capture_output=True, text=True).stdout.strip()


def images() -> tuple[bool, str]:
    built = list(fabric().images.values())
    missing = [i for i in built if not docker("image", "inspect", "--format", "{{.Id}}", i)]
    if missing:
        return False, f"{' '.join(missing)} not built (make images)"
    lock = (ROOT / "images/images.lock").read_text()
    for dockerfile in sorted((ROOT / "images").glob("*/Dockerfile")):
        base = dockerfile.read_text().split()[1]
        digest = docker("image", "inspect", "--format", "{{index .RepoDigests 0}}", base)
        if not digest or f"{base} {digest}\n" not in lock:
            return False, f"{base}: digest {digest or 'unknown'} is not in images/images.lock"
    return True, f"{' and '.join(built)} present, digests in images/images.lock"


def gen() -> tuple[bool, str]:
    stale = stale_files()
    if stale:
        return False, f"run make gen, these differ: {' '.join(stale)}"
    return True, "regenerated lab files match the committed ones"


def nodes() -> tuple[bool, str]:
    names = fabric().nodes
    frrjson.require_nodes(names)
    containers = [frrjson.container_name(n) for n in names]
    flags = docker("inspect", "-f", "{{.HostConfig.Privileged}}", *containers).split()
    n = len(names)
    return flags == ["true"] * n, f"{n}/{n} running, {flags.count('true')}/{n} privileged"


def binds() -> tuple[bool, str]:
    probe = (
        "test -r /afb/src/afb/__init__.py && ! touch /afb/src/x 2>/dev/null"
        " && f=/afb-run/.probe-$(hostname) && touch $f && rm $f"
    )
    names = fabric().nodes
    bad = [
        n
        for n, out in zip(
            names,
            parallel(lambda n: frrjson.docker_exec(n, ["sh", "-c", probe]), names),
            strict=True,
        )
        if out.returncode != 0
    ]
    total = len(names)
    detail = f"/afb/src (read-only) and /afb-run mounted in {total - len(bad)}/{total} containers"
    return not bad, " ".join([detail, *bad])


def sysctls() -> tuple[bool, str]:
    base = "net.ipv4."
    rp = {f"{base}conf.all.rp_filter": "0", f"{base}conf.default.rp_filter": "0"}
    switch = {
        f"{base}ip_forward": "1",
        f"{base}fib_multipath_hash_policy": "1",
        f"{base}icmp_ratelimit": "0",
        f"{base}icmp_errors_use_inbound_ifaddr": "1",
        **rp,
    }
    f = fabric()
    leaves = [s.name for s in f.leaves]
    # A kernel before 6.11 has no seed sysctl; the leaf skips it (spec Section 3.5).
    has_seed = (
        frrjson.docker_exec(
            leaves[0], ["test", "-e", "/proc/sys/net/ipv4/fib_multipath_hash_seed"]
        ).returncode
        == 0
    )
    wanted = {n: dict(switch) for n in f.switches} | {g.name: dict(rp) for g in f.gpus}
    if has_seed:
        for leaf in leaves:
            wanted[leaf][f"{base}fib_multipath_hash_seed"] = str(HASH_SEED)

    def wrong(node: str) -> list[str]:
        got = frrjson.output(node, ["sysctl", "-n", *wanted[node]]).split()
        pairs = zip(wanted[node].items(), got, strict=True)
        return [f"{node}:{key}={value}" for (key, want), value in pairs if value != want]

    bad = [line for lines in parallel(wrong, wanted) for line in lines]
    if bad:
        return False, " ".join(bad)
    s, k = len(f.switches), len(leaves)
    seed = f"hash_seed={HASH_SEED} on {k}/{k} leaves" if has_seed else "no hash_seed sysctl here"
    return True, f"hash_policy=1 icmp_ratelimit=0 inbound_ifaddr=1 on {s}/{s} switches, {seed}"


def expected_peers() -> dict[str, list[str]]:
    f = fabric()
    peers = {s.name: [k.leaf_ip for k in f.spine_ports(s.name)] for s in f.spines}
    return peers | {s.name: [k.spine_ip for k in f.leaf_ports(s.name)[0]] for s in f.leaves}


def remote_prefixes() -> list[tuple[str, str]]:
    """(leaf, prefix) for every GPU link that sits behind the other leaf."""
    f = fabric()
    return [(s.name, f"{g.leaf_ip}/31") for s in f.leaves for g in f.gpus if g.leaf != s.name]


def bgp_states() -> dict[str, tuple[bool, str]]:
    peers = expected_peers()
    summaries = parallel(lambda n: frrjson.show(n, "show ip bgp summary"), peers)
    return {
        n: checks_bgp.bgp_established(s, peers[n]) for n, s in zip(peers, summaries, strict=True)
    }


def widths() -> tuple[list[int], list[int]]:
    """Next hops per remote prefix, as zebra sees them and as the kernel holds them."""
    leaves = [s.name for s in fabric().leaves]
    zebra = {n: frrjson.show(n, "show ip route") for n in leaves}
    kernel = {n: json.loads(frrjson.output(n, ["ip", "-j", "route", "show"])) for n in leaves}
    wanted = remote_prefixes()
    return (
        [checks_bgp.ecmp_width(zebra[n], p) for n, p in wanted],
        [checks_bgp.kernel_multipath_width(kernel[n], p) for n, p in wanted],
    )


@cache
def converged() -> tuple[dict[str, tuple[bool, str]], tuple[list[int], list[int]]]:
    """Poll until BGP and ECMP look right or the time is up; return the last state seen."""
    deadline = time.monotonic() + CONVERGE_S
    while True:
        states, width = bgp_states(), widths()
        good = all(ok for ok, _ in states.values()) and set(width[0] + width[1]) == {4}
        if good or time.monotonic() > deadline:
            return states, width
        time.sleep(1)


def bgp_leaves() -> tuple[bool, str]:
    states = {s.name: converged()[0][s.name] for s in fabric().leaves}
    detail = " and ".join(f"{n} {d.replace(' Established', '', 1)}" for n, (_, d) in states.items())
    return all(ok for ok, _ in states.values()), f"{detail} sessions Established"


def bgp_spines() -> tuple[bool, str]:
    states = {s.name: converged()[0][s.name] for s in fabric().spines}
    bad = [f"{n} {detail}" for n, (ok, detail) in states.items() if not ok]
    total = len(states)
    detail = f"{total - len(bad)}/{total} spines with 2/2 sessions Established"
    return not bad, " ".join([detail, *bad])


def ecmp_zebra() -> tuple[bool, str]:
    got = converged()[1][0]
    ok, n = got.count(4), len(got)
    return ok == n, f"{ok}/{n} remote GPU prefixes have 4 next hops on their remote leaf"


def ecmp_kernel() -> tuple[bool, str]:
    got = converged()[1][1]
    ok, n = got.count(4), len(got)
    return ok == n, f"{ok}/{n} remote GPU prefixes installed with 4 kernel next hops"


def reach_fabric() -> tuple[bool, str]:
    gpus = fabric().gpus
    pairs = [(a, b) for a in gpus for b in gpus if a != b]
    ok = parallel(lambda p: frrjson.ping(p[0].name, p[1].ip, "eth1"), pairs)
    bad = [f"{a.name}->{b.name}" for (a, b), good in zip(pairs, ok, strict=True) if not good]
    detail = f"{ok.count(True)}/{len(pairs)} GPU pairs answer ping over eth1"
    return not bad, " ".join([detail, *bad])


def reach_nvlink() -> tuple[bool, str]:
    f = fabric()
    ok = parallel(lambda n: frrjson.ping(n.a, f.gpu(n.b).nvlink_ip, n.a_if), f.nvlinks)
    return all(ok), f"{ok.count(True)}/{len(ok)} NVLink pairs answer ping over eth2"


def offloads() -> tuple[bool, str]:
    """GRO is off where packets are measured, and on where it keeps a flow in order (gen.py)."""

    def right(port: tuple[str, str, str]) -> bool:
        node, dev, want = port
        return f"generic-receive-offload: {want}" in frrjson.output(node, ["ethtool", "-k", dev])

    f = fabric()
    gpus = [(g.name, dev, "off") for g in f.gpus for dev in ("eth1", "eth2")]
    switches = [(k.leaf, k.leaf_if, "on") for k in f.fabric_links]
    switches += [(k.spine, k.spine_if, "on") for k in f.fabric_links]
    switches += [(g.leaf, g.leaf_if, "on") for g in f.gpus]
    off, on = parallel(right, gpus), parallel(right, switches)
    masks = parallel(
        lambda p: frrjson.output(p[0], ["cat", f"/sys/class/net/{p[1]}/queues/rx-0/rps_cpus"]),
        gpus,
    )
    steered = sum(mask.strip("0,\n") != "" for mask in masks)
    return all(off + on) and steered == len(gpus), (
        f"GRO off on {off.count(True)}/{len(gpus)} GPU interfaces with flows steered on {steered}, "
        f"GRO on on {on.count(True)}/{len(switches)} switch ports"
    )


CHECKS: list[Check] = [
    ("images", images),
    ("gen", gen),
    ("nodes", nodes),
    ("binds", binds),
    ("sysctls", sysctls),
    ("bgp.leaves", bgp_leaves),
    ("bgp.spines", bgp_spines),
    ("ecmp.zebra", ecmp_zebra),
    ("ecmp.kernel", ecmp_kernel),
    ("reach.fabric", reach_fabric),
    ("reach.nvlink", reach_nvlink),
    ("offloads", offloads),
]

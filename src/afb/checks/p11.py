"""Phase 11: spraying packets over all spines, with an ordered and an unordered receiver.

The unordered receiver is inspired by Ultra Ethernet. It is neither RoCEv2 nor UET.
"""

from __future__ import annotations

from functools import cache
from statistics import fmean
from typing import Any

from afb.checks.p1 import fabric
from afb.checks.report import Check
from afb.orchestrate.run import ensure, load_scenario, reused

GBN, RUD, AWARE = "spray-gbn", "spray-rud", "ecmp-aware"

type Record = dict[str, Any]


@cache
def runs(name: str) -> list[Record]:
    return list(ensure(load_scenario(name, fabric())).values())


def kpis(name: str) -> list[Record]:
    return [r["kpi"] for r in runs(name) if r["valid"]]


def ratio(name: str) -> float:
    return fmean(k["jct_ratio"] for k in kpis(name))


def runs_valid() -> tuple[bool, str]:
    records = runs(GBN) + runs(RUD)
    bad = [f"{r['run_id']}: {'; '.join(r['reasons'][:2])}" for r in records if not r["valid"]]
    detail = f"{len(records) - len(bad)}/{len(records)} spray runs valid{reused(records)}"
    return len(records) == 10 and not bad, " ".join([detail, *bad])


def balance() -> tuple[bool, str]:
    leaves = [u for k in kpis(GBN) + kpis(RUD) for u in k["uplinks"].values()]
    used = [u["mmr"] for u in leaves if u["planned_mmr"]]  # leaf0 sends no data up in this ring
    return len(used) >= 10 and max(used) <= 1.05, (
        f"uplink MMR {fmean(used):.3f}, worst {max(used):.3f} (draft 8.3 expects about 1.0)"
    )


def told(name: str) -> str:
    k = kpis(name)
    return (
        f"mean ratio {ratio(name):.2f}, out-of-order {fmean(x['ooo_per_s'] for x in k):.0f} "
        f"packets per second, NAKs {fmean(x['agents']['naks_rx'] for x in k):.0f}, "
        f"resent {fmean(x['agents']['retx_packets'] for x in k):.0f}"
    )


def gbn() -> tuple[None, str]:
    return None, told(GBN)


def rud() -> tuple[bool, str]:
    mean = ratio(RUD)
    return mean <= 1.10, f"mean ratio {mean:.3f} (must be <= 1.10)"


def compared() -> tuple[None, str]:
    return None, f"{told(RUD)}; {AWARE} without spraying has {ratio(AWARE):.3f}"


CHECKS: list[Check] = [
    ("runs.valid", runs_valid),
    ("spray.balance", balance),
    ("spray.gbn", gbn),
    ("spray.rud", rud),
    ("spray.compared", compared),
]

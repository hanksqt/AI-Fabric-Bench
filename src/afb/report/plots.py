"""The pictures of the report, as PNG files that are the same bytes for the same runs."""

from __future__ import annotations

from collections.abc import Sequence
from statistics import fmean
from typing import Any

from matplotlib.axes import Axes
from matplotlib.figure import Figure

from afb import ROOT
from afb.kpi.stats import spread
from afb.lab.gen import load_fabric
from afb.orchestrate.run import load_scenario
from afb.report.build import (
    CC_PROFILES,
    EMULATED,
    FAN_IN,
    REAL,
    SIMULATED,
    STAR,
    Runs,
    cut_off,
    kpis,
    no_end,
    predicted,
    ratios,
)

FOLDER = ROOT / "docs/img"

# Colour blind safe in this order (dataviz reference palette, checked with its validator).
HUES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")
INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e7e7e7", "#ffffff"
QPS = {1: "ecmp-random-q1", **{q: f"ecmp-random-q{q}" for q in (2, 4, 8, 16)}}


def canvas(width: float, height: float, panels: int = 1) -> tuple[Figure, list[Axes]]:
    fig = Figure(figsize=(width, height), dpi=160, facecolor=SURFACE, layout="constrained")
    axes = [fig.add_subplot(1, panels, i + 1) for i in range(panels)]
    for ax in axes:
        ax.set_facecolor(SURFACE)
        ax.set_axisbelow(True)
        ax.tick_params(colors=QUIET, length=0, labelsize=9)
        for side in ax.spines.values():
            side.set_visible(False)
    return fig, axes


def title(ax: Axes, text: str, below: str) -> None:
    ax.set_title(f"{text}\n", loc="left", color=INK, fontsize=11, fontweight="bold")
    ax.text(0, 1.02, below, transform=ax.transAxes, color=QUIET, fontsize=9, va="bottom")


def name_axes(ax: Axes, x: str, y: str) -> None:
    ax.set_xlabel(x, color=QUIET, fontsize=9)
    ax.set_ylabel(y, color=QUIET, fontsize=9)


def key(ax: Axes, **where: Any) -> None:
    ax.legend(frameon=False, fontsize=9, labelcolor=QUIET, **where)


def save(fig: Figure, name: str) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    fig.savefig(FOLDER / f"{name}.png", metadata={"Software": None})


def ecmp_by_q(runs: Runs) -> None:
    stats = [spread(ratios(runs[name])) for name in QPS.values()]
    want = [expected[0] for name in QPS.values() if (expected := predicted(name))]
    x = list(range(len(QPS)))
    fig, (ax,) = canvas(6.4, 4)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.plot(
        x,
        want,
        color=HUES[1],
        linewidth=2,
        marker="o",
        markersize=7,
        label=f"fluid model {SIMULATED}",
    )
    means = [s["mean"] for s in stats]
    bars = [[m - s["ci95"][0] for m, s in zip(means, stats, strict=True)]]
    bars += [[s["ci95"][1] - m for m, s in zip(means, stats, strict=True)]]
    ax.errorbar(
        x,
        means,
        yerr=bars,
        color=HUES[0],
        linewidth=2,
        elinewidth=1.5,
        marker="o",
        markersize=8,
        markeredgecolor=SURFACE,
        label="measured, mean and 95% CI",
    )
    for i, up in ((0, 12), (len(x) - 1, 12)):
        ax.annotate(
            f"{means[i]:.2f}",
            (x[i], means[i]),
            xytext=(8, up),
            textcoords="offset points",
            color=INK,
            fontsize=9,
        )
    ax.set_xticks(x, [str(q) for q in QPS])
    ax.set_ylim(bottom=1)
    name_axes(ax, "Queue pairs per flow", "JCT ratio (1 = best possible)")
    title(ax, "JCT ratio by queue pairs per flow", f"Ring in rank order {EMULATED}")
    key(ax, loc="upper right")
    save(fig, "ecmp_by_q")


def ecmp_fluid(runs: Runs) -> None:
    fabric = load_fabric()
    groups: dict[str, list[tuple[float, float]]] = {"ring AllReduce": [], "all-to-all": []}
    for name, group in runs.items():
        if not name.startswith(("ecmp-", "a2a-")):
            continue
        scn = load_scenario(name, fabric)
        if scn.cc_profile == "nocc-deep":
            kind = "all-to-all" if scn.collective == "alltoall" else "ring AllReduce"
            groups[kind] += [(k["fluid_ratio"], k["jct_ratio"]) for k in kpis(group)]
    top = max(max(point) for points in groups.values() for point in points) * 1.06
    fig, (ax,) = canvas(5.6, 5)
    ax.grid(color=GRID, linewidth=0.8)
    ax.plot([0.9, top], [0.9, top], color=QUIET, linewidth=1.5, dashes=(6, 4))
    ax.annotate(
        "measured = predicted",
        (top * 0.66, top * 0.66),
        xytext=(8, -14),
        textcoords="offset points",
        color=QUIET,
        fontsize=9,
    )
    for hue, (kind, points) in zip(HUES, groups.items(), strict=False):
        ax.scatter(
            [x for x, _ in points],
            [y for _, y in points],
            s=56,
            color=hue,
            edgecolor=SURFACE,
            linewidth=1.2,
            label=f"{kind}, {len(points)} runs",
            zorder=3,
        )
    ax.set_xlim(0.9, top)
    ax.set_ylim(0.9, top)
    ax.set_aspect("equal")
    name_axes(ax, f"Ratio predicted from the probed paths {SIMULATED}", "Measured JCT ratio")
    title(ax, "Measured against predicted, run by run", f"One dot per run, no DCQCN {EMULATED}")
    key(ax, loc="upper left")
    save(fig, "ecmp_fluid")


def incast_ratio(runs: Runs) -> None:
    fig, axes = canvas(9.6, 3.4, panels=len(FAN_IN))
    y = list(range(len(CC_PROFILES)))[::-1]
    groups = {n: [runs[f"incast{n}-{p}"] for p in CC_PROFILES] for n in FAN_IN}
    # A run without an end has no ratio, so it gets words where the others have a bar.
    values = {n: [0 if cut_off(g) else fmean(ratios(g)) for g in groups[n]] for n in FAN_IN}
    widest = max(max(v) for v in values.values())
    for ax, n in zip(axes, FAN_IN, strict=True):
        ax.barh(y, values[n], height=0.55, color=HUES[0])
        for at, value, group in zip(y, values[n], groups[n], strict=True):
            text = f"{value:.2f}" if value else no_end(group)
            ax.text(value + widest * 0.02, at, text, color=INK, fontsize=9, va="center")
        ax.set_yticks(y, CC_PROFILES if ax is axes[0] else [""] * len(y))
        ax.set_xlim(0, widest * 1.18)
        ax.set_xticks([])
        title(ax, f"{n} senders", f"JCT ratio {EMULATED}" if ax is axes[0] else "")
    save(fig, "incast_ratio")


def pooled(group: Sequence[dict[str, Any]], pick: Any) -> list[float]:
    """The mean of each percentile over the runs."""
    return [fmean(column) for column in zip(*(pick(r["kpi"]) for r in group), strict=True)]


def incast_cdf(runs: Runs) -> None:
    fig, (left, right) = canvas(9.6, 4, panels=2)
    for hue, profile in zip(HUES, CC_PROFILES, strict=True):
        group = runs[f"incast4-{profile}"]
        queue = [b / 1000 for b in pooled(group, lambda k: k["busiest_queue"]["cdf_bytes"])]
        delay = [us / 1000 for us in pooled(group, lambda k: k["delay_cdf_us"])]
        share = list(range(101))
        for ax, values in ((left, queue), (right, delay)):
            ax.plot(values, share, color=hue, linewidth=2, label=profile)
    for ax in (left, right):
        ax.grid(color=GRID, linewidth=0.8)
        ax.set_ylim(0, 100)
        ax.set_xlim(left=0)
    left.set_xscale("symlog", linthresh=10)
    right.set_xscale("symlog", linthresh=1)
    for ax in (left, right):
        ax.xaxis.set_major_formatter(lambda value, _: f"{value:g}")
    name_axes(left, "Queue into gpu00, KB (log scale above 10)", "% of samples at or below")
    name_axes(right, "One-way delay, ms (log scale above 1)", "% of packets at or below")
    title(left, "Queue depth, 4 senders", f"Sampled every 20 ms {REAL}")
    title(right, "One-way delay, 4 senders", f"Send to arrival, data packets {REAL} clock")
    key(right, loc="center left", bbox_to_anchor=(1.0, 0.5))
    save(fig, "incast_cdf")


def pause_by_n(runs: Runs) -> None:
    rates = [runs[f"sim-star-{n}"][0]["kpi"]["pause_per_s"] for n in STAR]
    fig, (ax,) = canvas(6.4, 3.8)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.plot(STAR, rates, color=HUES[0], linewidth=2, marker="o", markersize=8)
    for i in (0, -1):
        ax.annotate(
            f"{rates[i]:,.0f}",
            (STAR[i], rates[i]),
            xytext=(8, 6),
            textcoords="offset points",
            color=INK,
            fontsize=9,
        )
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    ax.set_xticks(STAR, [str(n) for n in STAR])
    ax.set_yticks([n for n in (1000, 3000, 10_000, 30_000, 100_000) if n < 2 * max(rates)])
    ax.margins(x=0.1, y=0.12)
    ax.yaxis.set_major_formatter(lambda value, _: f"{value:,.0f}")
    ax.minorticks_off()
    name_axes(ax, "Senders into one port", "PAUSE frames per second, each sender")
    title(ax, "PAUSE frames by number of senders", f"40 Gbit/s, PFC without DCQCN {SIMULATED}")
    save(fig, "pause_by_n")


PICTURES = (ecmp_by_q, ecmp_fluid, incast_ratio, incast_cdf, pause_by_n)


def draw(runs: Runs) -> None:
    for picture in PICTURES:
        picture(runs)

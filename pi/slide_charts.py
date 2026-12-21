#!/usr/bin/env python3
"""
Charts for the final slides, from results.csv.

The bot experiment (remote player auto-presses exactly 200 ms after GO) is
grouped by round ranges, because the network label in the CSV was not always
updated during the session. Edit CONDITIONS if you re-run the experiment.

Usage:
    python3 slide_charts.py results.csv            # writes charts/ and summary.csv
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

# condition name -> (first round, last round, rounds to exclude)
CONDITIONS = {
    "Normal":        (21, 30, [27]),   # 27: someone tapped the screen (30 ms, impossible for the bot)
    "+50 ms":        (31, 40, []),
    "+100 ms":       (41, 50, []),
    "Jitter\n100±40 ms": (51, 60, []),
    "Loss 10%":      (61, 70, []),
}
BOT_MS = 200
VALIDATION_ROUNDS = (1, 26)            # rounds where the Arduino button was pressed

# colors (validated categorical slots 1 and 2) and text inks
BLUE, ORANGE = "#257de0", "#f47230"
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.size": 12, "axes.edgecolor": TEXT2, "axes.labelcolor": TEXT,
    "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.spines.top": False,
    "axes.spines.right": False, "axes.titleweight": "bold", "axes.titlesize": 14,
    "axes.titlelocation": "left", "figure.dpi": 100,
})


def grid(ax):
    ax.yaxis.grid(True, color=GRID, linewidth=1)
    ax.set_axisbelow(True)


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "results.csv")
    out = Path("charts")
    out.mkdir(exist_ok=True)
    df = pd.read_csv(path)

    rows, groups = [], {}
    for name, (a, b, excl) in CONDITIONS.items():
        g = df[(df["round"] >= a) & (df["round"] <= b) & (~df["round"].isin(excl))
               & (df["mode"] == "B")].dropna(subset=["p2_measured_ms", "p2_comp_ms"]).copy()
        g["error_ms"] = g["p2_comp_ms"] - BOT_MS
        groups[name] = g
        rows.append({
            "condition": name.replace("\n", " "), "rounds": len(g),
            "rtt_median_ms": g["p2_rtt_ms"].median(),
            "measured_median_ms": g["p2_measured_ms"].median(),
            "compensated_median_ms": g["p2_comp_ms"].median(),
            "error_median_ms": g["error_ms"].median(),
            "error_abs_max_ms": g["error_ms"].abs().max(),
            "rounds_off_by_over_25ms": int((g["error_ms"].abs() > 25).sum()),
        })
    summary = pd.DataFrame(rows).round(1)
    summary.to_csv(out / "summary.csv", index=False)
    print(summary.to_string(index=False))
    names = list(groups)
    x = range(len(names))

    # 1) Measured vs compensated (dots, every round)
    fig, ax = plt.subplots(figsize=(10, 5.6))
    grid(ax)
    for i, n in enumerate(names):
        g = groups[n]
        ax.scatter([i - 0.13] * len(g), g["p2_measured_ms"], s=55, color=BLUE, marker="o",
                   edgecolor="white", linewidth=1.5, zorder=3,
                   label="Measured on the Pi (includes lag)" if i == 0 else None)
        ax.scatter([i + 0.13] * len(g), g["p2_comp_ms"], s=60, color=ORANGE, marker="D",
                   edgecolor="white", linewidth=1.5, zorder=3,
                   label="Compensated (measured − RTT)" if i == 0 else None)
    ax.axhline(BOT_MS, color=TEXT2, linestyle="--", linewidth=1.5, zorder=2)
    ax.text(-0.3, BOT_MS - 38, "real reaction of the bot: 200 ms",
            ha="left", color=TEXT2, fontsize=11)
    ax.set_xticks(list(x), names)
    ax.set_ylabel("Remote player time (ms)")
    ax.set_ylim(0, 820)
    ax.set_title("Lag compensation brings the remote player back to ~200 ms")
    ax.legend(loc="upper left", frameon=False)
    fig.tight_layout()
    fig.savefig(out / "1_measured_vs_compensated.png", dpi=200)
    plt.close(fig)

    # 2) Compensation error per condition
    fig, ax = plt.subplots(figsize=(10, 5.2))
    grid(ax)
    lim = 60
    for i, n in enumerate(names):
        e = groups[n]["error_ms"]
        inside = e[e.abs() <= lim]
        ax.scatter([i] * len(inside), inside, s=60, color=ORANGE, marker="D",
                   edgecolor="white", linewidth=1.5, zorder=3)
        off = e[e.abs() > lim]
        if len(off):
            ax.annotate(f"{len(off)} round(s) at +{off.min():.0f}…+{off.max():.0f} ms\n(TCP head-of-line blocking)",
                        xy=(i, lim - 2), xytext=(i, lim - 22), ha="center", color=TEXT,
                        fontsize=10, arrowprops=dict(arrowstyle="->", color=TEXT2))
    ax.axhline(0, color=TEXT2, linewidth=1.5, zorder=2)
    ax.axhspan(-10, 10, color="#eef4fc", zorder=1)
    ax.text(0.5, -8.5, "±10 ms band", color=TEXT2, fontsize=10, ha="center")
    ax.set_xticks(list(x), names)
    ax.set_ylim(-lim, lim)
    ax.set_ylabel("Error: compensated − 200 ms (ms)")
    ax.set_title("Accurate with constant delay, unreliable with jitter")
    fig.tight_layout()
    fig.savefig(out / "2_compensation_error.png", dpi=200)
    plt.close(fig)

    # 3) RTT per condition (median)
    fig, ax = plt.subplots(figsize=(10, 4.6))
    grid(ax)
    med = [groups[n]["p2_rtt_ms"].median() for n in names]
    bars = ax.bar(list(x), med, width=0.5, color=BLUE, edgecolor="white", linewidth=2)
    for b_, v in zip(bars, med):
        ax.text(b_.get_x() + b_.get_width() / 2, v + 3, f"{v:.0f} ms", ha="center", color=TEXT)
    ax.set_xticks(list(x), names)
    ax.set_ylabel("WebSocket RTT, median (ms)")
    ax.set_title("Network RTT measured by the Pi in each condition")
    fig.tight_layout()
    fig.savefig(out / "3_rtt_by_condition.png", dpi=200)
    plt.close(fig)

    # 4) Validation of the single-clock method on the USB serial link
    a, b = VALIDATION_ROUNDS
    v = df[(df["round"] >= a) & (df["round"] <= b)].dropna(subset=["p1_comp_ms", "p1_arduino_ms"])
    v = v[v["p1_arduino_ms"] < 1000]                      # keep the readable range
    if not v.empty:
        err = v["p1_comp_ms"] - v["p1_arduino_ms"]
        fig, ax = plt.subplots(figsize=(6.2, 6))
        grid(ax)
        lo, hi = 200, max(650, v["p1_arduino_ms"].max() + 30)
        ax.plot([lo, hi], [lo, hi], "--", color=TEXT2, linewidth=1.5, zorder=2)
        ax.text(hi - 10, lo + 20, "dashed line = perfect match (y = x)", ha="right", color=TEXT2, fontsize=10)
        ax.scatter(v["p1_arduino_ms"], v["p1_comp_ms"], s=60, color=BLUE,
                   edgecolor="white", linewidth=1.5, zorder=3)
        ax.set_xlim(lo, hi); ax.set_ylim(lo, hi)
        ax.set_xlabel("Arduino's own micros() measurement (ms)")
        ax.set_ylabel("Pi: measured − serial RTT (ms)")
        ax.set_title(f"Serial link: Pi vs Arduino\nmean error {err.mean():.1f} ms, max {err.abs().max():.1f} ms (n={len(v)})",
                     fontsize=12)
        fig.tight_layout()
        fig.savefig(out / "4_validation_serial.png", dpi=200)
        plt.close(fig)
        print(f"Serial validation: mean {err.mean():.2f} ms, sd {err.std():.2f} ms, max |{err.abs().max():.2f}| ms, n={len(v)}")

    print("Charts in", out.resolve())


if __name__ == "__main__":
    main()

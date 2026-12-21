#!/usr/bin/env python3
"""
Turns results.csv into charts for the final slides.

Usage:
    python3 analyze.py results.csv          # charts go to ./charts/
Run it on a laptop (pip install pandas matplotlib) - no need to do it on the Pi.

Charts:
  1_rtt_by_condition.png     WebSocket RTT per network label (box plot)
  2_remote_raw_vs_comp.png   Remote player's measured time vs compensated reaction
  3_remote_win_rate.png      Remote player's win rate, compensation on vs off
  4_validation_serial.png    Local player: Pi-compensated time vs Arduino's own measurement
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "results.csv")
    out = Path("charts")
    out.mkdir(exist_ok=True)
    df = pd.read_csv(path)
    b = df[df["mode"] == "B"].copy()
    print(f"{len(df)} rounds total, {len(b)} in Mode B")

    summary = []
    if not b.empty:
        labels = list(dict.fromkeys(b["label"]))  # keep the order they were recorded

        # 1) RTT per condition
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.boxplot([b[b.label == l]["p2_rtt_ms"].dropna() for l in labels])
        ax.set_xticks(range(1, len(labels) + 1), labels)
        ax.set_ylabel("WebSocket RTT (ms)")
        ax.set_title("Network RTT per condition (measured on the Pi)")
        fig.tight_layout(); fig.savefig(out / "1_rtt_by_condition.png", dpi=150); plt.close(fig)

        # 2) raw vs compensated for the remote player
        g = b.groupby("label", sort=False)[["p2_measured_ms", "p2_comp_ms"]].mean().reindex(labels)
        fig, ax = plt.subplots(figsize=(7, 4))
        x = range(len(labels)); w = 0.38
        ax.bar([i - w / 2 for i in x], g["p2_measured_ms"], w, label="Measured (with lag)")
        ax.bar([i + w / 2 for i in x], g["p2_comp_ms"], w, label="Compensated reaction")
        ax.set_xticks(list(x), labels); ax.set_ylabel("ms"); ax.legend()
        ax.set_title("Remote player: measured time vs compensated reaction")
        fig.tight_layout(); fig.savefig(out / "2_remote_raw_vs_comp.png", dpi=150); plt.close(fig)

        # 3) win rate of the remote player (excluding fouls / timeouts)
        valid = b[b["winner"].isin(["p1", "p2"]) & (b["p1_foul"] == 0) & (b["p2_foul"] == 0)]
        wr = (valid.assign(remote_won=valid["winner"] == "p2")
                   .groupby(["label", "compensation"], sort=False)["remote_won"].mean().unstack())
        if not wr.empty:
            fig, ax = plt.subplots(figsize=(7, 4))
            (wr * 100).reindex(labels).plot.bar(ax=ax, rot=0)
            ax.set_ylabel("Remote win rate (%)"); ax.set_ylim(0, 100)
            ax.legend(["compensation off" if c == 0 else "compensation on" for c in wr.columns])
            ax.set_title("Is the game fair for the remote player?")
            fig.tight_layout(); fig.savefig(out / "3_remote_win_rate.png", dpi=150); plt.close(fig)

        for l in labels:
            s = b[b.label == l]
            summary.append({"label": l, "rounds": len(s),
                            "rtt_median_ms": s["p2_rtt_ms"].median(),
                            "measured_mean_ms": s["p2_measured_ms"].mean(),
                            "comp_mean_ms": s["p2_comp_ms"].mean()})

    # 4) validation of the method on the serial link (any mode)
    v = df.dropna(subset=["p1_comp_ms", "p1_arduino_ms"])
    if not v.empty:
        err = v["p1_comp_ms"] - v["p1_arduino_ms"]
        fig, ax = plt.subplots(figsize=(5, 5))
        ax.scatter(v["p1_arduino_ms"], v["p1_comp_ms"], s=14)
        lo, hi = v["p1_arduino_ms"].min(), v["p1_arduino_ms"].max()
        ax.plot([lo, hi], [lo, hi], "--", color="gray", label="perfect")
        ax.set_xlabel("Arduino micros() reaction (ms)"); ax.set_ylabel("Pi: measured - serial RTT (ms)")
        ax.set_title(f"Validation: mean error {err.mean():.2f} ms (sd {err.std():.2f})")
        ax.legend(); fig.tight_layout(); fig.savefig(out / "4_validation_serial.png", dpi=150); plt.close(fig)
        print(f"Serial validation: mean error {err.mean():.2f} ms, sd {err.std():.2f} ms, n={len(v)}")

    if summary:
        print(pd.DataFrame(summary).round(1).to_string(index=False))
    print(f"Charts saved in {out.resolve()}")


if __name__ == "__main__":
    main()

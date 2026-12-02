# Validation of SeaCorr data acquisition pipeline on the synthetic benchmark dataset
# Generated Figure 4 for the SoftwareX manuscript:
#   Panel (a): Synchronized 504-hour time series of synthetic ambient temperature, 
#              relative humidity, and mild steel corrosion rate
#   Panel (b): Automated linear regression confirming temperature-rate coupling (r ≈ 0.73)
# 
# The synthetic dataset is calibrated to replicate the statistical distributions of the 
# real 21-day shipborne trial without requiring proprietary field data access.
#
# Usage: python analysis_script.py
# Output: Figure_4_benchmark_analysis.png (300 dpi, publication-grade) and .pdf

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from scipy import stats

def run_benchmark_analysis(csv_file="synthetic_trial_504h.csv"):
    df = pd.read_csv(csv_file)
    df["Timestamp"] = pd.to_datetime(df["Timestamp_ISO"])

    temp = df["Met_Temp_C"].values
    rh = df["Met_RH_pct"].values
    steel_rate = df["ER_AlloyB_Steel_Rate_um_a"].values

    # Linear regression (Temperature vs. Mild Steel Corrosion Rate)
    slope, intercept, r_val, p_val, std_err = stats.linregress(temp, steel_rate)
    p_str = "p < 0.001" if p_val < 0.001 else f"p = {p_val:.3f}"

    # Configure publication-grade typography
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "DejaVu Sans"],
        "font.size": 10,
        "axes.labelsize": 10.5,
        "axes.titlesize": 11,
        "legend.fontsize": 9,
        "xtick.labelsize": 9.5,
        "ytick.labelsize": 9.5,
    })

    fig = plt.figure(figsize=(12, 4.6), dpi=300)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.45, 1.0], wspace=0.28)

    # --- Panel (a): Synchronized 504-Hour Time Series ---
    ax1 = fig.add_subplot(gs[0])
    ax1_rh = ax1.twinx()

    l1 = ax1.plot(df["Timestamp"], steel_rate, color="#1f4e78", lw=1.2, alpha=0.9, label="Mild Steel Rate (Alloy B)")
    ax1.set_ylabel("Corrosion Rate ($\\mu$m/a)", color="#1f4e78", fontweight="bold")
    ax1.tick_params(axis="y", labelcolor="#1f4e78")
    ax1.set_ylim(75, 230)

    l2 = ax1_rh.plot(df["Timestamp"], temp, color="#c00000", lw=1.1, alpha=0.85, label="Ambient Temp ($^\\circ$C)")
    l3 = ax1_rh.plot(df["Timestamp"], rh / 3.5, color="#2e75b6", lw=0.9, ls="--", alpha=0.65, label="RH (% / 3.5 scaled)")
    ax1_rh.set_ylabel("Temperature ($^\\circ$C) / Scaled RH", color="#c00000", fontweight="bold")
    ax1_rh.tick_params(axis="y", labelcolor="#c00000")
    ax1_rh.set_ylim(5, 32)

    ax1.xaxis.set_major_locator(mdates.DayLocator(interval=4))
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax1.set_xlabel("Voyage Timeline (504 Continuous Hours)")
    ax1.set_title("(a) Synchronized Hourly Time Series (Synthetic Benchmark)", fontweight="bold", loc="left", pad=8)
    ax1.grid(True, linestyle=":", alpha=0.45)

    lines = l1 + l2 + l3
    labels = [line.get_label() for line in lines]
    ax1.legend(lines, labels, loc="upper left", frameon=True, facecolor="white", framealpha=0.85)

    # --- Panel (b): Automated Linear Regression & Humidity Grouping ---
    ax2 = fig.add_subplot(gs[1])
    sc = ax2.scatter(
        temp, steel_rate, c=rh, cmap="viridis", s=22, alpha=0.8, edgecolors="none"
    )
    cbar = plt.colorbar(sc, ax=ax2, pad=0.02)
    cbar.set_label("Relative Humidity (% RH)", fontsize=9.5)

    x_fit = np.linspace(temp.min(), temp.max(), 100)
    y_fit = slope * x_fit + intercept
    ax2.plot(x_fit, y_fit, color="#c00000", lw=2.0, label=f"Linear Fit ($y = {slope:.2f}x + {intercept:.1f}$)")

    stats_box = f"$r = {r_val:.2f}$\n${p_str}$\n$N = {len(df)}$ h"
    ax2.text(
        0.05, 0.93, stats_box, transform=ax2.transAxes,
        verticalalignment="top", fontsize=9.5,
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#f8f9fa", edgecolor="#cccccc")
    )

    ax2.set_xlabel("Ambient Temperature ($^\\circ$C)")
    ax2.set_ylabel("Mild Steel Corrosion Rate ($\\mu$m/a)")
    ax2.set_title("(b) Thermal–Corrosion Coupling Regression", fontweight="bold", loc="left", pad=8)
    ax2.grid(True, linestyle=":", alpha=0.45)
    ax2.legend(loc="lower right", frameon=True, facecolor="white")

    plt.tight_layout()
    fig.savefig("Figure_4_benchmark_analysis.png", dpi=300, bbox_inches="tight")
    fig.savefig("Figure_4_benchmark_analysis.pdf", bbox_inches="tight")
    print(f"[OK] Saved Figure_4_benchmark_analysis.png & .pdf (r = {r_val:.3f}, {p_str})")

if __name__ == "__main__":
    run_benchmark_analysis()

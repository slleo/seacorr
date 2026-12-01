# Reproducible statistical benchmark script for SeaCorr (generates Figure 4).
# Requires the synthetic dataset `data/samples/synthetic_trial_504h.csv`.
# Usage: python analysis_script.py

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from scipy import stats


def resolve_dataset_path(default_name: str = "synthetic_trial_504h.csv") -> Path:
    """Locate the benchmark CSV across standard repository paths."""
    candidates = [
        Path("data/samples") / default_name,
        Path(default_name),
        Path(__file__).resolve().parent / "data" / "samples" / default_name,
        Path(__file__).resolve().parent / default_name,
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        f"Could not find '{default_name}'. Please generate it first or place it in 'data/samples/'."
    )


def effective_sample_size(x: np.ndarray, y: np.ndarray) -> float:
    """Compute effective sample size (N_eff) accounting for lag-1 autocorrelation."""
    n = len(x)
    r1_x = np.corrcoef(x[:-1], x[1:])[0, 1]
    r1_y = np.corrcoef(y[:-1], y[1:])[0, 1]
    n_eff = n * (1.0 - r1_x * r1_y) / (1.0 + r1_x * r1_y)
    return float(np.clip(n_eff, 3.0, n))


def run_benchmark_analysis(csv_file: str | None = None) -> None:
    dataset_path = Path(csv_file) if csv_file else resolve_dataset_path()
    df = pd.read_csv(dataset_path)
    df["Timestamp"] = pd.to_datetime(df["Timestamp_ISO"])

    temp = df["Met_Temp_C"].to_numpy()
    rh = df["Met_RH_pct"].to_numpy()
    steel_rate = df["ER_AlloyB_Steel_Rate_um_a"].to_numpy()

    # Standard linear regression (Temperature vs. Mild Steel Corrosion Rate)
    slope, intercept, r_val, p_val, _ = stats.linregress(temp, steel_rate)

    # Effective degrees of freedom adjustment for diurnal serial autocorrelation
    n_eff = effective_sample_size(temp, steel_rate)
    t_adj = r_val * np.sqrt((n_eff - 2.0) / max(1e-12, 1.0 - r_val**2))
    p_adj = 2.0 * stats.t.sf(np.abs(t_adj), df=n_eff - 2.0)
    p_adj_str = "p_{adj} < 0.001" if p_adj < 0.001 else f"p_{{adj}} = {p_adj:.3f}"

    # Configure Elsevier publication-grade typography
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
        "font.size": 10,
        "axes.labelsize": 11,
        "axes.titlesize": 11.5,
        "axes.linewidth": 1.0,
        "legend.fontsize": 9.5,
        "xtick.labelsize": 10,
        "ytick.labelsize": 10,
        "savefig.dpi": 600,
    })

    fig = plt.figure(figsize=(10.8, 4.3), constrained_layout=True)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.42, 1.0])

    # --- Panel (a): Synchronized 504-Hour Time Series ---
    ax1 = fig.add_subplot(gs[0])
    ax1_rh = ax1.twinx()

    l1 = ax1.plot(
        df["Timestamp"], steel_rate,
        color="#1f4e78", lw=1.3, alpha=0.92, label="Mild Steel Rate (Alloy B)"
    )
    ax1.set_ylabel("Corrosion Rate ($\\mu$m/a)", color="#1f4e78", fontweight="bold")
    ax1.tick_params(axis="y", labelcolor="#1f4e78")
    ax1.set_ylim(75, 248)  # Extra headroom prevents legend overlap

    l2 = ax1_rh.plot(
        df["Timestamp"], temp,
        color="#c00000", lw=1.15, alpha=0.85, label="Ambient Temp ($^\\circ$C)"
    )
    l3 = ax1_rh.plot(
        df["Timestamp"], rh / 3.5,
        color="#2e75b6", lw=0.95, ls="--", alpha=0.7, label="RH (% / 3.5 scaled)"
    )
    ax1_rh.set_ylabel("Temperature ($^\\circ$C) / Scaled RH", color="#c00000", fontweight="bold")
    ax1_rh.tick_params(axis="y", labelcolor="#c00000")
    ax1_rh.set_ylim(5, 34)

    ax1.xaxis.set_major_locator(mdates.DayLocator(interval=4))
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax1.set_xlabel("Voyage Timeline (504 Continuous Hours)")
    ax1.set_title("(a) Synchronized Hourly Time Series (Synthetic Benchmark)", fontweight="bold", loc="left", pad=8)
    ax1.grid(True, linestyle=":", alpha=0.45)

    lines = l1 + l2 + l3
    labels = [line.get_label() for line in lines]
    ax1.legend(
        lines, labels, loc="upper left",
        frameon=True, facecolor="white", edgecolor="#dddddd", framealpha=0.92
    )

    # --- Panel (b): Automated Linear Regression & Humidity Grouping ---
    ax2 = fig.add_subplot(gs[1])
    sc = ax2.scatter(
        temp, steel_rate, c=rh, cmap="viridis", s=24, alpha=0.82, edgecolors="none"
    )
    cbar = fig.colorbar(sc, ax=ax2, pad=0.02, aspect=24)
    cbar.set_label("Relative Humidity (% RH)", fontsize=10)

    x_fit = np.linspace(temp.min(), temp.max(), 100)
    y_fit = slope * x_fit + intercept
    ax2.plot(
        x_fit, y_fit, color="#c00000", lw=2.0,
        label=f"Linear Fit ($y = {slope:.2f}x + {intercept:.1f}$)"
    )

    stats_box = (
        f"$r = {r_val:.2f}$ ($N = {len(df)}$ h)\n"
        f"${p_adj_str}$ ($N_{{\\mathrm{{eff}}}} = {n_eff:.0f}$)"
    )
    ax2.text(
        0.04, 0.94, stats_box, transform=ax2.transAxes,
        verticalalignment="top", fontsize=9.5,
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#f8f9fa", edgecolor="#cccccc", alpha=0.92)
    )

    ax2.set_xlabel("Ambient Temperature ($^\\circ$C)")
    ax2.set_ylabel("Mild Steel Corrosion Rate ($\\mu$m/a)")
    ax2.set_title("(b) Thermal–Corrosion Coupling Regression", fontweight="bold", loc="left", pad=8)
    ax2.grid(True, linestyle=":", alpha=0.45)
    ax2.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#dddddd", framealpha=0.92)

    fig.savefig("Figure_4_benchmark_analysis.png", dpi=600, bbox_inches="tight")
    fig.savefig("Figure_4_benchmark_analysis.pdf", bbox_inches="tight")
    print(
        f"[OK] Loaded '{dataset_path}' -> Saved Figure_4_benchmark_analysis.png (600 DPI) & .pdf "
        f"(r = {r_val:.3f}, N_eff = {n_eff:.1f}, p_adj = {p_adj:.2e})"
    )


if __name__ == "__main__":
    run_benchmark_analysis()

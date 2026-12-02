# SeaCorr Synthetic Benchmark Dataset Generator
# Generates reproducible `data/samples/synthetic_trial_504h.csv` (504 hourly records, 13 physical channels).
# 
# Purpose: Provide a hardware-free, fully reproducible dataset for validating SeaCorr's 
#   multi-method data acquisition pipeline and statistical analysis workflows without 
#   requiring proprietary field data access.
#
# Dataset calibration targets (designed to replicate field deployment characteristics):
#   - Ambient temperature: 9.7–21.9°C with diurnal cycles
#   - Relative humidity: 58–98.5% RH with diurnal cycles
#   - EIS salt deposition: 0–0.015 mg/m²·d
#   - Mild steel (Q235) rate-temperature coupling: r ≈ 0.73, p < 0.001
#   - WGS84 trajectory: 504 hourly positions (East China Sea)
#
# Usage: python generate_synthetic_data.py
#        Output: synthetic_trial_504h.csv (504 rows × 16 columns)

from pathlib import Path
import numpy as np
import pandas as pd


def generate_synthetic_benchmark(
    output_file: str = "synthetic_trial_504h.csv",
    seed: int = 42,
) -> None:
    rng = np.random.default_rng(seed)
    n_hours = 504  # 21 days * 24 hours

    # 1. Timestamps (August 1–21, 2026)
    timestamps = pd.date_range(start="2026-08-01 00:00:00", periods=n_hours, freq="1h")
    t = np.arange(n_hours)

    # 2. WGS84 GNSS Trajectory (~3.6 deg latitudinal transect)
    latitude = np.linspace(26.5000, 30.1000, n_hours) + rng.normal(0, 0.002, n_hours)
    longitude = np.linspace(121.8000, 123.4000, n_hours) + 0.15 * np.sin(2 * np.pi * t / 72)

    # 3. Meteorological Context (Temperature: ~9.7 - 21.9 °C, Humidity: ~58 - 98.5% RH)
    temp_base = 15.8 + 3.2 * np.sin(2 * np.pi * t / 24 - np.pi / 2) + 2.0 * np.sin(2 * np.pi * t / 168)
    temperature = temp_base + rng.normal(0, 0.75, n_hours)

    rh_base = 82.0 - 8.5 * np.sin(2 * np.pi * t / 24 - np.pi / 2) + 5.0 * np.cos(2 * np.pi * t / 96)
    humidity = np.clip(rh_base + rng.normal(0, 2.8, n_hours), 58.0, 98.5)

    uv_diurnal = np.maximum(0.0, np.sin(2 * np.pi * (t % 24 - 6) / 12))
    uv_irradiance = np.round(uv_diurnal * rng.uniform(25.0, 42.0, n_hours), 2)

    # 4. EIS Thin-Film Salt Deposition (0 - 0.015 mg/m2/d)
    salt_rate = np.maximum(
        0.0005,
        0.0075 + 0.0035 * np.sin(2 * np.pi * t / 48) + rng.normal(0, 0.0016, n_hours),
    )
    salt_cum = np.cumsum(salt_rate / 24.0)

    # 5. ER Corrosion Rates (4 Reference Alloys: Q235, 304SS, K145, 6061Al)
    # Mild carbon steel (Q235, Alloy B): calibrated to r ≈ 0.73 without hard clipping artifacts
    rh_boost = np.where(humidity > 90, 1.35, np.where(humidity > 75, 1.15, 1.0))
    steel_signal = 148.0 + 7.2 * (temperature - temperature.mean())
    steel_noise = rng.normal(0, 18.8, n_hours)
    rate_alloy_b = np.maximum(60.0, (steel_signal + steel_noise) * (0.9 + 0.1 * rh_boost))

    # Alloy A (6061Al, Aluminum), Alloy C (304SS, Stainless Steel), Alloy D (K145, Low-Alloy Steel)
    rate_alloy_a = np.maximum(5.0, 18.0 + 1.1 * (temperature - 15.0) + rng.normal(0, 2.3, n_hours))
    rate_alloy_c = np.maximum(1.0, 4.5 + 0.25 * (temperature - 15.0) + rng.normal(0, 0.65, n_hours))
    rate_alloy_d = np.maximum(15.0, 42.0 + 2.4 * (temperature - 15.0) + rng.normal(0, 4.8, n_hours))

    # Cumulative thickness loss (µm) = integral of rate (µm/a) over hours (1 year = 8760 h)
    loss_alloy_a = np.cumsum(rate_alloy_a / 8760.0)
    loss_alloy_b = np.cumsum(rate_alloy_b / 8760.0)
    loss_alloy_c = np.cumsum(rate_alloy_c / 8760.0)
    loss_alloy_d = np.cumsum(rate_alloy_d / 8760.0)

    # Assemble 13 physical channels + timestamp + WGS84 GNSS
    df = pd.DataFrame({
        "Timestamp_ISO": timestamps.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "WGS84_Lat_deg": np.round(latitude, 6),
        "WGS84_Lon_deg": np.round(longitude, 6),
        "ER_AlloyA_Rate_um_a": np.round(rate_alloy_a, 2),
        "ER_AlloyA_Loss_um": np.round(loss_alloy_a, 4),
        "ER_AlloyB_Steel_Rate_um_a": np.round(rate_alloy_b, 2),
        "ER_AlloyB_Steel_Loss_um": np.round(loss_alloy_b, 4),
        "ER_AlloyC_Rate_um_a": np.round(rate_alloy_c, 2),
        "ER_AlloyC_Loss_um": np.round(loss_alloy_c, 4),
        "ER_AlloyD_Rate_um_a": np.round(rate_alloy_d, 2),
        "ER_AlloyD_Loss_um": np.round(loss_alloy_d, 4),
        "EIS_Salt_Dep_Rate_mg_m2_d": np.round(salt_rate, 5),
        "EIS_Salt_Cum_mg_m2": np.round(salt_cum, 4),
        "Met_Temp_C": np.round(temperature, 2),
        "Met_RH_pct": np.round(humidity, 2),
        "Met_UV_W_m2": uv_irradiance,
    })

    out_path = Path(output_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_path, index=False, encoding="utf-8-sig")

    r_val = float(np.corrcoef(df["Met_Temp_C"], df["ER_AlloyB_Steel_Rate_um_a"])[0, 1])
    print(f"[OK] Generated '{out_path}' ({len(df)} records, 13 physical channels + GNSS).")
    print(f"[Calibration Check] Temp vs. Mild Steel Corrosion Rate Pearson r = {r_val:.3f}")


if __name__ == "__main__":
    generate_synthetic_benchmark()

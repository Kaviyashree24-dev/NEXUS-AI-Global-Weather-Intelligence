"""Climate Analytics, Anomaly Detection & Extreme Weather Risk Engine.

Provides:
- Long-term historical climate trends, monthly/seasonal statistics, temperature deviations
- Dual-method anomaly detection (monthly statistical Z-score + Isolation Forest)
- Transparent rule-based Extreme Weather Risk Indicators (Low / Moderate / High)
  with explicit analytical disclaimers and official advisory references
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _to_df(rows: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    df["obs_date"] = pd.to_datetime(df["obs_date"])
    df = df.sort_values("obs_date").drop_duplicates(subset=["obs_date"]).reset_index(drop=True)
    for col in [
        "temp_mean",
        "temp_max",
        "temp_min",
        "precipitation_sum",
        "humidity_mean",
        "wind_speed_max",
        "pressure_mean",
    ]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan
    df["precipitation_sum"] = df["precipitation_sum"].fillna(0.0).clip(lower=0.0)
    df["year"] = df["obs_date"].dt.year
    df["month"] = df["obs_date"].dt.month
    return df


def _season_label(month: int) -> str:
    if month in (12, 1, 2):
        return "Dec–Feb"
    if month in (3, 4, 5):
        return "Mar–May"
    if month in (6, 7, 8):
        return "Jun–Aug"
    return "Sep–Nov"


def compute_climate_analytics(
    rows: list[dict[str, Any]],
    location_name: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Compute historical climate trends, monthly averages, seasonal stats, and anomalies."""
    if not rows:
        raise ValueError("No historical rows available for climate analytics.")

    df = _to_df(rows)
    if start_date:
        df = df[df["obs_date"] >= pd.to_datetime(start_date)]
    if end_date:
        df = df[df["obs_date"] <= pd.to_datetime(end_date)]
    if df.empty:
        raise ValueError("No historical observations found inside the selected date range.")

    df["season"] = df["month"].map(_season_label)
    df["temp_roll_30"] = df["temp_mean"].rolling(30, min_periods=7).mean()

    # Baseline monthly means for deviation calculations
    monthly_baseline = df.groupby("month")["temp_mean"].mean().to_dict()
    df["temp_deviation"] = df.apply(lambda r: r["temp_mean"] - monthly_baseline.get(r["month"], r["temp_mean"]), axis=1)

    # Monthly climatology (1..12)
    monthly_stats = []
    for m in range(1, 13):
        sub = df[df["month"] == m]
        if sub.empty:
            continue
        yearly_rain = sub.groupby("year")["precipitation_sum"].sum().mean()
        monthly_stats.append(
            {
                "month": m,
                "label": MONTH_NAMES[m - 1],
                "temp_mean": round(float(sub["temp_mean"].mean()), 2),
                "temp_max": round(float(sub["temp_max"].mean()), 2) if sub["temp_max"].notna().any() else None,
                "temp_min": round(float(sub["temp_min"].mean()), 2) if sub["temp_min"].notna().any() else None,
                "avg_monthly_rainfall": round(float(yearly_rain), 1),
                "humidity_mean": round(float(sub["humidity_mean"].mean()), 1) if sub["humidity_mean"].notna().any() else None,
                "wind_speed_max": round(float(sub["wind_speed_max"].mean()), 1) if sub["wind_speed_max"].notna().any() else None,
            }
        )

    # Yearly summaries
    yearly_stats = []
    for yr, grp in df.groupby("year"):
        if len(grp) < 60:
            continue
        yearly_stats.append(
            {
                "year": int(yr),
                "days": int(len(grp)),
                "temp_mean": round(float(grp["temp_mean"].mean()), 2),
                "temp_max": round(float(grp["temp_max"].max()), 1) if grp["temp_max"].notna().any() else None,
                "temp_min": round(float(grp["temp_min"].min()), 1) if grp["temp_min"].notna().any() else None,
                "total_rainfall": round(float(grp["precipitation_sum"].sum()), 1),
                "rainy_days": int((grp["precipitation_sum"] >= 1.0).sum()),
                "avg_humidity": round(float(grp["humidity_mean"].mean()), 1) if grp["humidity_mean"].notna().any() else None,
            }
        )

    # Seasonal breakdown
    season_order = ["Dec–Feb", "Mar–May", "Jun–Aug", "Sep–Nov"]
    seasonal_stats = []
    for s_name in season_order:
        sub = df[df["season"] == s_name]
        if sub.empty:
            continue
        avg_rain_season = sub.groupby("year")["precipitation_sum"].sum().mean()
        seasonal_stats.append(
            {
                "season": s_name,
                "temp_mean": round(float(sub["temp_mean"].mean()), 2),
                "temp_max_avg": round(float(sub["temp_max"].mean()), 2) if sub["temp_max"].notna().any() else None,
                "temp_min_avg": round(float(sub["temp_min"].mean()), 2) if sub["temp_min"].notna().any() else None,
                "avg_rainfall": round(float(avg_rain_season), 1),
                "avg_humidity": round(float(sub["humidity_mean"].mean()), 1) if sub["humidity_mean"].notna().any() else None,
            }
        )

    # Time series (last ~730 days for responsive browser charting)
    recent_df = df.tail(730)
    daily_series = {
        "dates": recent_df["obs_date"].dt.strftime("%Y-%m-%d").tolist(),
        "temp_mean": [round(float(v), 2) if pd.notna(v) else None for v in recent_df["temp_mean"]],
        "temp_roll_30": [round(float(v), 2) if pd.notna(v) else None for v in recent_df["temp_roll_30"]],
        "temp_deviation": [round(float(v), 2) if pd.notna(v) else None for v in recent_df["temp_deviation"]],
        "precipitation_sum": [round(float(v), 2) for v in recent_df["precipitation_sum"]],
    }

    # Simple linear trend slope (°C per year) across the archive
    if len(df) > 100:
        x_years = (df["obs_date"] - df["obs_date"].iloc[0]).dt.days.values / 365.25
        y_temp = df["temp_mean"].ffill().bfill().values
        slope, _ = np.polyfit(x_years, y_temp, 1)
    else:
        slope = 0.0

    # Record extremes
    hottest_idx = df["temp_max"].idxmax() if df["temp_max"].notna().any() else df["temp_mean"].idxmax()
    coldest_idx = df["temp_min"].idxmin() if df["temp_min"].notna().any() else df["temp_mean"].idxmin()
    wettest_idx = df["precipitation_sum"].idxmax()

    # Year x Month temperature anomaly heatmap (deviation from same-month archive mean)
    pivot = df.pivot_table(index="year", columns="month", values="temp_mean", aggfunc="mean")
    all_months = list(range(1, 13))
    month_labels = [MONTH_NAMES[m - 1] for m in all_months]
    heatmap_years = [int(y) for y in pivot.index]
    heatmap_z: list[list[float | None]] = []
    for yr in pivot.index:
        row_vals = []
        for m in all_months:
            if m in pivot.columns and pd.notna(pivot.loc[yr, m]):
                base_val = monthly_baseline.get(m, pivot.loc[yr, m])
                row_vals.append(round(float(pivot.loc[yr, m] - base_val), 2))
            else:
                row_vals.append(None)
        heatmap_years_idx = row_vals
        heatmap_z.append(heatmap_years_idx)

    avg_annual_rain_val = float(df.groupby("year")["precipitation_sum"].sum().mean())
    annual_rain_deviation = [
        {
            "year": y["year"],
            "total_rainfall": y["total_rainfall"],
            "deviation_mm": round(float(y["total_rainfall"] - avg_annual_rain_val), 1),
        }
        for y in yearly_stats
    ]

    return {
        "location_name": location_name,
        "observation_count": int(len(df)),
        "period": {
            "start": df["obs_date"].iloc[0].strftime("%Y-%m-%d"),
            "end": df["obs_date"].iloc[-1].strftime("%Y-%m-%d"),
        },
        "summary": {
            "avg_temp": round(float(df["temp_mean"].mean()), 2),
            "avg_annual_rainfall": round(avg_annual_rain_val, 1),
            "temp_trend_per_year": round(float(slope), 3),
            "hottest_day": {
                "date": df.loc[hottest_idx, "obs_date"].strftime("%Y-%m-%d"),
                "value": round(float(df.loc[hottest_idx, "temp_max"] if pd.notna(df.loc[hottest_idx, "temp_max"]) else df.loc[hottest_idx, "temp_mean"]), 1),
            },
            "coldest_day": {
                "date": df.loc[coldest_idx, "obs_date"].strftime("%Y-%m-%d"),
                "value": round(float(df.loc[coldest_idx, "temp_min"] if pd.notna(df.loc[coldest_idx, "temp_min"]) else df.loc[coldest_idx, "temp_mean"]), 1),
            },
            "wettest_day": {
                "date": df.loc[wettest_idx, "obs_date"].strftime("%Y-%m-%d"),
                "value": round(float(df.loc[wettest_idx, "precipitation_sum"]), 1),
            },
        },
        "monthly_climatology": monthly_stats,
        "yearly_summary": yearly_stats,
        "seasonal_stats": seasonal_stats,
        "daily_series": daily_series,
        "anomaly_heatmap": {
            "years": heatmap_years,
            "months": month_labels,
            "z": heatmap_z,
        },
        "annual_rain_deviation": annual_rain_deviation,
    }


def detect_anomalies(rows: list[dict[str, Any]], location_name: str) -> dict[str, Any]:
    """Identify unusual weather days using monthly Z-score + Isolation Forest."""
    if len(rows) < 60:
        raise ValueError("Need at least 60 historical days for anomaly detection.")

    df = _to_df(rows)
    df["humidity_mean"] = df["humidity_mean"].ffill().bfill().fillna(65.0)
    df["wind_speed_max"] = df["wind_speed_max"].ffill().bfill().fillna(12.0)
    df["temp_mean"] = df["temp_mean"].ffill().bfill()

    # 1. Statistical Z-score vs same-month historical baseline
    m_stats = df.groupby("month").agg(
        temp_mu=("temp_mean", "mean"),
        temp_sd=("temp_mean", "std"),
        rain_mu=("precipitation_sum", "mean"),
        rain_sd=("precipitation_sum", "std"),
        hum_mu=("humidity_mean", "mean"),
        hum_sd=("humidity_mean", "std"),
    )
    df = df.merge(m_stats, on="month", how="left")
    df["temp_z"] = (df["temp_mean"] - df["temp_mu"]) / df["temp_sd"].replace(0, np.nan).fillna(1.0)
    df["rain_z"] = (df["precipitation_sum"] - df["rain_mu"]) / df["rain_sd"].replace(0, np.nan).fillna(1.0)
    df["hum_z"] = (df["humidity_mean"] - df["hum_mu"]) / df["hum_sd"].replace(0, np.nan).fillna(1.0)

    # 2. Multivariate Isolation Forest
    iso_features = df[["temp_mean", "precipitation_sum", "humidity_mean", "wind_speed_max"]].values
    iso = IsolationForest(n_estimators=150, contamination=0.04, random_state=42)
    iso_preds = iso.fit_predict(iso_features)
    iso_scores = iso.decision_function(iso_features)

    df["iso_anomaly"] = iso_preds == -1
    df["iso_score"] = iso_scores
    df["stat_anomaly"] = (df["temp_z"].abs() >= 2.2) | (df["rain_z"] >= 3.0) | (df["hum_z"].abs() >= 2.4)
    df["is_anomaly"] = df["iso_anomaly"] | df["stat_anomaly"]

    # Build structured Climate Anomaly Reports (prioritizing most recent 180 days, or latest overall)
    anomalies_df = df[df["is_anomaly"]].sort_values("obs_date", ascending=False)
    recent_cutoff = df["obs_date"].max() - pd.Timedelta(days=180)
    recent_anomalies_count = int((anomalies_df["obs_date"] >= recent_cutoff).sum())

    reports = []
    for _, r in anomalies_df.head(14).iterrows():
        kinds = []
        severity = "Moderate"
        if r["temp_z"] >= 2.2:
            kinds.append("Unusually high temperature")
            if r["temp_z"] >= 2.8:
                severity = "High"
        elif r["temp_z"] <= -2.2:
            kinds.append("Unusually low temperature")
            if r["temp_z"] <= -2.8:
                severity = "High"
        if r["rain_z"] >= 3.0 or r["precipitation_sum"] >= 35.0:
            kinds.append("Heavy rainfall spike")
            if r["rain_z"] >= 4.0 or r["precipitation_sum"] >= 60.0:
                severity = "High"
        if r["hum_z"] <= -2.4:
            kinds.append("Unusually low humidity")
        elif r["hum_z"] >= 2.4:
            kinds.append("Unusually high humidity")
        if not kinds:
            kinds.append("Multivariate weather outlier")

        method = (
            "Both (Z-score + Isolation Forest)"
            if (r["stat_anomaly"] and r["iso_anomaly"])
            else ("Isolation Forest" if r["iso_anomaly"] else "Statistical Z-score")
        )

        ref_low = r["temp_mu"] - 1.5 * r["temp_sd"]
        ref_high = r["temp_mu"] + 1.5 * r["temp_sd"]

        reports.append(
            {
                "date": r["obs_date"].strftime("%Y-%m-%d"),
                "category": " • ".join(kinds),
                "severity": severity,
                "method": method,
                "temp_mean": round(float(r["temp_mean"]), 1),
                "precipitation_sum": round(float(r["precipitation_sum"]), 1),
                "humidity_mean": round(float(r["humidity_mean"]), 1),
                "wind_speed_max": round(float(r["wind_speed_max"]), 1),
                "temp_z_score": round(float(r["temp_z"]), 2),
                "rain_z_score": round(float(r["rain_z"]), 2),
                "reference_range": f"{ref_low:.1f}°C to {ref_high:.1f}°C (same-month normal)",
                "analysis": (
                    f"Observed mean temperature {r['temp_mean']:.1f}°C "
                    f"(baseline {r['temp_mu']:.1f}°C, z={r['temp_z']:+.2f}) "
                    f"with {r['precipitation_sum']:.1f} mm rainfall."
                ),
                "recommendation": "Monitor local weather updates and consult relevant official meteorological advisories.",
            }
        )

    # Scatter / timeline series for last 365 days
    plot_df = df.tail(365)
    timeline = {
        "dates": plot_df["obs_date"].dt.strftime("%Y-%m-%d").tolist(),
        "temp_mean": [round(float(v), 2) for v in plot_df["temp_mean"]],
        "temp_baseline": [round(float(v), 2) for v in plot_df["temp_mu"]],
        "precipitation_sum": [round(float(v), 2) for v in plot_df["precipitation_sum"]],
        "is_anomaly": [bool(v) for v in plot_df["is_anomaly"]],
        "temp_z": [round(float(v), 2) for v in plot_df["temp_z"]],
    }

    return {
        "location_name": location_name,
        "total_days_scanned": int(len(df)),
        "total_anomalies": int(len(anomalies_df)),
        "anomaly_rate_pct": round(float(len(anomalies_df) / len(df) * 100.0), 2),
        "recent_180d_anomalies": recent_anomalies_count,
        "methods_used": [
            "Same-month Statistical Z-Score (|Z_temp| ≥ 2.2, Z_rain ≥ 3.0, |Z_humidity| ≥ 2.4)",
            "Isolation Forest Multivariate Outlier Detection (4% contamination rate)",
        ],
        "reports": reports,
        "timeline": timeline,
    }


def analyze_extreme_risk(
    live_payload: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute transparent Low / Moderate / High analytical risk indicators."""
    df = _to_df(rows) if rows else pd.DataFrame()
    forecast = live_payload.get("api_forecast_7d", [])
    current = live_payload.get("current", {})

    f_temps_max = [d["temp_max"] for d in forecast if d.get("temp_max") is not None]
    f_temps_min = [d["temp_min"] for d in forecast if d.get("temp_min") is not None]
    f_rain = [d["precipitation_sum"] or 0.0 for d in forecast]
    f_wind = [d["wind_speed_max"] or 0.0 for d in forecast]

    peak_tmax = max(f_temps_max) if f_temps_max else (current.get("temperature") or 0.0)
    low_tmin = min(f_temps_min) if f_temps_min else (current.get("temperature") or 15.0)
    peak_daily_rain = max(f_rain) if f_rain else (current.get("precipitation") or 0.0)
    total_7d_rain = sum(f_rain)
    peak_wind = max(f_wind) if f_wind else (current.get("wind_speed") or 0.0)

    # Historical context for dry spell / cold anomaly
    recent_14d_rain = float(df["precipitation_sum"].tail(14).sum()) if not df.empty else 0.0
    p10_tmin = float(df["temp_min"].quantile(0.10)) if (not df.empty and df["temp_min"].notna().any()) else 10.0
    p90_tmax = float(df["temp_max"].quantile(0.90)) if (not df.empty and df["temp_max"].notna().any()) else 35.0

    # 1. Heatwave risk
    if peak_tmax >= 40.0 or (peak_tmax >= 37.0 and peak_tmax >= p90_tmax + 2.0):
        heat_level = "High"
    elif peak_tmax >= 35.0 or peak_tmax >= p90_tmax:
        heat_level = "Moderate"
    else:
        heat_level = "Low"

    # 2. Heavy rainfall risk
    if peak_daily_rain >= 50.0 or total_7d_rain >= 120.0:
        rain_level = "High"
    elif peak_daily_rain >= 20.0 or total_7d_rain >= 50.0:
        rain_level = "Moderate"
    else:
        rain_level = "Low"

    # 3. Unusually dry period indicator
    combined_dry = recent_14d_rain + total_7d_rain
    if combined_dry < 2.0:
        dry_level = "High"
    elif combined_dry < 12.0:
        dry_level = "Moderate"
    else:
        dry_level = "Low"

    # 4. Strong wind conditions
    if peak_wind >= 50.0:
        wind_level = "High"
    elif peak_wind >= 30.0:
        wind_level = "Moderate"
    else:
        wind_level = "Low"

    # 5. Cold-weather anomaly
    if low_tmin <= 2.0 or low_tmin <= p10_tmin - 4.0:
        cold_level = "High"
    elif low_tmin <= 8.0 or low_tmin <= p10_tmin - 1.5:
        cold_level = "Moderate"
    else:
        cold_level = "Low"

    indicators = [
        {
            "id": "heatwave",
            "title": "Heatwave Conditions",
            "level": heat_level,
            "observed_metric": f"{peak_tmax:.1f} °C peak (7d max)",
            "threshold": "Low < 35°C | Moderate ≥ 35°C or P90 | High ≥ 40°C or P90+2°C",
            "context": f"Local 90th-percentile daily max is {p90_tmax:.1f}°C.",
        },
        {
            "id": "heavy_rain",
            "title": "Heavy Rainfall",
            "level": rain_level,
            "observed_metric": f"{peak_daily_rain:.1f} mm/day peak ({total_7d_rain:.1f} mm / 7d)",
            "threshold": "Low < 20 mm/d | Moderate ≥ 20 mm/d | High ≥ 50 mm/d or 120 mm/7d",
            "context": "Evaluated across the next 7-day Open-Meteo reference forecast.",
        },
        {
            "id": "dry_spell",
            "title": "Unusually Dry Period",
            "level": dry_level,
            "observed_metric": f"{recent_14d_rain:.1f} mm (past 14d) + {total_7d_rain:.1f} mm (next 7d)",
            "threshold": "Low ≥ 12 mm / 21d | Moderate < 12 mm | High < 2 mm",
            "context": "Combines trailing observed moisture deficit with upcoming 7-day forecast.",
        },
        {
            "id": "strong_wind",
            "title": "Strong Wind Conditions",
            "level": wind_level,
            "observed_metric": f"{peak_wind:.1f} km/h peak (7d max)",
            "threshold": "Low < 30 km/h | Moderate ≥ 30 km/h | High ≥ 50 km/h",
            "context": "Maximum forecasted 10m wind speed over the next 7 days.",
        },
        {
            "id": "cold_anomaly",
            "title": "Cold-Weather Anomaly",
            "level": cold_level,
            "observed_metric": f"{low_tmin:.1f} °C lowest (7d min)",
            "threshold": "Low > 8°C | Moderate ≤ 8°C or P10−1.5°C | High ≤ 2°C or P10−4°C",
            "context": f"Local 10th-percentile daily min is {p10_tmin:.1f}°C.",
        },
    ]

    score_map = {"Low": 1, "Moderate": 2, "High": 3}
    highest = max(score_map[i["level"]] for i in indicators)
    overall = {1: "Low", 2: "Moderate", 3: "High"}[highest]

    return {
        "location_name": live_payload.get("name", "Selected Location"),
        "overall_level": overall,
        "high_risk_count": sum(1 for i in indicators if i["level"] == "High"),
        "moderate_risk_count": sum(1 for i in indicators if i["level"] == "Moderate"),
        "indicators": indicators,
        "disclaimer": (
            "These are analytical risk indicators derived from historical percentiles and transparent thresholds. "
            "They are NOT official emergency warnings."
        ),
        "official_sources": [
            {"name": "India Meteorological Department (IMD)", "url": "https://mausam.imd.gov.in/"},
            {"name": "World Meteorological Organization (WMO)", "url": "https://severeweather.wmo.int/"},
            {"name": "NOAA Weather & Alerts", "url": "https://www.weather.gov/"},
        ],
    }

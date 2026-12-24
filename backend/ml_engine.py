"""NEXUS AI Machine Learning Forecasting, Persistence & What-if Engine.

Trains and evaluates multiple regression models using a strict chronological
70% Train / 15% Validation / 15% Held-out Test split to prevent leakage:
- Linear Regression (standardized baseline)
- Random Forest Regressor
- XGBoost Regressor (with GradientBoosting fallback if unavailable)
- Naive Persistence Baseline (t−1)

Supports targets: temperature (mean), temp_max, temp_min, precipitation.
Persists trained best model bundles under `trained_models/` with joblib so the
AI Prediction Centre and What-if Sensitivity Simulator execute real inference.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.preprocessing import StandardScaler

from . import config

try:
    from xgboost import XGBRegressor

    HAS_XGBOOST = True
except Exception:
    HAS_XGBOOST = False

TARGET_MAP: dict[str, tuple[str, str, str]] = {
    "temperature": ("temp_mean", "°C", "daily mean temperature"),
    "temp_max": ("temp_max", "°C", "daily maximum temperature"),
    "temp_min": ("temp_min", "°C", "daily minimum temperature"),
    "precipitation": ("precipitation_sum", "mm", "daily rainfall"),
}

FEATURE_LABELS: dict[str, str] = {
    "target_lag_1": "Yesterday's value (t−1)",
    "target_lag_2": "2 days ago (t−2)",
    "target_lag_3": "3 days ago (t−3)",
    "target_lag_7": "Last week same day (t−7)",
    "target_roll_7": "7-day rolling mean",
    "target_roll_14": "14-day rolling mean",
    "target_roll_30": "30-day rolling mean",
    "humidity_lag_1": "Recent humidity (%)",
    "wind_lag_1": "Recent wind speed (km/h)",
    "pressure_lag_1": "Recent pressure (hPa)",
    "rain_lag_1": "Yesterday's rainfall (mm)",
    "rain_roll_7": "7-day rainfall total (mm)",
    "diurnal_lag_1": "Yesterday's temp range (°C)",
    "temp_lag_1": "Yesterday's mean temp (°C)",
    "temp_roll_7": "7-day avg temperature (°C)",
    "sin_doy": "Seasonal cycle (sin)",
    "cos_doy": "Seasonal cycle (cos)",
}


def _safe_slug(location_key: str, target: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", f"{location_key}_{target}")
    return f"{cleaned}.joblib"


def model_file_path(location_key: str, target: str) -> Path:
    return config.TRAINED_MODELS_DIR / _safe_slug(location_key, target)


def list_saved_models() -> list[dict[str, Any]]:
    """List persisted joblib model artifacts for the Admin dashboard."""
    config.TRAINED_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for path in sorted(config.TRAINED_MODELS_DIR.glob("*.joblib")):
        try:
            bundle = joblib.load(path)
            stat = path.stat()
            out.append(
                {
                    "filename": path.name,
                    "location_name": bundle.get("location_name", path.stem),
                    "location_key": bundle.get("location_key", ""),
                    "target": bundle.get("target", ""),
                    "best_model": bundle.get("best_model", ""),
                    "test_rmse": bundle.get("test_rmse"),
                    "test_r2": bundle.get("test_r2"),
                    "size_kb": round(stat.st_size / 1024.0, 1),
                    "trained_at": bundle.get("trained_at", ""),
                }
            )
        except Exception:
            out.append({"filename": path.name, "error": "Unreadable artifact"})
    return out


def _prepare_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["obs_date"] = pd.to_datetime(df["obs_date"])
    df = df.sort_values("obs_date").drop_duplicates(subset=["obs_date"]).reset_index(drop=True)
    numeric_cols = [
        "temp_mean",
        "temp_max",
        "temp_min",
        "precipitation_sum",
        "humidity_mean",
        "wind_speed_max",
        "pressure_mean",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan

    df[numeric_cols] = df[numeric_cols].ffill().bfill()
    df["precipitation_sum"] = df["precipitation_sum"].fillna(0.0).clip(lower=0.0)
    df["humidity_mean"] = df["humidity_mean"].fillna(65.0)
    df["wind_speed_max"] = df["wind_speed_max"].fillna(12.0)
    df["pressure_mean"] = df["pressure_mean"].fillna(1013.0)
    df["diurnal_range"] = (df["temp_max"] - df["temp_min"]).clip(lower=0.0)
    return df


def _build_features(df: pd.DataFrame, target_col: str) -> tuple[pd.DataFrame, list[str]]:
    feat = pd.DataFrame(index=df.index)
    s = df[target_col]

    # Strictly lagged features (t-k) to prevent future leakage
    feat["target_lag_1"] = s.shift(1)
    feat["target_lag_2"] = s.shift(2)
    feat["target_lag_3"] = s.shift(3)
    feat["target_lag_7"] = s.shift(7)
    feat["target_roll_7"] = s.shift(1).rolling(7, min_periods=3).mean()
    feat["target_roll_14"] = s.shift(1).rolling(14, min_periods=5).mean()
    feat["target_roll_30"] = s.shift(1).rolling(30, min_periods=10).mean()

    feat["humidity_lag_1"] = df["humidity_mean"].shift(1)
    feat["wind_lag_1"] = df["wind_speed_max"].shift(1)
    feat["pressure_lag_1"] = df["pressure_mean"].shift(1)
    feat["rain_lag_1"] = df["precipitation_sum"].shift(1)
    feat["rain_roll_7"] = df["precipitation_sum"].shift(1).rolling(7, min_periods=3).sum()
    feat["diurnal_lag_1"] = df["diurnal_range"].shift(1)

    if target_col != "temp_mean":
        feat["temp_lag_1"] = df["temp_mean"].shift(1)
        feat["temp_roll_7"] = df["temp_mean"].shift(1).rolling(7, min_periods=3).mean()

    doy = df["obs_date"].dt.day_of_year.astype(float)
    feat["sin_doy"] = np.sin(2.0 * np.pi * doy / 365.25)
    feat["cos_doy"] = np.cos(2.0 * np.pi * doy / 365.25)

    return feat, list(feat.columns)


def _safe_float(val: float) -> float:
    if val is None or not math.isfinite(float(val)):
        return 0.0
    return round(float(val), 3)


def _extract_feature_importance(model_name: str, model: Any, feature_cols: list[str]) -> list[dict[str, Any]]:
    if model_name == "Linear Regression":
        raw_imp = np.abs(np.asarray(model.coef_, dtype=float))
    elif hasattr(model, "feature_importances_"):
        raw_imp = np.asarray(model.feature_importances_, dtype=float)
    else:
        raw_imp = np.ones(len(feature_cols), dtype=float)

    total = float(raw_imp.sum())
    norm = (raw_imp / total) * 100.0 if total > 0 else np.ones(len(feature_cols)) / len(feature_cols) * 100.0
    items = [
        {
            "feature": col,
            "label": FEATURE_LABELS.get(col, col),
            "importance_pct": round(float(pct), 2),
        }
        for col, pct in zip(feature_cols, norm)
    ]
    items.sort(key=lambda x: x["importance_pct"], reverse=True)
    return items


def _latest_baseline_vector(df: pd.DataFrame, target_col: str, f_date: date) -> dict[str, float]:
    history_vals = df[target_col].astype(float).values[-40:]
    rain_vals = df["precipitation_sum"].astype(float).values[-40:]
    temp_vals = df["temp_mean"].astype(float).values[-40:]
    doy = float(f_date.timetuple().tm_yday)

    row: dict[str, float] = {
        "target_lag_1": float(history_vals[-1]),
        "target_lag_2": float(history_vals[-2]),
        "target_lag_3": float(history_vals[-3]),
        "target_lag_7": float(history_vals[-7]),
        "target_roll_7": float(np.mean(history_vals[-7:])),
        "target_roll_14": float(np.mean(history_vals[-14:])),
        "target_roll_30": float(np.mean(history_vals[-30:])),
        "humidity_lag_1": float(df["humidity_mean"].iloc[-1]),
        "wind_lag_1": float(df["wind_speed_max"].iloc[-1]),
        "pressure_lag_1": float(df["pressure_mean"].iloc[-1]),
        "rain_lag_1": float(rain_vals[-1]),
        "rain_roll_7": float(np.sum(rain_vals[-7:])),
        "diurnal_lag_1": float(df["diurnal_range"].iloc[-1]),
        "sin_doy": math.sin(2.0 * math.pi * doy / 365.25),
        "cos_doy": math.cos(2.0 * math.pi * doy / 365.25),
    }
    if target_col != "temp_mean":
        row["temp_lag_1"] = float(temp_vals[-1])
        row["temp_roll_7"] = float(np.mean(temp_vals[-7:]))
    return row


def _build_recursive_forecast(
    df: pd.DataFrame,
    target_col: str,
    best_model: Any,
    best_scaler: Optional[StandardScaler],
    feature_cols: list[str],
    rmse: float,
    horizon_days: int,
    api_forecast: Optional[list[dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    history_vals = list(df[target_col].astype(float).values[-40:])
    rain_vals = list(df["precipitation_sum"].astype(float).values[-40:])
    temp_vals = list(df["temp_mean"].astype(float).values[-40:])
    last_hum = float(df["humidity_mean"].iloc[-1])
    last_wind = float(df["wind_speed_max"].iloc[-1])
    last_pres = float(df["pressure_mean"].iloc[-1])
    last_diurnal = float(df["diurnal_range"].iloc[-1])
    recent_diurnal = float(df["diurnal_range"].tail(14).mean())
    if not math.isfinite(recent_diurnal) or recent_diurnal <= 0:
        recent_diurnal = 6.5

    start_date = date.today()
    if api_forecast and len(api_forecast) > 0:
        try:
            start_date = date.fromisoformat(api_forecast[0]["date"])
        except Exception:
            start_date = date.today()
    api_by_date = {row["date"]: row for row in (api_forecast or [])}

    api_key_map = {
        "temp_mean": "temp_mean",
        "temp_max": "temp_max",
        "temp_min": "temp_min",
        "precipitation_sum": "precipitation_sum",
    }
    api_field = api_key_map.get(target_col, "temp_mean")

    predictions: list[dict[str, Any]] = []
    for step in range(1, horizon_days + 1):
        f_date = start_date + timedelta(days=step - 1)
        doy = float(f_date.timetuple().tm_yday)
        row_dict: dict[str, float] = {
            "target_lag_1": history_vals[-1],
            "target_lag_2": history_vals[-2],
            "target_lag_3": history_vals[-3],
            "target_lag_7": history_vals[-7],
            "target_roll_7": float(np.mean(history_vals[-7:])),
            "target_roll_14": float(np.mean(history_vals[-14:])),
            "target_roll_30": float(np.mean(history_vals[-30:])),
            "humidity_lag_1": last_hum,
            "wind_lag_1": last_wind,
            "pressure_lag_1": last_pres,
            "rain_lag_1": rain_vals[-1],
            "rain_roll_7": float(np.sum(rain_vals[-7:])),
            "diurnal_lag_1": last_diurnal,
            "sin_doy": math.sin(2.0 * math.pi * doy / 365.25),
            "cos_doy": math.cos(2.0 * math.pi * doy / 365.25),
        }
        if target_col != "temp_mean":
            row_dict["temp_lag_1"] = temp_vals[-1]
            row_dict["temp_roll_7"] = float(np.mean(temp_vals[-7:]))

        X_step = pd.DataFrame([row_dict])[feature_cols]
        X_in = best_scaler.transform(X_step) if best_scaler is not None else X_step.values
        pred = float(best_model.predict(X_in)[0])
        if target_col == "precipitation_sum":
            pred = max(0.0, pred)

        band = 1.28 * max(rmse, 0.2) * math.sqrt(1.0 + 0.14 * (step - 1))
        lower = max(0.0, pred - band) if target_col == "precipitation_sum" else pred - band
        upper = pred + band

        api_ref = api_by_date.get(f_date.isoformat())
        api_val = api_ref.get(api_field) if api_ref else None

        entry: dict[str, Any] = {
            "date": f_date.isoformat(),
            "horizon_step": step,
            "ml_prediction": round(pred, 2),
            "lower_bound": round(lower, 2),
            "upper_bound": round(upper, 2),
            "api_reference": round(float(api_val), 2) if api_val is not None else None,
        }
        if target_col == "temp_mean":
            entry["ml_temp_max"] = round(pred + recent_diurnal * 0.52, 2)
            entry["ml_temp_min"] = round(pred - recent_diurnal * 0.48, 2)
        predictions.append(entry)

        history_vals.append(pred)
        if target_col == "precipitation_sum":
            rain_vals.append(pred)
        elif target_col == "temp_mean":
            temp_vals.append(pred)

    return predictions


def _generate_explanation(
    location_name: str,
    target_label: str,
    unit: str,
    best_model: str,
    best_metrics: dict[str, Any],
    feature_importance: list[dict[str, Any]],
    forecast: list[dict[str, Any]],
    recent_mean: float,
    overall_mean: float,
) -> dict[str, Any]:
    top3 = feature_importance[:3]
    first_val = forecast[0]["ml_prediction"]
    last_val = forecast[-1]["ml_prediction"]
    delta = last_val - first_val
    if abs(delta) < (0.4 if unit == "°C" else 0.6):
        trend_word = "relatively steady"
    elif delta > 0:
        trend_word = f"trending upward (+{delta:.1f} {unit})"
    else:
        trend_word = f"trending downward ({delta:.1f} {unit})"

    diff_from_hist = recent_mean - overall_mean
    context_clause = (
        f"Recent observations average {recent_mean:.1f} {unit}, which is "
        f"{abs(diff_from_hist):.1f} {unit} {'above' if diff_from_hist >= 0 else 'below'} "
        f"the multi-year historical mean ({overall_mean:.1f} {unit})."
    )
    driver_clause = (
        f"Top statistical input signals in {best_model} (correlations, not proven physical causes) are "
        + ", ".join(f"{d['label']} ({d['importance_pct']:.1f}%)" for d in top3)
        + "."
    )

    limitation = (
        "Rainfall is highly non-linear and sparse; regression models often under-predict sudden convective storms."
        if unit == "mm"
        else "Local ML predictions capture recent persistence and seasonality but cannot see approaching synoptic fronts."
    )

    return {
        "headline": f"{location_name}: {target_label.capitalize()} {trend_word}",
        "narrative": (
            f"For {location_name}, the independent ML model ({best_model}) projects {target_label} "
            f"to remain {trend_word} over the next {len(forecast)} days "
            f"(Day 1: {first_val:.1f} {unit} → Day {len(forecast)}: {last_val:.1f} {unit}). "
            f"{context_clause} {driver_clause}"
        ),
        "uncertainty_note": (
            f"Evaluated on strictly held-out test observations: RMSE = {best_metrics['rmse']:.2f} {unit}, "
            f"MAE = {best_metrics['mae']:.2f} {unit}, R² = {best_metrics['r2']:.3f}. "
            f"Shaded bands represent approximate 80% empirical prediction intervals that widen over time."
        ),
        "scientific_boundary": (
            f"ML forecasts are statistical predictions trained on local historical data and differ from operational "
            f"physics-based NWP forecasts (Open-Meteo). {limitation}"
        ),
        "top_drivers": top3,
    }


def train_and_forecast(
    rows: list[dict[str, Any]],
    location_name: str,
    target: str = "temperature",
    horizon_days: int = 7,
    api_forecast: Optional[list[dict[str, Any]]] = None,
    location_key: str = "",
) -> dict[str, Any]:
    """Train Linear Regression, Random Forest, and XGBoost with chronological 70/15/15 split."""
    if len(rows) < 200:
        raise ValueError(f"Insufficient historical data ({len(rows)} rows). Need at least 200 daily observations.")

    if target not in TARGET_MAP:
        raise ValueError(f"Unsupported target '{target}'. Choose from {list(TARGET_MAP.keys())}.")

    target_col, unit, target_label = TARGET_MAP[target]
    horizon_days = max(1, min(7, int(horizon_days)))

    df = _prepare_dataframe(rows)
    feat_df, feature_cols = _build_features(df, target_col)
    valid_mask = feat_df.notna().all(axis=1) & df[target_col].notna()

    X_all = feat_df.loc[valid_mask, feature_cols]
    y_all = df.loc[valid_mask, target_col]
    dates_all = df.loc[valid_mask, "obs_date"].dt.strftime("%Y-%m-%d").tolist()

    # Chronological 70% Train / 15% Validation / 15% Held-out Test split
    n = len(X_all)
    train_end = int(n * 0.70)
    val_end = int(n * 0.85)
    X_train, y_train = X_all.iloc[:train_end], y_all.iloc[:train_end]
    X_val, y_val = X_all.iloc[train_end:val_end], y_all.iloc[train_end:val_end]
    X_test, y_test = X_all.iloc[val_end:], y_all.iloc[val_end:]
    test_dates = dates_all[val_end:]

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_val_scaled = scaler.transform(X_val)
    X_test_scaled = scaler.transform(X_test)

    xgb_label = "XGBoost Regressor" if HAS_XGBOOST else "Gradient Boosting Regressor"
    models: dict[str, tuple[Any, Optional[StandardScaler]]] = {
        "Linear Regression": (LinearRegression(), scaler),
        "Random Forest Regressor": (
            RandomForestRegressor(n_estimators=140, max_depth=12, min_samples_leaf=3, random_state=42, n_jobs=-1),
            None,
        ),
        xgb_label: (
            XGBRegressor(
                n_estimators=160,
                max_depth=5,
                learning_rate=0.055,
                subsample=0.85,
                colsample_bytree=0.85,
                random_state=42,
                n_jobs=-1,
                verbosity=0,
            )
            if HAS_XGBOOST
            else GradientBoostingRegressor(n_estimators=140, max_depth=4, learning_rate=0.06, random_state=42),
            None,
        ),
    }

    y_persist = X_test["target_lag_1"].values
    persist_metrics = {
        "model": "Persistence Baseline (t−1)",
        "val_rmse": _safe_float(math.sqrt(mean_squared_error(y_val, X_val["target_lag_1"].values))),
        "mae": _safe_float(mean_absolute_error(y_test, y_persist)),
        "rmse": _safe_float(math.sqrt(mean_squared_error(y_test, y_persist))),
        "r2": _safe_float(r2_score(y_test, y_persist)),
        "is_baseline": True,
    }

    metrics_list: list[dict[str, Any]] = []
    fitted_models: dict[str, tuple[Any, Optional[StandardScaler], np.ndarray]] = {}
    val_preds_map: dict[str, np.ndarray] = {}

    for name, (model, mdl_scaler) in models.items():
        if mdl_scaler is not None:
            model.fit(X_train_scaled, y_train)
            val_preds = model.predict(X_val_scaled)
            test_preds = model.predict(X_test_scaled)
        else:
            model.fit(X_train.values, y_train)
            val_preds = model.predict(X_val.values)
            test_preds = model.predict(X_test.values)

        if target_col == "precipitation_sum":
            val_preds = np.clip(val_preds, 0.0, None)
            test_preds = np.clip(test_preds, 0.0, None)

        metrics_list.append(
            {
                "model": name,
                "val_rmse": _safe_float(math.sqrt(mean_squared_error(y_val, val_preds))),
                "mae": _safe_float(mean_absolute_error(y_test, test_preds)),
                "rmse": _safe_float(math.sqrt(mean_squared_error(y_test, test_preds))),
                "r2": _safe_float(r2_score(y_test, test_preds)),
                "is_baseline": False,
            }
        )
        fitted_models[name] = (model, mdl_scaler, test_preds)
        val_preds_map[name] = val_preds

    # Inverse-validation-RMSE weighted NEXUS Ensemble (zero test-set leakage!)
    raw_weights = {m["model"]: 1.0 / max(m["val_rmse"], 0.05) for m in metrics_list}
    w_sum = sum(raw_weights.values())
    ensemble_weights = {k: round(v / w_sum, 3) for k, v in raw_weights.items()}
    ens_val = sum(val_preds_map[k] * (raw_weights[k] / w_sum) for k in raw_weights)
    ens_test = sum(fitted_models[k][2] * (raw_weights[k] / w_sum) for k in raw_weights)
    if target_col == "precipitation_sum":
        ens_val = np.clip(ens_val, 0.0, None)
        ens_test = np.clip(ens_test, 0.0, None)
    ensemble_metrics = {
        "model": "NEXUS Ensemble (Inv-RMSE)",
        "val_rmse": _safe_float(math.sqrt(mean_squared_error(y_val, ens_val))),
        "mae": _safe_float(mean_absolute_error(y_test, ens_test)),
        "rmse": _safe_float(math.sqrt(mean_squared_error(y_test, ens_test))),
        "r2": _safe_float(r2_score(y_test, ens_test)),
        "is_baseline": False,
        "is_ensemble": True,
    }

    # Choose best individual persisted model strictly by VALIDATION RMSE
    metrics_list.sort(key=lambda m: m["val_rmse"])
    best_entry = metrics_list[0]
    best_model_name = best_entry["model"]
    best_model, best_scaler, best_test_preds = fitted_models[best_model_name]

    feature_importance = _extract_feature_importance(best_model_name, best_model, feature_cols)

    # Refit winning model on full archive for live forecast & What-if inference
    if best_scaler is not None:
        final_scaler = StandardScaler()
        best_model.fit(final_scaler.fit_transform(X_all), y_all)
    else:
        final_scaler = None
        best_model.fit(X_all.values, y_all)

    # Real local feature contributions (signed sensitivity relative to archive mean)
    latest_row_df = X_all.iloc[[-1]]
    mean_row_df = pd.DataFrame([X_all.mean()], columns=feature_cols)
    if final_scaler is not None:
        base_pred_local = float(best_model.predict(final_scaler.transform(mean_row_df))[0])
        latest_pred_local = float(best_model.predict(final_scaler.transform(latest_row_df))[0])
    else:
        base_pred_local = float(best_model.predict(mean_row_df.values)[0])
        latest_pred_local = float(best_model.predict(latest_row_df.values)[0])

    local_contributions = []
    for col in feature_cols:
        perturbed = latest_row_df.copy()
        perturbed[col] = mean_row_df[col].values[0]
        p_in = final_scaler.transform(perturbed) if final_scaler is not None else perturbed.values
        delta = latest_pred_local - float(best_model.predict(p_in)[0])
        local_contributions.append(
            {
                "feature": col,
                "label": FEATURE_LABELS.get(col, col),
                "impact": round(float(delta), 3),
                "abs_impact": round(abs(float(delta)), 3),
            }
        )
    local_contributions.sort(key=lambda x: x["abs_impact"], reverse=True)

    forecast = _build_recursive_forecast(
        df=df,
        target_col=target_col,
        best_model=best_model,
        best_scaler=final_scaler,
        feature_cols=feature_cols,
        rmse=best_entry["rmse"],
        horizon_days=horizon_days,
        api_forecast=api_forecast,
    )

    # Append ensemble summary right into returned metrics list
    metrics_with_ensemble = sorted(metrics_list + [ensemble_metrics], key=lambda m: m["val_rmse"])
    saved_path_str = ""
    if location_key:
        artifact_path = model_file_path(location_key, target)
        baseline_vec = _latest_baseline_vector(df, target_col, date.today())
        joblib.dump(
            {
                "location_key": location_key,
                "location_name": location_name,
                "target": target,
                "target_col": target_col,
                "unit": unit,
                "best_model": best_model_name,
                "model": best_model,
                "scaler": final_scaler,
                "feature_cols": feature_cols,
                "baseline_inputs": baseline_vec,
                "test_rmse": best_entry["rmse"],
                "test_mae": best_entry["mae"],
                "test_r2": best_entry["r2"],
                "trained_at": datetime.now(timezone.utc).isoformat(),
            },
            artifact_path,
        )
        saved_path_str = artifact_path.name

    tail_n = min(90, len(test_dates))
    test_comparison = [
        {"date": d, "actual": round(float(a), 2), "predicted": round(float(p), 2)}
        for d, a, p in zip(test_dates[-tail_n:], y_test.values[-tail_n:], best_test_preds[-tail_n:])
    ]

    explanation = _generate_explanation(
        location_name=location_name,
        target_label=target_label,
        unit=unit,
        best_model=best_model_name,
        best_metrics=best_entry,
        feature_importance=feature_importance,
        forecast=forecast,
        recent_mean=float(df[target_col].tail(14).mean()),
        overall_mean=float(df[target_col].mean()),
    )

    return {
        "location_name": location_name,
        "target": target,
        "unit": unit,
        "horizon_days": horizon_days,
        "best_model": best_model_name,
        "has_xgboost": HAS_XGBOOST,
        "model_artifact": saved_path_str,
        "train_rows": int(len(X_train)),
        "val_rows": int(len(X_val)),
        "test_rows": int(len(X_test)),
        "split_method": "Chronological 70% Train / 15% Validation / 15% Held-out Test",
        "data_range": {
            "start": dates_all[0],
            "val_date": dates_all[train_end],
            "split_date": test_dates[0],
            "end": dates_all[-1],
        },
        "metrics": metrics_with_ensemble + [persist_metrics],
        "ensemble_weights": ensemble_weights,
        "feature_importance": feature_importance,
        "local_contributions": local_contributions,
        "baseline_mean_pred": round(base_pred_local, 2),
        "latest_local_pred": round(latest_pred_local, 2),
        "test_comparison": test_comparison,
        "forecast": forecast,
        "explanation": explanation,
    }


def run_what_if_simulation(
    rows: list[dict[str, Any]],
    location_key: str,
    location_name: str,
    target: str = "temperature",
    adjustments: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Run model sensitivity analysis using the persisted trained ML model.

    If a saved artifact for (location_key, target) does not exist yet, trains and saves it first.
    """
    artifact_path = model_file_path(location_key, target)
    if not artifact_path.is_file():
        train_and_forecast(rows, location_name, target=target, horizon_days=7, location_key=location_key)

    bundle = joblib.load(artifact_path)
    model = bundle["model"]
    scaler = bundle["scaler"]
    feature_cols = bundle["feature_cols"]
    base_inputs: dict[str, float] = dict(bundle["baseline_inputs"])
    unit = bundle["unit"]
    target_col = bundle["target_col"]

    # Predict baseline Day-1 output
    X_base = pd.DataFrame([base_inputs])[feature_cols]
    X_base_in = scaler.transform(X_base) if scaler is not None else X_base.values
    baseline_pred = float(model.predict(X_base_in)[0])
    if target_col == "precipitation_sum":
        baseline_pred = max(0.0, baseline_pred)

    # Apply supported user adjustments (deltas or direct overrides)
    adj = adjustments or {}
    sim_inputs = dict(base_inputs)
    if "temp_delta" in adj and adj["temp_delta"] is not None:
        dt = float(adj["temp_delta"])
        if target_col in ("temp_mean", "temp_max", "temp_min"):
            for k in ("target_lag_1", "target_lag_2", "target_lag_3", "target_roll_7", "target_roll_14"):
                sim_inputs[k] = sim_inputs[k] + dt
        else:
            sim_inputs["temp_lag_1"] = sim_inputs.get("temp_lag_1", 25.0) + dt
            sim_inputs["temp_roll_7"] = sim_inputs.get("temp_roll_7", 25.0) + dt

    if "humidity_pct" in adj and adj["humidity_pct"] is not None:
        sim_inputs["humidity_lag_1"] = max(0.0, min(100.0, float(adj["humidity_pct"])))
    if "wind_speed" in adj and adj["wind_speed"] is not None:
        sim_inputs["wind_lag_1"] = max(0.0, min(160.0, float(adj["wind_speed"])))
    if "pressure_hpa" in adj and adj["pressure_hpa"] is not None:
        sim_inputs["pressure_lag_1"] = max(940.0, min(1060.0, float(adj["pressure_hpa"])))
    if "recent_rainfall_mm" in adj and adj["recent_rainfall_mm"] is not None:
        rain_val = max(0.0, min(300.0, float(adj["recent_rainfall_mm"])))
        sim_inputs["rain_lag_1"] = rain_val
        sim_inputs["rain_roll_7"] = max(rain_val, sim_inputs.get("rain_roll_7", 0.0) + (rain_val - base_inputs["rain_lag_1"]))

    X_sim = pd.DataFrame([sim_inputs])[feature_cols]
    X_sim_in = scaler.transform(X_sim) if scaler is not None else X_sim.values
    simulated_pred = float(model.predict(X_sim_in)[0])
    if target_col == "precipitation_sum":
        simulated_pred = max(0.0, simulated_pred)

    delta_out = simulated_pred - baseline_pred

    return {
        "location_name": location_name,
        "target": target,
        "unit": unit,
        "model_used": bundle["best_model"],
        "model_artifact": artifact_path.name,
        "baseline_prediction": round(baseline_pred, 2),
        "simulated_prediction": round(simulated_pred, 2),
        "delta": round(delta_out, 2),
        "test_rmse": bundle.get("test_rmse"),
        "baseline_inputs": {
            "humidity_pct": round(base_inputs["humidity_lag_1"], 1),
            "wind_speed": round(base_inputs["wind_lag_1"], 1),
            "pressure_hpa": round(base_inputs["pressure_lag_1"], 1),
            "recent_rainfall_mm": round(base_inputs["rain_lag_1"], 1),
            "target_lag_1": round(base_inputs["target_lag_1"], 2),
        },
        "simulated_inputs": {
            "humidity_pct": round(sim_inputs["humidity_lag_1"], 1),
            "wind_speed": round(sim_inputs["wind_lag_1"], 1),
            "pressure_hpa": round(sim_inputs["pressure_lag_1"], 1),
            "recent_rainfall_mm": round(sim_inputs["rain_lag_1"], 1),
            "target_lag_1": round(sim_inputs["target_lag_1"], 2),
        },
        "warning": (
            "Model sensitivity analysis only — NOT a scientifically validated simulation of how modifying "
            "the real atmosphere would change future weather."
        ),
    }

"""NEXUS AI FastAPI Application Server (Full Hackathon Edition).

Preserves all existing weather/ML/analytics endpoints and adds:
- Secure scrypt authentication & HMAC-SHA256 expiring session tokens
- Protected user profiles, saved locations, recent searches & prediction history
- Protected Administrator dashboard APIs (users, datasets, models, errors, health)
- What-if Model Sensitivity Simulator using persisted joblib models
- Context-aware NEXUS AI Intelligent Voice & Chat Assistant API
- Optional NASA POWER solar/climate reference API
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Any, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import analytics, assistant, auth, config, database as db, ml_engine, translator, weather_client

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    weather_client.seed_curated_cities()
    auth.seed_default_accounts()
    yield


app = FastAPI(
    title="NEXUS AI – Global Intelligent Weather & Climate Analytics API",
    version="2.0.0",
    description="Real-time weather monitoring, chronological ML forecasting, climate analytics, anomaly detection, explainable AI, what-if simulator, and voice/chat assistant.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def log_http_errors(request: Request, exc: HTTPException):
    if exc.status_code >= 500:
        db.log_error(request.method, request.url.path, exc.status_code, str(exc.detail))
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def log_unhandled_errors(request: Request, exc: Exception):
    db.log_error(request.method, request.url.path, 500, str(exc))
    return JSONResponse(status_code=500, content={"detail": "Internal server error. Please check logs."})


# -------------------- Schemas --------------------

class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=80)
    preferred_unit: Optional[Literal["C", "F"]] = None
    preferred_lang: Optional[Literal["en-US", "ta-IN"]] = None
    default_city: Optional[str] = Field(None, max_length=80)


class SavedLocationRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    country: str = ""
    admin1: str = ""
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


class ForecastRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    country: str = ""
    target: Literal["temperature", "temp_max", "temp_min", "precipitation"] = "temperature"
    horizon_days: int = Field(7, ge=1, le=7)
    years: int = Field(4, ge=2, le=8)


class WhatIfRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    target: Literal["temperature", "temp_max", "temp_min", "precipitation"] = "temperature"
    temp_delta: Optional[float] = Field(0.0, ge=-15, le=15)
    humidity_pct: Optional[float] = Field(None, ge=0, le=100)
    wind_speed: Optional[float] = Field(None, ge=0, le=160)
    pressure_hpa: Optional[float] = Field(None, ge=940, le=1060)
    recent_rainfall_mm: Optional[float] = Field(None, ge=0, le=300)


class CompareCity(BaseModel):
    name: str
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    country: str = ""


class CompareRequest(BaseModel):
    cities: list[CompareCity] = Field(..., min_length=2, max_length=5)


class AssistantChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=500)
    session_id: str = Field("default", min_length=1, max_length=80)
    language: str = Field("en-US", max_length=12)
    active_city: Optional[CompareCity] = None


class UserStatusRequest(BaseModel):
    is_active: bool


# -------------------- Health & Meta --------------------

@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "NEXUS AI",
        "version": "2.0.0",
        "xgboost_available": ml_engine.HAS_XGBOOST,
        "llm_configured": bool(config.LLM_API_KEY),
        "db_stats": db.get_db_stats(),
    }


# -------------------- Authentication --------------------

@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
async def register(req: RegisterRequest, response: Response) -> dict[str, Any]:
    email_norm = req.email.strip().lower()
    if not EMAIL_RE.match(email_norm):
        raise HTTPException(status_code=400, detail="Please provide a valid email address.")
    if db.get_user_by_email(email_norm):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = db.create_user(
        full_name=req.full_name,
        email=email_norm,
        password_hash=auth.hash_password(req.password),
        role="user",
    )
    if not user:
        raise HTTPException(status_code=409, detail="Unable to register user with this email.")
    token, exp = auth.create_access_token(user["id"], user["email"], user["role"])
    response.set_cookie("nexus_token", token, httponly=True, samesite="lax", max_age=config.TOKEN_EXPIRE_HOURS * 3600)
    return {"token": token, "expires_at": exp, "user": user}


@app.post("/api/auth/login")
async def login(req: LoginRequest, response: Response) -> dict[str, Any]:
    user_full = db.get_user_by_email(req.email, include_hash=True)
    if not user_full or not auth.verify_password(req.password, user_full["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if not user_full.get("is_active", 1):
        raise HTTPException(status_code=403, detail="This account has been deactivated by an administrator.")
    db.update_user_last_login(user_full["id"])
    user_public = db.get_user_by_id(user_full["id"])
    token, exp = auth.create_access_token(user_public["id"], user_public["email"], user_public["role"])
    response.set_cookie("nexus_token", token, httponly=True, samesite="lax", max_age=config.TOKEN_EXPIRE_HOURS * 3600)
    return {"token": token, "expires_at": exp, "user": user_public}


@app.post("/api/auth/admin-login")
async def admin_login(req: LoginRequest, response: Response) -> dict[str, Any]:
    """Separate protected administrator login enforcing server-side role == 'admin'."""
    user_full = db.get_user_by_email(req.email, include_hash=True)
    if not user_full or not auth.verify_password(req.password, user_full["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid administrator credentials.")
    if not user_full.get("is_active", 1):
        raise HTTPException(status_code=403, detail="This account has been deactivated.")
    if user_full.get("role") != "admin":
        raise HTTPException(
            status_code=403,
            detail="Access denied: this portal requires administrator privileges.",
        )
    db.update_user_last_login(user_full["id"])
    user_public = db.get_user_by_id(user_full["id"])
    token, exp = auth.create_access_token(user_public["id"], user_public["email"], user_public["role"])
    response.set_cookie("nexus_token", token, httponly=True, samesite="lax", max_age=config.TOKEN_EXPIRE_HOURS * 3600)
    return {"token": token, "expires_at": exp, "user": user_public}


@app.post("/api/auth/logout")
async def logout(response: Response) -> dict[str, str]:
    response.delete_cookie("nexus_token")
    return {"status": "logged_out"}


@app.get("/api/auth/me")
async def me(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    return {"user": user}


# -------------------- Profile & User History (Protected) --------------------

def _normalize_places(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        n_name, n_country, n_aka = weather_client.normalize_place_names(
            item.get("name", ""), item.get("country", "")
        )
        out.append({**item, "name": n_name, "country": n_country, "also_known_as": n_aka})
    return out


@app.get("/api/profile")
async def get_profile(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    return {
        "user": user,
        "saved_locations": _normalize_places(db.list_saved_locations(user["id"])),
        "recent_searches": _normalize_places(db.list_recent_searches(user["id"])),
        "predictions": db.get_recent_model_runs(limit=15, user_id=user["id"]),
    }


@app.put("/api/profile")
async def update_profile(req: ProfileUpdateRequest, user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    updated = db.update_user_profile(
        user["id"],
        full_name=req.full_name,
        preferred_unit=req.preferred_unit,
        preferred_lang=req.preferred_lang,
        default_city=req.default_city,
    )
    return {"user": updated}


@app.get("/api/profile/saved-locations")
async def get_saved_locations(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    return {"saved_locations": _normalize_places(db.list_saved_locations(user["id"]))}


@app.post("/api/profile/saved-locations", status_code=status.HTTP_201_CREATED)
async def add_saved_location(req: SavedLocationRequest, user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    norm_name, norm_country, _ = weather_client.normalize_place_names(req.name, req.country)
    saved = db.add_saved_location(user["id"], norm_name, norm_country, req.admin1, req.latitude, req.longitude)
    return {"saved_location": saved}


@app.delete("/api/profile/saved-locations/{loc_id}")
async def remove_saved_location(loc_id: int, user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    deleted = db.delete_saved_location(user["id"], loc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Saved location not found.")
    return {"deleted": True}


@app.get("/api/profile/recent-searches")
async def get_recent_searches(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    return {"recent_searches": _normalize_places(db.list_recent_searches(user["id"]))}


@app.get("/api/profile/predictions")
async def get_user_predictions(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    return {"predictions": db.get_recent_model_runs(limit=20, user_id=user["id"])}


# -------------------- Cities & Weather Data --------------------

@app.get("/api/cities/curated")
async def curated_cities() -> dict[str, Any]:
    return {"cities": weather_client.CURATED_CITIES}


@app.get("/api/cities/search")
async def search_cities(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    try:
        results = await weather_client.search_locations(q, count=8)
        return {"query": q, "results": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Geocoding lookup failed: {exc}") from exc


@app.get("/api/weather/global")
async def global_weather_snapshot(refresh: bool = Query(False)) -> dict[str, Any]:
    try:
        cities = await weather_client.fetch_global_snapshot(force_refresh=refresh)
        temps = [c["temperature"] for c in cities if c["temperature"] is not None]
        hottest = max((c for c in cities if c["temperature"] is not None), key=lambda x: x["temperature"], default=None)
        coldest = min((c for c in cities if c["temperature"] is not None), key=lambda x: x["temperature"], default=None)
        wettest = max((c for c in cities if c["precipitation_today"] is not None), key=lambda x: x["precipitation_today"], default=None)
        return {
            "source": "Open-Meteo Live Snapshot",
            "city_count": len(cities),
            "avg_temperature": round(sum(temps) / len(temps), 1) if temps else None,
            "hottest": hottest,
            "coldest": coldest,
            "wettest": wettest,
            "cities": cities,
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to fetch global snapshot: {exc}") from exc


@app.get("/api/weather/live")
async def live_weather(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("Selected Location"),
    country: str = Query(""),
    refresh: bool = Query(False),
    user: Optional[dict[str, Any]] = Depends(auth.get_optional_user),
) -> dict[str, Any]:
    try:
        payload = await weather_client.fetch_live_weather(lat, lon, name=name, country=country, force_refresh=refresh)
        if user:
            norm_name, norm_country, _ = weather_client.normalize_place_names(name, country)
            db.record_recent_search(user["id"], norm_name, norm_country, lat, lon)
        return payload
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Live weather API error: {exc}") from exc


@app.get("/api/weather/nasa-power")
async def nasa_power_solar(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    days: int = Query(14, ge=7, le=60),
) -> dict[str, Any]:
    try:
        return await weather_client.fetch_nasa_power_solar(lat, lon, days=days)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"NASA POWER API error: {exc}") from exc


# -------------------- ML Forecasting & What-if Simulator --------------------

@app.post("/api/ml/forecast")
async def run_ml_forecast(
    req: ForecastRequest,
    user: Optional[dict[str, Any]] = Depends(auth.get_optional_user),
) -> dict[str, Any]:
    try:
        hist_task = weather_client.fetch_historical_weather(req.latitude, req.longitude, years=req.years, name=req.name)
        live_task = weather_client.fetch_live_weather(req.latitude, req.longitude, name=req.name, country=req.country)
        rows, live_data = await asyncio.gather(hist_task, live_task)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to retrieve weather datasets: {exc}") from exc

    loc_key = db.make_location_key(req.latitude, req.longitude)
    try:
        result = await asyncio.to_thread(
            ml_engine.train_and_forecast,
            rows,
            req.name,
            req.target,
            req.horizon_days,
            live_data.get("api_forecast_7d", []),
            loc_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ML training failed: {exc}") from exc

    run_id = db.log_model_run(
        location_key=loc_key,
        location_name=req.name,
        target=req.target,
        horizon_days=req.horizon_days,
        best_model=result["best_model"],
        metrics=result["metrics"],
        feature_importance=result["feature_importance"],
        train_rows=result["train_rows"],
        val_rows=result["val_rows"],
        test_rows=result["test_rows"],
        user_id=user["id"] if user else None,
        model_path=result.get("model_artifact", ""),
        forecast=result["forecast"],
    )
    result["run_id"] = run_id
    return result


@app.post("/api/ml/whatif")
async def run_what_if(req: WhatIfRequest) -> dict[str, Any]:
    try:
        rows = await weather_client.fetch_historical_weather(req.latitude, req.longitude, years=4, name=req.name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to retrieve historical baseline: {exc}") from exc

    loc_key = db.make_location_key(req.latitude, req.longitude)
    adjustments = {
        "temp_delta": req.temp_delta,
        "humidity_pct": req.humidity_pct,
        "wind_speed": req.wind_speed,
        "pressure_hpa": req.pressure_hpa,
        "recent_rainfall_mm": req.recent_rainfall_mm,
    }
    try:
        return await asyncio.to_thread(
            ml_engine.run_what_if_simulation, rows, loc_key, req.name, req.target, adjustments
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"What-if simulation failed: {exc}") from exc


@app.get("/api/ml/runs")
async def list_model_runs(limit: int = Query(12, ge=1, le=50)) -> dict[str, Any]:
    return {"runs": db.get_recent_model_runs(limit=limit)}


@app.get("/api/ml/models")
async def list_saved_models() -> dict[str, Any]:
    return {"models": ml_engine.list_saved_models()}


# -------------------- Climate Analytics, Anomalies, Risk & Comparison --------------------

@app.get("/api/climate/analytics")
async def climate_analytics(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("Selected Location"),
    years: int = Query(4, ge=2, le=8),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
) -> dict[str, Any]:
    try:
        rows = await weather_client.fetch_historical_weather(lat, lon, years=years, name=name)
        return await asyncio.to_thread(analytics.compute_climate_analytics, rows, name, start_date, end_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Climate analytics failed: {exc}") from exc


@app.get("/api/climate/anomalies")
async def climate_anomalies(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("Selected Location"),
    years: int = Query(4, ge=2, le=8),
) -> dict[str, Any]:
    try:
        rows = await weather_client.fetch_historical_weather(lat, lon, years=years, name=name)
        return await asyncio.to_thread(analytics.detect_anomalies, rows, name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Anomaly detection failed: {exc}") from exc


@app.get("/api/climate/risk")
async def climate_risk(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("Selected Location"),
    country: str = Query(""),
) -> dict[str, Any]:
    try:
        live_data, rows = await asyncio.gather(
            weather_client.fetch_live_weather(lat, lon, name=name, country=country),
            weather_client.fetch_historical_weather(lat, lon, years=3, name=name),
        )
        tsu = None
        try:
            tsu = await weather_client.fetch_tsunami_seismic_feed(force_refresh=False)
        except Exception:
            tsu = None
        risk = await asyncio.to_thread(analytics.analyze_extreme_risk, live_data, rows)
        risk["early_warnings"] = await asyncio.to_thread(analytics.compute_early_warnings, live_data, tsu)
        return risk
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Risk analysis failed: {exc}") from exc


@app.get("/api/alerts/early-warnings")
async def early_warnings(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("Selected Location"),
    country: str = Query(""),
    refresh: bool = Query(False),
) -> dict[str, Any]:
    """Proactive pre-danger alerts from upcoming hourly/7d NWP forecasts + post-detection USGS tsunami proximity."""
    try:
        live_data = await weather_client.fetch_live_weather(lat, lon, name=name, country=country, force_refresh=refresh)
        tsu = None
        try:
            tsu = await weather_client.fetch_tsunami_seismic_feed(force_refresh=refresh)
        except Exception:
            tsu = None
        return await asyncio.to_thread(analytics.compute_early_warnings, live_data, tsu)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to compute early warnings: {exc}") from exc


@app.get("/api/hazards/tsunami")
async def tsunami_hazards(refresh: bool = Query(False)) -> dict[str, Any]:
    """Return real past-7-day USGS M4.5+ earthquakes & official tsunami-flagged events."""
    try:
        return await weather_client.fetch_tsunami_seismic_feed(force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to fetch USGS tsunami feed: {exc}") from exc


@app.post("/api/compare")
async def compare_cities(req: CompareRequest) -> dict[str, Any]:
    async def _load_one(city: CompareCity) -> dict[str, Any]:
        live, rows = await asyncio.gather(
            weather_client.fetch_live_weather(city.latitude, city.longitude, name=city.name, country=city.country),
            weather_client.fetch_historical_weather(city.latitude, city.longitude, years=3, name=city.name),
        )
        clim = await asyncio.to_thread(analytics.compute_climate_analytics, rows, city.name)
        return {
            "name": city.name,
            "country": city.country,
            "latitude": city.latitude,
            "longitude": city.longitude,
            "current": live["current"],
            "api_forecast_7d": live["api_forecast_7d"],
            "monthly_climatology": clim["monthly_climatology"],
            "summary": clim["summary"],
        }

    try:
        results = await asyncio.gather(*(_load_one(c) for c in req.cities))
        return {"cities": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"City comparison failed: {exc}") from exc


# -------------------- NEXUS AI Intelligent Voice & Chat Assistant --------------------

@app.post("/api/assistant/chat")
async def assistant_chat(
    req: AssistantChatRequest,
    user: Optional[dict[str, Any]] = Depends(auth.get_optional_user),
) -> dict[str, Any]:
    active_dict = req.active_city.model_dump() if req.active_city else None
    try:
        return await assistant.handle_chat(
            message=req.message,
            session_id=req.session_id,
            active_city=active_dict,
            language=req.language,
            user_id=user["id"] if user else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Assistant error: {exc}") from exc


@app.get("/api/assistant/history")
async def assistant_history(session_id: str = Query("default")) -> dict[str, Any]:
    return {"session_id": session_id, "messages": db.get_assistant_history(session_id, limit=40)}


@app.delete("/api/assistant/history")
async def clear_assistant(session_id: str = Query("default")) -> dict[str, Any]:
    db.clear_assistant_history(session_id)
    return {"cleared": True}


@app.get("/api/assistant/languages")
async def assistant_languages() -> dict[str, Any]:
    return {"languages": translator.list_languages_payload(), "count": len(translator.SUPPORTED_LANGUAGES) - 1}


# -------------------- Administrator Dashboard (Protected: Admin Only) --------------------

@app.get("/api/admin/overview")
async def admin_overview(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    api_health = await weather_client.check_source_health()
    return {
        "stats": db.get_db_stats(),
        "datasets": db.list_datasets(),
        "models": ml_engine.list_saved_models(),
        "api_health": api_health,
        "recent_errors": db.get_error_logs(limit=20),
    }


@app.get("/api/admin/users")
async def admin_users(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return {"users": db.list_all_users()}


@app.patch("/api/admin/users/{user_id}/status")
async def admin_set_user_status(
    user_id: int,
    req: UserStatusRequest,
    admin: dict[str, Any] = Depends(auth.require_admin),
) -> dict[str, Any]:
    if user_id == admin["id"] and not req.is_active:
        raise HTTPException(status_code=400, detail="Administrators cannot deactivate their own account.")
    updated = db.set_user_active(user_id, req.is_active)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": updated}


@app.get("/api/admin/datasets")
async def admin_datasets(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return {"datasets": db.list_datasets()}


@app.get("/api/admin/models")
async def admin_models(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return {"models": ml_engine.list_saved_models()}


@app.get("/api/admin/errors")
async def admin_errors(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return {"errors": db.get_error_logs(limit=50)}


@app.get("/api/admin/activity")
async def admin_activity(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return db.get_system_activity(limit=15)


@app.get("/api/admin/settings")
async def admin_get_settings(_: dict[str, Any] = Depends(auth.require_admin)) -> dict[str, Any]:
    return {"settings": db.get_system_settings()}


class SettingsUpdateRequest(BaseModel):
    live_cache_ttl_seconds: Optional[int] = Field(None, ge=60, le=86400)
    default_archive_years: Optional[int] = Field(None, ge=2, le=8)
    default_forecast_horizon: Optional[int] = Field(None, ge=1, le=7)
    enabled_sources: Optional[dict[str, bool]] = None
    assistant_voice_default_lang: Optional[Literal["en-US", "ta-IN"]] = None
    banner_notice: Optional[str] = Field(None, max_length=200)


@app.put("/api/admin/settings")
async def admin_update_settings(
    req: SettingsUpdateRequest,
    _: dict[str, Any] = Depends(auth.require_admin),
) -> dict[str, Any]:
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    saved = db.update_system_settings(updates)
    return {"settings": saved}


# -------------------- Tiered SaaS Plans & Enterprise API Developer Hub --------------------

class PlanUpgradeRequest(BaseModel):
    plan_tier: Literal["standard", "professional", "enterprise"]


class CreateApiKeyRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    scopes: str = Field("weather:read,forecast:read,analytics:read", max_length=200)


PLAN_CATALOG = [
    {
        "id": "standard",
        "name": "Standard",
        "price_label": "Free",
        "tagline": "Essential global weather & exploration",
        "features": {
            "global_dashboard": "Basic metrics & 19 stations",
            "map_layers": "Temperature & Rainfall",
            "ml_horizon": "Up to 3-day forecasts",
            "climate_analytics": "Basic monthly charts",
            "voice_assistant": "Standard EN queries",
            "api_developer_hub": False,
        },
    },
    {
        "id": "professional",
        "name": "Professional",
        "price_label": "Pro Tier",
        "tagline": "Full research analytics & bilingual AI voice",
        "features": {
            "global_dashboard": "Full telemetry + 24h trends",
            "map_layers": "Temp, Rain, Wind & Heat Field",
            "ml_horizon": "Up to 7-day ensemble forecasts",
            "climate_analytics": "Anomaly heatmaps & NASA POWER",
            "voice_assistant": "Unlimited EN + தமிழ் voice",
            "api_developer_hub": False,
        },
    },
    {
        "id": "enterprise",
        "name": "Enterprise",
        "price_label": "Upgraded",
        "tagline": "Programmatic API tokens, SDKs & MLOps monitoring",
        "features": {
            "global_dashboard": "Multi-region intelligence workspace",
            "map_layers": "All layers + coordinate inspection",
            "ml_horizon": "7-day ensemble + What-if lab",
            "climate_analytics": "Full archive + anomaly exports",
            "voice_assistant": "Full EN + தமிழ் tool routing",
            "api_developer_hub": True,
        },
    },
]


@app.get("/api/plans")
async def get_plans() -> dict[str, Any]:
    return {"plans": PLAN_CATALOG}


@app.post("/api/account/upgrade")
async def upgrade_account_plan(
    req: PlanUpgradeRequest,
    user: dict[str, Any] = Depends(auth.get_current_user),
) -> dict[str, Any]:
    """Academic demo tier switcher allowing judges to test tiered API Developer Hub RBAC live."""
    updated = db.update_user_plan_tier(user["id"], req.plan_tier)
    if not updated:
        raise HTTPException(status_code=400, detail="Invalid plan tier.")
    return {
        "user": updated,
        "note": "Simulated academic billing tier update — no payment processed.",
    }


@app.patch("/api/admin/users/{user_id}/tier")
async def admin_set_user_tier(
    user_id: int,
    req: PlanUpgradeRequest,
    _: dict[str, Any] = Depends(auth.require_admin),
) -> dict[str, Any]:
    updated = db.update_user_plan_tier(user_id, req.plan_tier)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found or invalid tier.")
    return {"user": updated}


@app.get("/api/developer/metrics")
async def developer_metrics(user: dict[str, Any] = Depends(auth.require_enterprise)) -> dict[str, Any]:
    return {
        "metrics": db.get_developer_metrics(user["id"]),
        "models_available": len(ml_engine.list_saved_models()),
        "xgboost_enabled": ml_engine.HAS_XGBOOST,
    }


@app.get("/api/developer/keys")
async def developer_list_keys(user: dict[str, Any] = Depends(auth.require_enterprise)) -> dict[str, Any]:
    return {"keys": db.list_api_keys(user["id"])}


@app.post("/api/developer/keys", status_code=status.HTTP_201_CREATED)
async def developer_create_key(
    req: CreateApiKeyRequest,
    user: dict[str, Any] = Depends(auth.require_enterprise),
) -> dict[str, Any]:
    raw_key, prefix, digest = auth.generate_api_key()
    record = db.create_api_key(user["id"], req.name, prefix, digest, req.scopes)
    return {
        "api_key": raw_key,
        "key_record": record,
        "warning": "Store this key securely now. Only its SHA-256 hash is kept and it will not be shown again.",
    }


@app.delete("/api/developer/keys/{key_id}")
async def developer_revoke_key(
    key_id: int,
    user: dict[str, Any] = Depends(auth.require_enterprise),
) -> dict[str, Any]:
    ok = db.revoke_api_key(user["id"], key_id)
    if not ok:
        raise HTTPException(status_code=404, detail="API key not found.")
    return {"revoked": True}


@app.get("/api/developer/v1/weather")
async def developer_v1_weather(
    request: Request,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    name: str = Query("API Query Location"),
) -> dict[str, Any]:
    """External B2B API endpoint authenticated via X-API-Key header."""
    raw_key = request.headers.get("X-API-Key", "").strip()
    if not raw_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header.")
    key_info = db.verify_and_record_api_key(auth.hash_api_key(raw_key))
    if not key_info:
        raise HTTPException(status_code=403, detail="Invalid, revoked, or non-Enterprise API key.")
    try:
        live = await weather_client.fetch_live_weather(lat, lon, name=name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstream weather source unavailable: {exc}") from exc
    return {
        "api_version": "v1",
        "authenticated_key": key_info["name"],
        "data": live,
    }


# -------------------- Static Frontend --------------------

if config.FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(config.FRONTEND_DIR)), name="static")


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    candidate = config.FRONTEND_DIR / full_path
    if full_path and candidate.is_file():
        return FileResponse(str(candidate))
    index = config.FRONTEND_DIR / "index.html"
    if index.is_file():
        return FileResponse(str(index))
    return {"message": "NEXUS AI frontend not found."}

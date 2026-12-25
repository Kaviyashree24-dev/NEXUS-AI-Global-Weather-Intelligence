"""Automated test suite for NEXUS AI backend (auth, ML, what-if, analytics, assistant, admin)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_health_and_curated(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == "2.0.0"

    c_resp = client.get("/api/cities/curated")
    assert c_resp.status_code == 200
    names = {c["name"] for c in c_resp.json()["cities"]}
    assert {"Karur", "Chennai", "Coimbatore"}.issubset(names)


def test_coordinate_search_and_validation(client: TestClient):
    r = client.get("/api/cities/search?q=10.96,78.08")
    assert r.status_code == 200
    res = r.json()["results"]
    assert len(res) == 1
    assert abs(res[0]["latitude"] - 10.96) < 0.01

    bad = client.get("/api/weather/live?lat=999&lon=78")
    assert bad.status_code == 422


def test_auth_lifecycle_and_authorization(client: TestClient):
    # Protected endpoint without token -> 401
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/admin/overview").status_code == 401

    email = f"pytest_{uuid.uuid4().hex[:8]}@nexus-ai.local"
    # Weak password -> 422
    assert client.post("/api/auth/register", json={"full_name": "Test User", "email": email, "password": "123"}).status_code == 422

    # Valid registration -> 201
    reg = client.post("/api/auth/register", json={"full_name": "Test User", "email": email, "password": "StrongPassword@123"})
    assert reg.status_code == 201
    token = reg.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Duplicate email -> 409
    assert client.post("/api/auth/register", json={"full_name": "Dup", "email": email, "password": "StrongPassword@123"}).status_code == 409

    # Wrong password -> 401
    assert client.post("/api/auth/login", json={"email": email, "password": "WrongPassword"}).status_code == 401

    # Profile access & update
    prof = client.get("/api/profile", headers=headers)
    assert prof.status_code == 200
    assert prof.json()["user"]["email"] == email

    upd = client.put("/api/profile", headers=headers, json={"preferred_lang": "ta-IN", "preferred_unit": "C"})
    assert upd.status_code == 200
    assert upd.json()["user"]["preferred_lang"] == "ta-IN"

    # Saved location CRUD
    sl = client.post("/api/profile/saved-locations", headers=headers, json={"name": "Karur", "country": "India", "latitude": 10.96, "longitude": 78.08})
    assert sl.status_code == 201
    loc_id = sl.json()["saved_location"]["id"]
    assert client.delete(f"/api/profile/saved-locations/{loc_id}", headers=headers).status_code == 200

    # Ordinary user CANNOT access admin console -> 403
    assert client.get("/api/admin/overview", headers=headers).status_code == 403
    assert client.get("/api/admin/users", headers=headers).status_code == 403

    # Admin login -> 200 on admin endpoints
    adm = client.post("/api/auth/login", json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD})
    assert adm.status_code == 200
    adm_headers = {"Authorization": f"Bearer {adm.json()['token']}"}
    ov = client.get("/api/admin/overview", headers=adm_headers)
    assert ov.status_code == 200
    assert "datasets" in ov.json() and "api_health" in ov.json()


def test_live_weather_has_sunrise_sunset(client: TestClient):
    r = client.get("/api/weather/live?lat=10.9601&lon=78.0766&name=Karur&country=India&refresh=true")
    assert r.status_code == 200
    body = r.json()
    cur = body["current"]
    assert cur["temperature"] is not None
    assert cur["sunrise"] is not None and cur["sunset"] is not None
    assert len(body.get("hourly_24h", [])) == 24


def test_ml_forecast_persistence_and_whatif(client: TestClient):
    fc = client.post(
        "/api/ml/forecast",
        json={"name": "Karur", "latitude": 10.9601, "longitude": 78.0766, "country": "India", "target": "temperature", "horizon_days": 7, "years": 4},
    )
    assert fc.status_code == 200
    body = fc.json()
    assert body["train_rows"] > 0 and body["val_rows"] > 0 and body["test_rows"] > 0
    assert body["model_artifact"].endswith(".joblib")
    assert len(body["forecast"]) == 7
    assert any(m.get("is_ensemble") for m in body["metrics"])
    assert len(body.get("ensemble_weights", {})) == 3
    assert len(body.get("local_contributions", [])) > 5

    # Persisted models endpoint lists saved artifact
    models = client.get("/api/ml/models").json()["models"]
    assert any(m["filename"] == body["model_artifact"] for m in models)

    # What-if simulator uses the saved artifact and responds to temp_delta
    wi = client.post(
        "/api/ml/whatif",
        json={"name": "Karur", "latitude": 10.9601, "longitude": 78.0766, "target": "temperature", "temp_delta": 3.0, "humidity_pct": 80.0},
    )
    assert wi.status_code == 200
    wi_body = wi.json()
    assert "NOT a scientifically validated simulation" in wi_body["warning"]
    assert wi_body["simulated_prediction"] != wi_body["baseline_prediction"]


def test_climate_analytics_date_filter_anomaly_risk_compare(client: TestClient):
    # Custom date filter
    ca = client.get("/api/climate/analytics?lat=10.9601&lon=78.0766&name=Karur&years=4&start_date=2024-01-01&end_date=2025-12-31")
    assert ca.status_code == 200
    ca_body = ca.json()
    assert ca_body["period"]["start"] >= "2024-01-01"
    assert len(ca_body["anomaly_heatmap"]["months"]) == 12
    assert len(ca_body["anomaly_heatmap"]["years"]) >= 1
    assert len(ca_body["annual_rain_deviation"]) >= 1

    # Empty date range -> 400
    bad_ca = client.get("/api/climate/analytics?lat=10.9601&lon=78.0766&name=Karur&years=4&start_date=2099-01-01")
    assert bad_ca.status_code == 400

    # Anomaly detection
    an = client.get("/api/climate/anomalies?lat=10.9601&lon=78.0766&name=Karur&years=4")
    assert an.status_code == 200
    assert an.json()["total_days_scanned"] > 500

    # Extreme risk
    rk = client.get("/api/climate/risk?lat=10.9601&lon=78.0766&name=Karur&country=India")
    assert rk.status_code == 200
    assert len(rk.json()["indicators"]) == 5
    assert "NOT official emergency warnings" in rk.json()["disclaimer"]

    # Comparison
    cmp_resp = client.post(
        "/api/compare",
        json={"cities": [{"name": "Karur", "latitude": 10.9601, "longitude": 78.0766}, {"name": "Chennai", "latitude": 13.0827, "longitude": 80.2707}]},
    )
    assert cmp_resp.status_code == 200
    assert len(cmp_resp.json()["cities"]) == 2


def test_assistant_context_and_intents(client: TestClient):
    sid = f"test_{uuid.uuid4().hex[:8]}"

    # Turn 1: current weather in Chennai
    t1 = client.post("/api/assistant/chat", json={"message": "What is the weather in Chennai?", "session_id": sid})
    assert t1.status_code == 200
    assert t1.json()["intent"] == "current_weather"
    assert "Chennai" in t1.json()["reply"]

    # Turn 2: context-aware follow-up comparison using Chennai
    t2 = client.post("/api/assistant/chat", json={"message": "Compare it with Karur.", "session_id": sid})
    assert t2.status_code == 200
    assert t2.json()["intent"] == "compare"
    assert "Chennai" in t2.json()["reply"] and "Karur" in t2.json()["reply"]
    assert t2.json()["chart"] is not None

    # Turn 3: explain the difference from Turn 2 context
    t3 = client.post("/api/assistant/chat", json={"message": "Explain the difference.", "session_id": sid})
    assert t3.status_code == 200
    assert t3.json()["intent"] == "explain"
    assert "Chennai" in t3.json()["reply"] and "Karur" in t3.json()["reply"]

    # Tamil query intent routing
    ta = client.post("/api/assistant/chat", json={"message": "கரூர் வானிலை", "session_id": sid, "language": "ta-IN"})
    assert ta.status_code == 200
    assert "கரூர்" in ta.json()["reply"] or "Karur" in ta.json()["reply"]

    # Cleanup test session
    assert client.delete(f"/api/assistant/history?session_id={sid}").status_code == 200


def test_spa_routes_served(client: TestClient):
    r = client.get("/")
    assert r.status_code == 200
    assert "NEXUS AI" in r.text
    assert client.get("/api/nonexistent").status_code == 404


def test_seven_continents_and_admin_portal(client: TestClient):
    # All 7 continents represented in global network
    cities = client.get("/api/cities/curated").json()["cities"]
    continents = {c.get("continent") for c in cities}
    expected = {"Asia", "Europe", "North America", "South America", "Africa", "Australia", "Antarctica"}
    assert expected.issubset(continents)
    assert any(c["name"] == "McMurdo Station" for c in cities)
    assert any(c["name"] == "Dubai" for c in cities)
    assert any(c["name"] == "Cape Town" for c in cities)

    # Regular user blocked from dedicated /api/auth/admin-login -> 403
    bad_adm = client.post(
        "/api/auth/admin-login",
        json={"email": config.DEMO_USER_EMAIL, "password": config.DEMO_USER_PASSWORD},
    )
    assert bad_adm.status_code == 403

    # Real admin login succeeds -> 200
    adm = client.post(
        "/api/auth/admin-login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert adm.status_code == 200
    headers = {"Authorization": f"Bearer {adm.json()['token']}"}

    # Activity feed works
    act = client.get("/api/admin/activity", headers=headers)
    assert act.status_code == 200
    assert act.json()["active_users"] >= 1

    # Settings read + update + restore
    get_s = client.get("/api/admin/settings", headers=headers)
    assert get_s.status_code == 200
    upd_s = client.put(
        "/api/admin/settings",
        headers=headers,
        json={"default_forecast_horizon": 5, "assistant_voice_default_lang": "ta-IN"},
    )
    assert upd_s.status_code == 200
    assert upd_s.json()["settings"]["default_forecast_horizon"] == 5
    # Restore clean defaults
    client.put(
        "/api/admin/settings",
        headers=headers,
        json={"default_forecast_horizon": 7, "assistant_voice_default_lang": "en-US"},
    )


def test_tiered_saas_and_developer_api_hub(client: TestClient):
    # Public plan catalog + Observatory assets served
    plans_resp = client.get("/api/plans")
    assert plans_resp.status_code == 200
    plan_ids = [p["id"] for p in plans_resp.json()["plans"]]
    assert plan_ids == ["standard", "professional", "enterprise"]
    assert client.get("/static/css/observatory.css").status_code == 200
    assert client.get("/static/manifest.json").status_code == 200

    # Unauthenticated blocked -> 401 (clear cookie left by prior admin test)
    client.cookies.clear()
    assert client.get("/api/developer/keys").status_code == 401
    assert client.get("/api/developer/v1/weather?lat=51.5&lon=-0.1").status_code == 401

    # Demo user starts as professional -> blocked from API Developer Hub (403)
    login_resp = client.post(
        "/api/auth/login",
        json={"email": config.DEMO_USER_EMAIL, "password": config.DEMO_USER_PASSWORD},
    )
    assert login_resp.status_code == 200
    user_hdrs = {"Authorization": f"Bearer {login_resp.json()['token']}"}
    orig_tier = login_resp.json()["user"].get("plan_tier", "professional")
    # Ensure starting non-enterprise
    client.post("/api/account/upgrade", headers=user_hdrs, json={"plan_tier": "professional"})
    assert client.get("/api/developer/keys", headers=user_hdrs).status_code == 403
    assert client.get("/api/developer/metrics", headers=user_hdrs).status_code == 403

    try:
        # Upgrade demo user to enterprise -> unlocks Developer Hub
        upg = client.post("/api/account/upgrade", headers=user_hdrs, json={"plan_tier": "enterprise"})
        assert upg.status_code == 200
        assert upg.json()["user"]["plan_tier"] == "enterprise"

        # Create API key (201) -> raw key returned once
        ck = client.post(
            "/api/developer/keys",
            headers=user_hdrs,
            json={"name": "Pytest CI Key", "scopes": "weather:read"},
        )
        assert ck.status_code == 201
        raw_key = ck.json()["api_key"]
        key_id = ck.json()["key_record"]["id"]
        assert raw_key.startswith("nx_live_")

        # List keys never leaks raw secret
        lk = client.get("/api/developer/keys", headers=user_hdrs)
        assert lk.status_code == 200
        assert raw_key not in str(lk.json())

        # External B2B endpoint succeeds with X-API-Key and increments request_count (uses warm Karur cache)
        ext = client.get("/api/developer/v1/weather?lat=10.9601&lon=78.0766&name=Karur", headers={"X-API-Key": raw_key})
        assert ext.status_code == 200
        assert ext.json()["api_version"] == "v1"
        assert ext.json()["authenticated_key"] == "Pytest CI Key"

        metrics = client.get("/api/developer/metrics", headers=user_hdrs)
        assert metrics.status_code == 200
        assert metrics.json()["metrics"]["total_requests"] >= 1

        # Revoke key -> subsequent X-API-Key call rejected (403)
        rv = client.delete(f"/api/developer/keys/{key_id}", headers=user_hdrs)
        assert rv.status_code == 200
        assert client.get(
            "/api/developer/v1/weather?lat=10.9601&lon=78.0766&name=Karur",
            headers={"X-API-Key": raw_key},
        ).status_code == 403
    finally:
        # Restore original tier for clean seeded DB state
        client.post("/api/account/upgrade", headers=user_hdrs, json={"plan_tier": orig_tier or "professional"})


def test_ooty_udhagamandalam_and_recent_data(client: TestClient):
    # Curated stations include Ooty (Udhagamandalam)
    cities = client.get("/api/cities/curated").json()["cities"]
    ooty_items = [c for c in cities if c["name"] == "Ooty"]
    assert ooty_items and ooty_items[0]["also_known_as"] == "Udhagamandalam"

    # Search resolves all spellings: Ooty, Udhagamandalam, Udhagamadalm, and Tamil ஊட்டி
    for q in ("Ooty", "Udhagamandalam", "udhagamadalm", "ஊட்டி"):
        res = client.get(f"/api/cities/search?q={q}")
        assert res.status_code == 200
        hits = res.json()["results"]
        assert hits and hits[0]["name"] == "Ooty"
        assert hits[0].get("also_known_as") == "Udhagamandalam"

    # Assistant resolves standalone misspelled alias ("udhagamadalm weather") and returns freshness metadata
    sid = f"ooty_{uuid.uuid4().hex[:8]}"
    r1 = client.post("/api/assistant/chat", json={"message": "udhagamadalm weather", "session_id": sid})
    assert r1.status_code == 200
    body1 = r1.json()
    assert "Ooty" in body1["reply"] and "Udhagamandalam" in body1["reply"]
    assert body1.get("intent") == "current_weather"
    assert "freshness_label" in body1 and "fetched_at" in body1

    # Recent data intent returns real SQLite live snapshots & ML run logs
    r2 = client.post("/api/assistant/chat", json={"message": "Show recent data", "session_id": sid})
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["intent"] == "recent_data"
    assert "Recent Live Weather Snapshots" in body2["reply"]
    assert body2["data_source"].startswith("SQLite")

    # Updated official city & country names (TN, India, and international)
    for old_q, expected_new in [
        ("Tuticorin", "Thoothukudi"),
        ("Allahabad", "Prayagraj"),
        ("Gurgaon", "Gurugram"),
        ("Aurangabad", "Chhatrapati Sambhajinagar"),
        ("Bangalore", "Bengaluru"),
        ("Mysore", "Mysuru"),
        ("Trivandrum", "Thiruvananthapuram"),
        ("Kiev", "Kyiv"),
        ("Nur-Sultan", "Astana"),
    ]:
        sr = client.get(f"/api/cities/search?q={old_q}")
        assert sr.status_code == 200
        assert sr.json()["results"][0]["name"] == expected_new

    # Assistant logs normalized recent search for signed-in users
    login_resp = client.post(
        "/api/auth/login",
        json={"email": config.DEMO_USER_EMAIL, "password": config.DEMO_USER_PASSWORD},
    )
    user_hdrs = {"Authorization": f"Bearer {login_resp.json()['token']}"}
    r3 = client.post("/api/assistant/chat", json={"message": "Tuticorin weather", "session_id": sid}, headers=user_hdrs)
    assert r3.status_code == 200
    assert "Thoothukudi" in r3.json()["reply"]
    rec_names = [x["name"] for x in client.get("/api/profile/recent-searches", headers=user_hdrs).json()["recent_searches"]]
    assert "Thoothukudi" in rec_names

    # Cleanup session
    client.delete(f"/api/assistant/history?session_id={sid}")


def test_conversation_recap_and_general_qa(client: TestClient):
    sid = f"recap_{uuid.uuid4().hex[:8]}"

    # 1. Empty session recap
    e0 = client.post("/api/assistant/chat", json={"message": "Summarize our conversation", "session_id": sid})
    assert e0.status_code == 200
    assert e0.json()["intent"] == "conversation_recap"
    assert "haven't had any earlier" in e0.json()["reply"]

    # 2. Live city humidity must NOT be hijacked by concept KB
    h1 = client.post("/api/assistant/chat", json={"message": "Check humidity in Karur", "session_id": sid})
    assert h1.status_code == 200
    assert h1.json()["intent"] == "current_weather"
    assert "Karur" in h1.json()["reply"]

    # 3. Science / weather concept question
    q1 = client.post("/api/assistant/chat", json={"message": "How do cyclones form?", "session_id": sid})
    assert q1.status_code == 200
    assert q1.json()["intent"] == "general_qa"
    assert "26.5" in q1.json()["reply"]

    # 4. Safe arithmetic
    q2 = client.post("/api/assistant/chat", json={"message": "What is 25 * 4?", "session_id": sid})
    assert q2.status_code == 200
    assert q2.json()["intent"] == "general_qa"
    assert "100" in q2.json()["reply"]

    # 5. Unrelated open-domain question (must NOT dump Karur weather!)
    q3 = client.post("/api/assistant/chat", json={"message": "Who won the cricket world cup in 1983?", "session_id": sid})
    assert q3.status_code == 200
    assert q3.json()["intent"] == "general_qa"
    assert "GEMINI_API_KEY" in q3.json()["reply"] or q3.json()["used_llm"] is True

    # 6. Full conversation recap explains prior user turns
    r = client.post("/api/assistant/chat", json={"message": "What were our conversations? Explain them", "session_id": sid})
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] == "conversation_recap"
    assert "Turn-by-turn breakdown" in body["reply"] or "Topics covered" in body["reply"]
    assert "Karur" in body["reply"]
    assert "cyclones" in body["reply"].lower()

    # Cleanup
    client.delete(f"/api/assistant/history?session_id={sid}")


def test_tsunami_feed_and_assistant(client: TestClient):
    r = client.get("/api/hazards/tsunami")
    assert r.status_code == 200
    data = r.json()
    assert "USGS" in data["source"]
    assert "tsunami_events" in data and "official_sources" in data
    assert any("tsunami.gov" in s["url"] for s in data["official_sources"])
    assert any("incois.gov.in" in s["url"] for s in data["official_sources"])
    assert "do NOT predict tsunamis" in data["disclaimer"]
    if data["tsunami_events"]:
        ev0 = data["tsunami_events"][0]
        assert "alert_message" in ev0 and "Wave-generation notice" in ev0["alert_message"]
        assert "nearest_coastal_cities" in ev0 and len(ev0["nearest_coastal_cities"]) >= 1
        c0 = ev0["nearest_coastal_cities"][0]
        assert "distance_km" in c0 and "eta_label" in c0 and "country" in c0

    sid = f"tsu_{uuid.uuid4().hex[:8]}"
    a = client.post("/api/assistant/chat", json={"message": "where are waves generated near coast", "session_id": sid})
    assert a.status_code == 200
    body = a.json()
    assert body["intent"] == "tsunami"
    assert "USGS" in body["reply"]
    assert "incois.gov.in" in body["reply"].lower()
    if data["tsunami_events"]:
        assert "Nearest coasts:" in body["reply"]
    client.delete(f"/api/assistant/history?session_id={sid}")


def test_live_weather_stale_fallback_on_timeout(client: TestClient, monkeypatch):
    import httpx
    from backend import database as db, weather_client

    lat, lon = 51.5074, -0.1278
    loc_key = db.make_location_key(lat, lon)
    original_cached = db.get_cached_live(loc_key, max_age_seconds=7 * 86400)
    db.set_cached_live(
        loc_key,
        {
            "location_key": loc_key,
            "name": "London",
            "country": "United Kingdom",
            "latitude": lat,
            "longitude": lon,
            "source": "Open-Meteo Forecast API (NWP Reference)",
            "cached": False,
            "current": {"temperature": 12.0, "condition": "Overcast", "icon": "cloudy"},
            "api_forecast_7d": [],
            "hourly_24h": [],
        },
    )

    attempts = {"count": 0}

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            attempts["count"] += 1
            raise httpx.ConnectTimeout("simulated timeout")

    monkeypatch.setattr(weather_client.httpx, "AsyncClient", FailingClient)
    try:
        r = client.get(f"/api/weather/live?lat={lat}&lon={lon}&name=London&country=United+Kingdom&refresh=true")
        assert r.status_code == 200
        body = r.json()
        assert body["stale"] is True
        assert body["cached"] is True
        assert "stale fallback" in body["freshness_label"]
        assert attempts["count"] == 2
    finally:
        if original_cached:
            db.set_cached_live(loc_key, original_cached)


def test_early_warnings_precursors_and_tsunami_proximity(client: TestClient):
    from backend import analytics

    synthetic_live = {
        "name": "Sendai",
        "latitude": 38.27,
        "longitude": 140.87,
        "hourly_upcoming": [
            {"time": "10:00", "full_time": "2026-12-25T10:00", "hours_ahead": 0, "temperature": 18.0, "pressure": 1016.0, "precipitation": 0.0, "weather_code": 2, "wind_speed": 14.0},
            {"time": "13:00", "full_time": "2026-12-25T13:00", "hours_ahead": 3, "temperature": 17.0, "pressure": 1010.0, "precipitation": 0.5, "weather_code": 61, "wind_speed": 26.0},
            {"time": "16:00", "full_time": "2026-12-25T16:00", "hours_ahead": 6, "temperature": 16.0, "pressure": 1006.0, "precipitation": 12.5, "weather_code": 96, "wind_speed": 55.0},
        ],
        "api_forecast_7d": [],
    }
    synthetic_tsu = {
        "tsunami_events": [
            {
                "id": "us_test_1",
                "magnitude": 7.1,
                "place": "East of Hokkaido, Japan",
                "time_utc": "2026-12-25T08:00:00+00:00",
                "latitude": 44.03,
                "longitude": 147.61,
            }
        ]
    }
    ew = analytics.compute_early_warnings(synthetic_live, synthetic_tsu)
    cats = {a["category"] for a in ew["alerts"]}
    assert ew["status"] == "High"
    assert "thunderstorm" in cats
    assert "heavy_rain" in cats
    assert "strong_wind" in cats
    assert "pressure_drop" in cats
    assert "tsunami_proximity" in cats
    rain_alert = next(a for a in ew["alerts"] if a["category"] == "heavy_rain")
    assert rain_alert["lead_time_label"] == "In 6h"
    assert ew["proximity_events"][0]["distance_km"] < 1500

    # Live API endpoint
    r = client.get("/api/alerts/early-warnings?lat=51.5074&lon=-0.1278&name=London&country=United+Kingdom")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] in ("Clear", "Moderate", "High")
    assert "alerts" in body and "scientific_note" in body

    # Assistant recognizes "alert before danger"
    sid = f"ew_{uuid.uuid4().hex[:8]}"
    ar = client.post("/api/assistant/chat", json={"message": "early warning alert before danger in London", "session_id": sid})
    assert ar.status_code == 200
    ab = ar.json()
    assert ab["intent"] == "risk"
    assert "Pre-Danger Early Warnings" in ab["reply"]
    client.delete(f"/api/assistant/history?session_id={sid}")


def test_multilingual_assistant_languages(client: TestClient):
    lr = client.get("/api/assistant/languages")
    assert lr.status_code == 200
    langs = lr.json()["languages"]
    codes = {x["code"] for x in langs}
    for req in ("auto", "en", "ta", "hi", "te", "ml", "kn", "bn", "es", "fr", "de", "ar", "ja", "ko", "zh", "ru"):
        assert req in codes
    assert lr.json()["count"] >= 25

    sid = f"mlang_{uuid.uuid4().hex[:8]}"
    cases = [
        ("लंदन का मौसम", "hi-IN", "वर्तमान मौसम", "London"),
        ("東京の天気", "ja-JP", "現在の天気", "Tokyo"),
        ("hola, clima en Tokio", "es-ES", "Clima actual", "Tokyo"),
        ("الطقس في دبي", "ar-SA", "الطقس الحالي", "Dubai"),
        ("నమస్కారం", "te-IN", "నమస్కారం", None),
        ("കൊച്ചി കാലാവസ്ഥ", "ml-IN", "കാലാവസ്ഥ", "Kochi"),
        ("coimbatore temperature and explain it in tamil", "ta-IN", "விளக்கம்:", "Coimbatore"),
        ("weather in chennai explain in hindi", "hi-IN", "व्याख्या:", "Chennai"),
        ("karur temperature in spanish", "es-ES", "Clima actual", "Karur"),
        ("ooty weather in japanese", "ja-JP", "現在の天気", "Ooty"),
    ]
    for msg, exp_bcp47, exp_phrase, exp_city in cases:
        r = client.post("/api/assistant/chat", json={"message": msg, "session_id": sid, "language": "auto"})
        assert r.status_code == 200
        body = r.json()
        assert body["reply_language"] == exp_bcp47, f"{msg} -> {body['reply_language']}"
        assert exp_phrase in body["reply"], f"{msg} -> {body['reply']}"
        if exp_city:
            assert exp_city.lower() in body["context"]["city_name"].lower()
    client.delete(f"/api/assistant/history?session_id={sid}")



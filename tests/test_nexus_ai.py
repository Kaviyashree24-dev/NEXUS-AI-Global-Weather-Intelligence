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

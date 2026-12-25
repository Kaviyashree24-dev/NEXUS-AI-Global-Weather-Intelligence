# NEXUS AI — System Architecture, Database & Presentation Demo Guide

> **Tagline:** *One Planet. Every Location. Intelligent Weather Predictions.*

---

## 1. High-Level Architecture

```text
┌────────────────────────────────────────────────────────────────────┐
│                    Responsive Web & PWA Frontend                   │
│  Landing Page • Split Auth (User + Admin) • Dark Navy Dashboard    │
│  Mobile Bottom Nav • Leaflet Dark Map (+ IDW Heat Field)           │
│  Plotly.js Charts • Voice & Chat Assistant (Web Speech EN / TA)    │
└───────────────────────────────┬────────────────────────────────────┘
                                │ REST JSON + Bearer / HttpOnly Cookie
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│                        FastAPI Backend (Python)                    │
│  ├── auth.py          (scrypt hashing, HMAC-SHA256 tokens, RBAC)   │
│  ├── weather_client.py (Open-Meteo NWP/ERA5/Geo + NASA POWER)      │
│  ├── ml_engine.py     (70/15/15 split, Ensemble, joblib, What-if)  │
│  ├── analytics.py     (Anomaly Heatmap, Isolation Forest, Risk)    │
│  └── assistant.py     (Intent router + EN/TA SQLite context)       │
└───────────────────────────────┬────────────────────────────────────┘
                                │
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│                SQLite (WAL) / PostgreSQL-Ready Schema              │
│  users • saved_locations • recent_searches • system_settings       │
│  locations • historical_daily • live_cache • dataset_metadata      │
│  model_runs • assistant_messages • error_logs                      │
└────────────────────────────────────────────────────────────────────┘
```

## 2. Database Schema Summary

| Table | Purpose | Key Columns |
| --- | --- | --- |
| `users` | Accounts, RBAC (`user` / `admin`) & SaaS tier | `id`, `full_name`, `email UNIQUE`, `password_hash (scrypt)`, `role`, `plan_tier`, `is_active`, `preferred_unit`, `preferred_lang`, `last_login_at` |
| `api_keys` | SHA-256 hashed Enterprise B2B API keys | `id`, `user_id FK`, `name`, `key_prefix`, `key_hash UNIQUE`, `scopes`, `request_count`, `last_used_at`, `is_active` |
| `saved_locations` | User-specific favorite global locations | `user_id FK`, `name`, `country`, `latitude`, `longitude` |
| `recent_searches` | Per-user recent station searches | `user_id FK`, `name`, `latitude`, `longitude`, `searched_at` |
| `locations` | Cached station metadata & timezones | `location_key PK`, `name`, `country`, `latitude`, `longitude`, `is_curated` |
| `historical_daily` | ERA5 daily archive (deduped by `(key, date)`) | `temp_mean`, `temp_max`, `temp_min`, `precipitation_sum`, `humidity_mean`, `wind_speed_max`, `pressure_mean` |
| `live_cache` | Short-TTL live weather JSON snapshots | `location_key PK`, `payload_json`, `fetched_at` |
| `dataset_metadata` | Admin dataset tracking | `location_key PK`, `source`, `start_date`, `end_date`, `row_count` |
| `model_runs` | Persisted ML evaluation logs | `user_id`, `location_key`, `target`, `best_model`, `metrics_json`, `model_path` |
| `assistant_messages` | Multi-turn context-aware chat history | `session_id`, `user_id`, `role`, `content`, `intent`, `metadata_json` |
| `system_settings` | Admin-managed runtime config & data source flags | `key PK`, `value_json`, `updated_at` |
| `error_logs` | Runtime/API error monitoring | `method`, `endpoint`, `status_code`, `error_message`, `created_at` |

## 3. Tiered SaaS Access & Enterprise API Developer Hub

Visual identity follows the **Planetary Intelligence Observatory** system (`frontend/css/observatory.css`): deep midnight canvas (`#040811`), atmospheric cyan (`#38d9e8`) for live telemetry, glacier blue (`#7dd3fc`) for coordinates, and restrained violet (`#9b8cff`) exclusively for AI/ML, XAI, and Enterprise API signals.

| Plan Tier | Browser Access | API Developer Hub (`/api/developer/*`) |
| --- | --- | --- |
| `standard` (Free) | Basic metrics, Temp/Rain map layers, 3-day forecasts, EN assistant | Blocked (`403`) |
| `professional` (Pro) | Full telemetry, Heat Field, 7-day forecasts, Heatmaps, EN + தமிழ் voice | Blocked (`403`) |
| `enterprise` (Upgraded / `admin`) | Full Observatory workspace | **Unlocked** — SHA-256 API keys (shown once), Revoke, Python/cURL SDK snippets, live `X-API-Key` tester (`/api/developer/v1/weather`), MLOps metrics |

Key endpoints:
- `GET /api/plans` — Public tier capability catalog.
- `POST /api/account/upgrade` — Academic demo tier switcher (no payment collected) so evaluators can test RBAC gating live.
- `PATCH /api/admin/users/{user_id}/tier` — Admin-only tier assignment.
- `GET /api/developer/metrics`, `GET|POST /api/developer/keys`, `DELETE /api/developer/keys/{key_id}` — Protected by `require_enterprise` (`role == "admin"` or `plan_tier == "enterprise"`).
- `GET /api/developer/v1/weather?lat=...&lon=...&name=...` — External B2B endpoint authenticated via `X-API-Key` header (returns `401` if missing, `403` if invalid/revoked, `502` on upstream failure).

## 4. Worldwide Coverage (All 7 Continents)

Pre-configured stations span **20 global cities across all 7 continents** — plus **open search** (with alias support including `Ooty ↔ Udhagamandalam`) and **click-anywhere on the Leaflet map** for any latitude/longitude on Earth:
- **Asia:** Tokyo, Mumbai, Dubai, Singapore, New Delhi, Chennai, Karur, Coimbatore, Ooty (Udhagamandalam)
- **Europe:** London, Paris, Reykjavik
- **North America:** New York, Toronto
- **South America:** São Paulo, Buenos Aires
- **Africa:** Cairo, Cape Town
- **Australia / Oceania:** Sydney
- **Antarctica:** McMurdo Station

## 5. College Major Project Presentation Flow (Recommended Order)

1. **Welcome / Landing Page & Login** — Show the editorial **Planetary Intelligence Observatory** hero (*"Understand Our Planet. Predict Its Weather. Explore Its Future."*), telemetry band, alternating splits, Tiered Access matrix, and split-screen Auth (`demo@nexus-ai.local` / `NexusDemo@2026`).
2. **Global Dashboard** — Filter **All 7 Continents** (`Antarctica`, `Africa`, `Asia`, `Europe`, etc.), inspect **24-hour Temp/Pressure/Rain/Wind** charts, sunrise/sunset.
3. **Global Weather Map** — Toggle `Temperature`, `Rainfall`, `Wind`, and **Heat Field** overlay; click directly on any spot on Earth to fetch real live weather for those coordinates.
4. **AI Prediction Centre** — Click **Train & Predict** to show strict **70/15/15 chronological split**, `Linear Regression`, `Random Forest`, `XGBoost/GBM`, **Inverse-RMSE Ensemble**, and `joblib` artifact persistence plotted separately from Open-Meteo's NWP forecast.
5. **Climate Analytics & Spatial Anomaly Detection** — Show the **Year × Month RdBu Anomaly Heatmap**, **Annual Rainfall Deviation**, **NASA POWER** solar irradiance, **Global Spatial Temperature Deviation Map**, and **Isolation Forest + Z-score** outlier reports.
6. **Multi-City Comparison & Explainable AI** — Click the preset **`London · Mumbai · Tokyo · New York`** (or `Cape Town · Sydney · São Paulo`), compare humidity/wind/rain/temp, then inspect **SHAP-style Local Signed Feature Contributions**.
7. **NEXUS AI Voice Assistant** — Switch to `English` / `தமிழ்`, trigger the animated **Voice Waveform Orb**, and ask: *"What is the weather in Tokyo?"* → *"Compare it with London."* → *"Explain the difference."*
8. **What-if Sensitivity Simulator** — Slide temperature `+3°C` to demonstrate real inference on the persisted `.joblib` model (pointing out the sensitivity-analysis warning).
9. **API Developer Hub (Tiered SaaS Demo)** — Open **API Developer Hub** as `demo` (`professional` → shows RBAC gate), click **Upgrade to Enterprise (Academic Demo)**, generate a `nx_live_...` API key (copy-once), run a live `X-API-Key` test, and revoke it.
10. **Protected Admin Console** — Sign in via the **Admin** tab (`admin@nexus-ai.local` / `NexusAdmin@2026`) to show server-side RBAC (`403` for non-admin) across horizontal tabs: **Overview**, **Users & Tiers**, **Activity**, **Monitoring & Logs**, and **Settings & Sources**.
11. **Mobile App View** — Open Browser DevTools (`F12` → Toggle Device Toolbar) to show the responsive layout and native-style **Mobile Bottom Navigation Bar**.


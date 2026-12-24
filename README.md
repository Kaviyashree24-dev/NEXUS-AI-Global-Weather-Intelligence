# NEXUS AI — Global Intelligent Weather Forecasting & Climate Analytics Platform

> **Tagline:** Predict the Weather. Understand the Climate. Prepare for Tomorrow.  
> **Category:** Artificial Intelligence, Machine Learning, Data Science & Climate Technology  
> **Hackathon Edition:** OpenVerse National Hackathon (2-Member B.Tech AI & Data Science Team)

---

## 1. Project Overview

**NEXUS AI** is a full-stack global weather intelligence and climate analytics platform combining real-time weather monitoring, chronological machine-learning forecasting, historical ERA5 reanalysis analytics, dual-method anomaly detection, transparent extreme weather risk indicators, what-if model sensitivity analysis, explainable AI, role-protected authentication/administration, and a context-aware **English & Tamil Voice/Chat Assistant**.

## 2. Problem Statement

- Weather information is scattered across disconnected sources with limited analytical context.
- Conventional weather apps display numbers without explaining unusual patterns, historical baselines, or model uncertainty.
- Students, farmers, researchers, and urban planners need transparent forecasting benchmarks and interpretable climate insights rather than black-box claims.

## 3. Proposed Solution

NEXUS AI unifies live data collection (Open-Meteo NWP + ERA5 + NASA POWER), caching/auth (FastAPI + SQLite), chronological ML benchmarking (Linear Regression, Random Forest, XGBoost + Persistence Baseline), dual-method anomaly detection, transparent risk rules, and a grounded conversational voice assistant inside a responsive dark-navy control-centre interface.

## 4. Main Features (All 13 Modules + Voice Assistant)

1. **Landing Page** — Animated atmospheric canvas visual, project intro, CTAs, feature highlights, architecture overview, team details.
2. **User Authentication** — Registration, login, logout, `scrypt` password hashing with per-user salts, HMAC-SHA256 signed expiring tokens, input validation.
3. **Global Weather Dashboard** — Live temperature, feels-like, high/low, humidity, wind speed & direction, MSLP pressure, precipitation, cloud cover, **sunrise/sunset**, coordinate & city search, 14 global station markers.
4. **Interactive Global Weather Map** — Leaflet.js + keyless Esri Dark Gray Canvas tiles with **Temperature / Rainfall** marker layers and rich popups.
5. **AI Prediction Centre** — Forecasts `temp_mean`, `temp_max`, `temp_min`, and `precipitation` (1–7 days) with **chronological 70% Train / 15% Validation / 15% Held-out Test** splits, `joblib` model persistence (`trained_models/`), real MAE/RMSE/R² metrics, and ML vs Open-Meteo NWP comparison.
6. **Climate Analytics** — Custom date-range filtering, daily temp + 30-day rolling mean, monthly climatology, temperature deviation bars, seasonal summaries, yearly table, and **NASA POWER** solar irradiance reference.
7. **Climate Anomaly Detection** — Same-month statistical **Z-score** + **Isolation Forest** multivariate outlier detection with explicit statistical-vs-extreme distinction.
8. **Extreme Weather Risk Analysis** — Transparent `Low / Moderate / High` indicators (Heatwave, Heavy Rainfall, Dry Spell, Strong Wind, Cold Anomaly) with documented thresholds and links to IMD, WMO, and NOAA.
9. **Multi-City Weather Comparison** — Compare 2–5 cities live and historically (preloaded with **Karur, Chennai, Coimbatore**).
10. **Explainable AI Insights** — Real normalized feature importances, grounded plain-language explanations, uncertainty intervals, and SQLite run history.
11. **What-if Weather Simulator** — Sliders adjust model inputs (`ΔT`, humidity, wind, pressure, rainfall) and run real inference on the persisted `joblib` model with clear sensitivity-analysis warnings.
12. **User Profile & History** — Edit preferences (`°C/°F`, `en-US/ta-IN`, default city), saved locations CRUD, recent searches, personal ML prediction history.
13. **Admin Console (Role-Protected)** — Registered users management (activate/deactivate), dataset metadata, persisted `joblib` artifacts, external API health checks, and error log monitor.
14. **NEXUS AI Voice & Chat Assistant** — Floating drawer + full-page mode, Web Speech API STT/TTS (**English & Tamil**), context-aware multi-turn memory (*"What is the weather in Chennai?" → "Compare it with Karur." → "Explain the difference."*), real backend tool routing, inline result cards & mini Plotly charts.

## 5. System Architecture

```text
Open-Meteo (NWP / ERA5 / Geocoding) + NASA POWER
                │
                ▼
     FastAPI Backend + SQLite (WAL)
  ├── auth.py (scrypt + HMAC tokens)
  ├── weather_client.py (caching + health)
  ├── ml_engine.py (70/15/15 + joblib + what-if)
  ├── analytics.py (trends + Isolation Forest + risk)
  └── assistant.py (intent router + EN/TA context)
                │
                ▼
  Dark Observatory Web UI (HTML/CSS/JS)
  ├── Leaflet.js Dark Map
  ├── Plotly.js Scientific Charts
  └── Web Speech API (Voice EN / TA)
```

## 6. Technology Stack

| Layer | Technologies |
| --- | --- |
| Frontend | HTML5, CSS3, Vanilla JS, Plotly.js, Leaflet.js, Web Speech API |
| Backend | Python 3.11+, FastAPI, Uvicorn, Pydantic, HTTPX |
| Machine Learning | Pandas, NumPy, Scikit-learn, XGBoost, Joblib |
| Database | SQLite (WAL mode; PostgreSQL-ready schema via `DATABASE_URL`) |
| Data Sources | Open-Meteo Forecast/Archive/Geocoding, NASA POWER RE API |

## 7. Data Sources

- **Open-Meteo Forecast API** — Live observations, sunrise/sunset, 7-day NWP reference forecast (keyless).
- **Open-Meteo Historical Archive (ERA5)** — Multi-year daily reanalysis observations (keyless).
- **Open-Meteo Geocoding API** — Worldwide city search (plus direct `lat, lon` coordinate parsing).
- **NASA POWER Daily Point API** — Recent satellite-derived solar irradiance reference (keyless).
- **IMD / OpenWeather / External LLM** — Optional environment-configured integrations (never hardcoded; transparently reported as not configured when keys are absent).

## 8. Machine Learning & Evaluation Methodology

- **Feature Engineering (leakage-free):** Lagged values (`t−1, t−2, t−3, t−7`), rolling means (`7d, 14d, 30d`), auxiliary lagged drivers (humidity, wind, pressure, rainfall, diurnal range), cyclical day-of-year (`sin/cos`).
- **Split Strategy:** Strict chronological **70% Train / 15% Validation / 15% Held-out Test**.
- **Model Selection:** Best model selected strictly by **Validation RMSE** among Linear Regression, Random Forest Regressor, and XGBoost Regressor; benchmarked against a naive Persistence Baseline (`t−1`).
- **Evaluation Metrics:** `MAE`, `RMSE`, `R²`, plus Actual vs Predicted test plots. Zero fabricated accuracy percentages.
- **Persistence:** Best model bundles are saved in `trained_models/<location>_<target>.joblib` for reuse and What-if inference.

## 9. Folder Structure

```text
nexus-ai/
├── backend/
│   ├── __init__.py
│   ├── config.py          # Environment config & paths
│   ├── auth.py            # scrypt hashing & HMAC-SHA256 tokens
│   ├── database.py        # SQLite schema & migrations
│   ├── weather_client.py  # Open-Meteo & NASA POWER clients
│   ├── ml_engine.py       # Training, persistence & what-if engine
│   ├── analytics.py       # Climate stats, anomalies & risk rules
│   ├── assistant.py       # Context-aware EN/TA voice/chat router
│   └── main.py            # FastAPI routes & SPA server
├── frontend/
│   ├── index.html         # Landing page, Auth modal & 11 modules
│   ├── css/styles.css     # Dark Navy & Cyan glass design system
│   └── js/                # api.js, map.js, charts.js, assistant.js, app.js
├── tests/
│   └── test_nexus_ai.py   # Automated pytest verification suite
├── data/                  # Auto-created SQLite DB (gitignored)
├── trained_models/        # Saved joblib artifacts (gitignored)
├── .env.example
├── .gitignore
├── Dockerfile
├── requirements.txt
└── README.md
```

## 10. Installation & Running Locally (VS Code / Windows · Python 3.11)

```powershell
# 1. Navigate to the project folder
cd nexus-ai

# 2. Create and activate a virtual environment (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
pip install -r requirements.txt

# 4. (Optional) Copy environment template
copy .env.example .env

# 5. Start the FastAPI server
uvicorn backend.main:app --reload --port 8000
```

On **macOS / Linux**:
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

Open **http://localhost:8000** for the web app and **http://localhost:8000/docs** for Swagger API documentation.

### Pre-seeded Local Hackathon Accounts
- **Demo User:** `demo@nexus-ai.local` / `NexusDemo@2026` *(override via `.env` before public deployment)*
- **Admin User:** `admin@nexus-ai.local` / `NexusAdmin@2026` *(override via `.env` before public deployment)*

## 11. Running Automated Tests

```bash
pytest -v tests/test_nexus_ai.py
```

## 12. Key API Endpoints

- **Auth:** `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- **Profile (Auth):** `GET / PUT /api/profile`, `GET / POST / DELETE /api/profile/saved-locations`
- **Weather:** `GET /api/weather/global`, `GET /api/weather/live`, `GET /api/weather/nasa-power`, `GET /api/cities/search`
- **ML & What-if:** `POST /api/ml/forecast`, `POST /api/ml/whatif`, `GET /api/ml/runs`, `GET /api/ml/models`
- **Analytics:** `GET /api/climate/analytics`, `GET /api/climate/anomalies`, `GET /api/climate/risk`, `POST /api/compare`
- **Assistant:** `POST /api/assistant/chat`, `GET / DELETE /api/assistant/history`
- **Admin (Role: `admin`):** `GET /api/admin/overview`, `GET /api/admin/users`, `PATCH /api/admin/users/{id}/status`, `GET /api/admin/datasets`, `GET /api/admin/models`, `GET /api/admin/errors`

## 13. Hackathon Live Demo Flow

1. Open the Landing Page → showcase animated globe & architecture.
2. Click **Log In** → **Fill Demo User** → enter Dashboard.
3. Inspect global map (`Temperature` / `Rainfall` layer toggle) and **Karur** live weather (including sunrise/sunset).
4. Open **AI Prediction Centre** → train & evaluate models for Karur → highlight real `MAE`, `RMSE`, `R²` & saved `.joblib` artifact.
5. Open **Climate Analytics** → apply custom date range & show NASA POWER solar chart.
6. Open **Anomaly Detection** & **Extreme Risk** → highlight statistical vs extreme distinction & IMD/WMO/NOAA links.
7. Open **City Comparison** (Karur, Chennai, Coimbatore).
8. Open **What-if Simulator** → shift temp `+3°C` and show real model output delta.
9. Open **AI Voice Assistant** → ask *"What is the weather in Chennai?"* → *"Compare it with Karur."* → *"Explain the difference."* (and test Tamil query / mic button!).
10. Switch to Admin login to showcase **Admin Console** (API health, datasets, persisted models, user management, error logs).

## 14. Limitations & Future Enhancements

- Short-archive (2–5 yr) statistics reflect recent variability, not 30-year WMO climate normals.
- Regression models struggle to predict abrupt convective rainfall events compared to operational physics NWP ensembles.
- What-if outputs measure statistical model sensitivity only, not real atmospheric physics.
- External LLM & IMD API integrations activate when credentials are configured in `.env`.
- **Future Work:** LSTM sequence models, SHAP beeswarm plots, PostgreSQL migration via SQLAlchemy/Alembic, scheduled background ingestion, and live IMD official alert feeds.

## 15. Team Responsibilities

- **Member 1 (AI / Backend Lead):** Python, FastAPI, Open-Meteo/NASA POWER ingestion, SQLite/auth security, ML pipeline, anomaly/risk engine, assistant tool router, pytest suite.
- **Member 2 (Frontend / UX Lead):** Dark Navy Observatory UI, Landing Page, Auth UX, Leaflet interactive map, Plotly visualizations, Web Speech API voice integration, demo presentation.

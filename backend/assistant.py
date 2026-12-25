"""NEXUS AI Intelligent Context-Aware Weather & Climate Assistant.

Uses structured intent routing and entity extraction to query REAL NEXUS AI
backend services (Open-Meteo live weather, chronological ML forecasting,
climate analytics, Isolation Forest anomaly detection, extreme risk analysis,
and multi-city comparison). Tracks multi-turn conversation context in SQLite.

Supports English (en-US) and Tamil (ta-IN) queries & spoken output summaries.
No external LLM key is required; clearly reports grounded template routing.
"""

from __future__ import annotations

import ast
import asyncio
import operator
import os
import re
from typing import Any, Optional

import httpx

from . import analytics, config, database as db, ml_engine, translator, weather_client

# Single source of truth for city/regional aliases (English, alternate spellings, Indian & world scripts)
CITY_ALIASES: dict[str, str] = {**weather_client.LOCATION_ALIASES, **translator.MULTILINGUAL_CITY_ALIASES}

_INTENT_LABELS: dict[str, str] = {
    "current_weather": "Live Weather",
    "compare": "City Comparison",
    "temp_forecast": "ML Temperature Forecast",
    "rain_forecast": "ML Rainfall Forecast",
    "anomaly": "Anomaly Detection",
    "risk": "Extreme Weather Risk",
    "climate": "Historical Climate",
    "explain": "AI Explanation",
    "recent_data": "Recent Data",
    "conversation_recap": "Conversation Recap",
    "general_qa": "General / Concept Q&A",
    "greeting": "Greeting",
}

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_calc(text: str) -> Optional[str]:
    """Safely evaluate simple arithmetic expressions like '25 * 4' or 'what is 12 + 8?'."""
    expr = re.sub(r"^(?:what is|calculate|compute|solve|eval)\s+", "", text.strip(), flags=re.IGNORECASE).strip(" ?=")
    if not re.fullmatch(r"[\d\s\+\-\*/%\.\(\)]+", expr) or not any(ch in expr for ch in "+-*/%"):
        return None
    if len(expr) > 48:
        return None

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
            if isinstance(node.op, ast.Pow):
                exp = _eval(node.right)
                if abs(exp) > 12:
                    raise ValueError("Exponent too large")
            return _SAFE_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
            return _SAFE_OPS[type(node.op)](_eval(node.operand))
        raise ValueError("Unsupported expression")

    try:
        val = _eval(ast.parse(expr, mode="eval"))
        if val.is_integer():
            return f"{expr} = **{int(val)}**"
        return f"{expr} = **{val:.4f}**".rstrip("0").rstrip(".")
    except Exception:
        return None


# Grounded built-in knowledge base for weather science, ML evaluation, NEXUS AI platform, and common tech/general Q&A
_CONCEPT_KB: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("ooty", "udhagamandalam", "cooler", "elevation", "altitude", "lapse rate", "hill station"),
        "Meteorology — Lapse Rate",
        "**Why hill stations like Ooty (Udhagamandalam) are cooler:** Air temperature drops with altitude at roughly **6.5 °C per 1,000 meters** (the standard environmental lapse rate). Because Ooty sits around **2,240 m** above sea level in the Nilgiris while coastal Chennai sits near sea level, Ooty typically stays **10–14 °C cooler** than lowland Tamil Nadu cities.",
    ),
    (
        ("el nino", "el niño", "la nina", "la niña", "enso"),
        "Climate Science — ENSO",
        "**El Niño & La Niña (ENSO):** Periodic warming (**El Niño**) or cooling (**La Niña**) of sea-surface temperatures in the central/eastern equatorial Pacific. ENSO shifts global jet streams and tropical rainfall — El Niño often weakens the Indian Southwest Monsoon, while La Niña tends to strengthen it.",
    ),
    (
        ("cyclone", "hurricane", "typhoon", "storm form"),
        "Meteorology — Cyclones",
        "**How cyclones form:** Over warm ocean waters (**≥ 26.5 °C**), moist air rises and creates a low-pressure center. Rising vapor condenses, releasing latent heat that strengthens the updraft, while Earth's Coriolis effect spins the system counterclockwise in the Northern Hemisphere (like Bay of Bengal cyclones affecting Tamil Nadu).",
    ),
    (
        ("monsoon", "northeast monsoon", "southwest monsoon"),
        "Climate Science — Monsoon",
        "**Indian Monsoons:** Seasonal wind reversals driven by differential heating between land and ocean. The **Southwest Monsoon (Jun–Sep)** brings most of India's rainfall, while **Tamil Nadu** receives a large share of its annual rain during the **Northeast Monsoon (Oct–Dec)**.",
    ),
    (
        ("greenhouse", "global warming", "climate change", "carbon dioxide", "co2"),
        "Climate Science — Greenhouse Effect",
        "**Greenhouse Effect & Climate Change:** Gases like CO₂, methane (CH₄), and water vapor trap outgoing infrared radiation, keeping Earth habitable. Increasing human-driven greenhouse gas concentrations raise global average temperatures, shifting rainfall extremes and heatwave frequency.",
    ),
    (
        ("humidity", "dew point", "relative humidity"),
        "Meteorology — Humidity",
        "**Relative Humidity & Dew Point:** Relative humidity (%) measures how close air is to full moisture saturation at its current temperature. Warm air holds more water vapor than cold air — so high humidity makes hot days feel warmer (higher heat index) because sweat evaporates more slowly.",
    ),
    (
        ("pressure", "barometric", "hpa", "millibar", "mslp"),
        "Meteorology — Pressure",
        "**Atmospheric Pressure (hPa):** Weight of the air column above a point (sea-level average ≈ **1013.25 hPa**). Falling pressure usually signals rising air, cloudiness, and approaching rain/storms, while rising pressure generally indicates drier, clearer conditions.",
    ),
    (
        ("rmse", "mae", "r2", "r²", "r-squared", "evaluation metric"),
        "ML Evaluation Metrics",
        "**How NEXUS AI evaluates models (on held-out unseen test data):**\n• **MAE (Mean Absolute Error):** Average absolute error in °C or mm — easy to interpret.\n• **RMSE (Root Mean Squared Error):** Penalizes larger forecast mistakes more heavily than MAE.\n• **R² (Coefficient of Determination):** Share of variance explained by the model (`1.0` is perfect, `0.0` matches predicting the mean).",
    ),
    (
        ("xgboost", "gradient boost", "random forest", "linear regression", "ensemble"),
        "ML Models in NEXUS AI",
        "**ML Forecasting Models in NEXUS AI:**\n• **Linear Regression:** Fast interpretable baseline.\n• **Random Forest:** Bagged ensemble of decision trees reducing variance on lagged features.\n• **XGBoost / Gradient Boosting:** Sequential trees that correct prior residual errors.\n• **NEXUS Ensemble:** Inverse-Validation-RMSE weighted blend evaluated strictly chronologically (70/15/15 split).",
    ),
    (
        ("isolation forest", "z-score", "z score"),
        "Anomaly Detection Methods",
        "**How Anomaly Detection works here:** NEXUS AI combines two statistical signals:\n• **Same-month Z-score:** Measures how many standard deviations a day sits from its historical monthly normal.\n• **Isolation Forest:** Unsupervised tree-based algorithm that isolates unusual multivariate combinations (temp, rain, humidity, wind, pressure).\nRemember: a statistical outlier is *not* automatically an official severe-weather warning.",
    ),
    (
        ("shap", "explainable ai", "xai", "feature importance"),
        "Explainable AI (XAI)",
        "**Explainable AI in NEXUS AI:** Shows both **global feature importance** (which lags/variables the model relies on overall) and **SHAP-style local signed contributions** (whether a feature pushed today's prediction up `+` or down `−`). Correlations inside a model do not prove physical causation.",
    ),
    (
        ("era5", "nwp", "open-meteo", "nasa power"),
        "Weather Data Sources",
        "**Data Sources used by NEXUS AI:**\n• **Open-Meteo Forecast (NWP):** Operational numerical weather prediction for live conditions and 7-day reference.\n• **Open-Meteo ERA5 Archive:** Reanalysis historical daily weather used for ML training & climate normals.\n• **NASA POWER:** Satellite-derived daily solar irradiance reference (`kWh/m²/day`).",
    ),
    (
        ("nexus ai", "tech stack", "how does this work", "about this project", "tiers", "api developer hub"),
        "NEXUS AI Platform Guide",
        "**About NEXUS AI (Planetary Intelligence Observatory):**\n• **Backend:** Python, FastAPI, SQLite (WAL), scikit-learn, XGBoost/GBR, `joblib`, `scrypt` + HMAC auth.\n• **Frontend:** Responsive HTML/CSS/JS, Leaflet dark map (+ IDW heat field), Plotly charts, Web Speech API (EN / தமிழ்).\n• **Access Tiers:** `standard` (basic), `professional` (full analytics & voice), `enterprise` (unlocks SHA-256 **API Developer Hub** & live `X-API-Key` tester).",
    ),
    (
        ("machine learning", "what is ml", "deep learning", "artificial intelligence", "what is ai"),
        "Artificial Intelligence & ML",
        "**AI & Machine Learning:** **AI** is software designed to perform tasks like reasoning, perception, or forecasting. **Machine Learning (ML)** learns statistical patterns directly from historical data instead of relying only on hard-coded rules — for example, learning how lagged temperature, humidity, and pressure relate to tomorrow's weather.",
    ),
    (
        ("python", "fastapi", "sqlite", "javascript", "html", "css"),
        "Software Engineering",
        "**Web & Data Stack:** **Python** powers data science and ML pipelines; **FastAPI** exposes validated async REST APIs with automatic OpenAPI/Swagger docs; **SQLite** provides lightweight embedded SQL storage; and **HTML/CSS/JavaScript** renders the interactive browser UI.",
    ),
    (
        ("hackathon", "presentation", "demo tip", "how to present"),
        "Hackathon Demo Tips",
        "**Strong NEXUS AI Demo Sequence:** Landing Page → Sign In → Global Dashboard (7 continents + Antarctica) → Click map coordinates → AI Prediction Centre (70/15/15 ML vs NWP) → Spatial Anomaly Map & Climate Heatmap → Voice Assistant (`Ooty / Udhagamandalam` + follow-up comparison + conversation recap) → API Developer Hub upgrade & key test → Tabbed Admin Console.",
    ),
]


def _match_knowledge_base(text: str) -> Optional[tuple[str, str]]:
    """Return (topic_label, answer) when the query matches our grounded built-in knowledge base."""
    low = text.lower()
    has_city = any(a in low for a in CITY_ALIASES)
    is_concept_q = bool(re.search(r"\b(what is|what are|define|meaning of|how does|how do|why is|why does|why are|difference between|explain)\b", low))
    # Never hijack live lookups like "humidity in Karur", "weather in Ooty", or "compare Chennai and Karur"
    if has_city and not is_concept_q:
        return None
    if ("ooty" in low or "udhagamandalam" in low or "udhagamadalm" in low) and not any(
        k in low for k in ("why", "cooler", "cold", "elevation", "altitude", "lapse")
    ):
        return None
    for keywords, topic, answer in _CONCEPT_KB:
        if any(k in low for k in keywords):
            return (topic, answer)
    return None


async def _call_optional_llm(question: str, history: list[dict[str, Any]], is_ta: bool, target_iso: str = "en") -> Optional[tuple[str, str]]:
    """Use configured GEMINI_API_KEY or OPENAI_API_KEY for open-domain & multilingual questions."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    recent_turns = [
        f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content'][:220]}"
        for m in history[-10:]
    ]
    ctx_block = "\n".join(recent_turns) if recent_turns else "(No prior turns)"
    eff_iso = "ta" if is_ta else (target_iso or "en")
    target_info = translator.get_lang_info(eff_iso)
    if eff_iso == "en":
        lang_note = "Reply in the same language the user wrote in (default English)."
    else:
        lang_note = f"Reply concisely and naturally in {target_info['name']} ({target_info['native']})."
    sys_prompt = (
        "You are NEXUS AI Assistant inside a global weather & climate intelligence platform. "
        "Answer the user's question accurately, concisely, and helpfully — even if it is outside weather. "
        "Never fabricate live weather readings or model accuracies. " + lang_note
    )
    user_prompt = f"Conversation context:\n{ctx_block}\n\nUser question: {question}"

    try:
        async with httpx.AsyncClient(timeout=18.0) as client:
            if gemini_key:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key}"
                r = await client.post(
                    url,
                    json={
                        "system_instruction": {"parts": [{"text": sys_prompt}]},
                        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    },
                )
                r.raise_for_status()
                parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    return (text, "Gemini API (with NEXUS conversation context)")
            elif openai_key:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.4,
                    },
                )
                r.raise_for_status()
                text = (r.json()["choices"][0]["message"]["content"] or "").strip()
                if text:
                    return (text, "OpenAI API (with NEXUS conversation context)")
    except Exception:
        return None
    return None

_STOP_PHRASES = (
    "predict", "forecast", "weather", "temperature", "temp", "rainfall", "rain",
    "humidity", "wind", "climate", "history", "historical", "trend", "trends",
    "anomaly", "anomalies", "unusual", "risk", "extreme", "heatwave", "alert",
    "compare", "versus", "vs", "with", "and", "between", "difference", "explain",
    "why", "how", "what", "is", "the", "in", "at", "for", "of", "tomorrow",
    "today", "next", "days", "week", "it", "there", "this", "that", "model",
    "accuracy", "tell", "me", "show", "about", "current", "now", "give", "please",
    "recent", "latest", "fresh", "refresh", "update", "updated", "data", "live",
    "searches", "predictions", "activity", "history", "also", "called",
    "conversation", "conversations", "chat", "discussed", "recap", "summarize", "summary",
    "வானிலை", "மழை", "வெப்பநிலை", "ஒப்பிடு", "முன்னறிவிப்பு", "காலநிலை", "விளக்கு",
    "சமீபத்திய", "புதிய", "தற்போதைய", "உரையாடல்",
)


def _curated_by_name(name: str) -> Optional[dict[str, Any]]:
    return weather_client.resolve_known_location(name)


def _display_city_name(city: dict[str, Any]) -> str:
    """Include official alias when helpful (e.g. 'Ooty (Udhagamandalam)')."""
    name = city.get("name", "Selected Location")
    aka = city.get("also_known_as")
    if aka and aka.lower() not in name.lower():
        return f"{name} ({aka})"
    return name


def _wants_refresh(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("refresh", "fresh ", "latest", "updated", "right now", "live now", "force update", "புதிய"))


def _is_weather_lookup(text: str) -> bool:
    """Return True if the query looks like a live weather lookup rather than general Q&A."""
    low = text.lower()
    if re.search(r"-?\d{1,2}\.\d+\s*,\s*-?\d{1,3}\.\d+", text):
        return True
    if any(k in low for k in ("weather", "temperature", "temp", "humidity", "wind", "rain", "shower", "cloudy", "sunny", "forecast", "pressure", "sunrise", "sunset", "வானிலை", "மழை", "வெப்பநிலை")):
        # Exclude pure conceptual "what is humidity / how does cyclone form" questions
        if re.match(r"^(what is|what are|define|how does|how do|why is|why does)\s+", low) and not any(a in low for a in CITY_ALIASES):
            return False
        return True
    # Pure city name lookup (e.g. "Ooty", "udhagamadalm", "Chennai")
    if any(alias in low for alias in CITY_ALIASES) and len(low.split()) <= 4:
        return True
    return False


def _detect_intent(text: str) -> str:
    low = text.lower()

    # 1. Conversation recap / history explanation
    if any(k in low for k in (
        "conversation", "what did we talk", "what did we discuss", "what were our",
        "what did i ask", "explain what we", "summarize our", "summarize chat",
        "summary of chat", "summary of our", "chat history", "my previous question",
        "our previous", "recap", "my questions",
        "நாம் என்ன பேசினோம்", "உரையாடல்", "என் கேள்விகள்",
    )):
        return "conversation_recap"

    # 2. Recent SQLite data summary & Live USGS tsunami/seismic watch
    if any(k in low for k in (
        "tsunami", "tidal wave", "wave origin", "generating wave", "generate wave",
        "where are waves", "waves near", "before attack", "coast at risk",
        "சுனாமி", "அலை உருவாக", "அலை",
    )) or any(k in low for k in translator.MULTILINGUAL_TSUNAMI_WORDS):
        return "tsunami"
    if any(k in low for k in ("recent data", "recent update", "recent weather", "recent search", "recent prediction", "recent activity", "latest data", "latest update", "what did i search", "show recent", "சமீபத்திய")):
        return "recent_data"

    # 3. Explain previous forecast/comparison OR conceptual metric/ML question
    if _match_knowledge_base(text) is not None or _safe_calc(text) is not None:
        return "general_qa"
    if any(k in low for k in ("explain", "why", "feature", "rmse", "mae", "r2", "r²", "accuracy", "difference", "reason", "விளக்கு", "ஏன்", "வேறுபாடு")):
        return "explain"
    if any(k in low for k in ("compare", " vs ", "versus", "better", "hotter", "wetter", "ஒப்பிடு")):
        return "compare"
    if any(k in low for k in ("anomal", "unusual", "abnormal", "outlier", "weird", "அசாதாரண")):
        return "anomaly"
    if any(k in low for k in (
        "risk", "heatwave", "flood", "drought", "extreme", "danger", "alert",
        "warning", "early warning", "before danger", "is it safe", "upcoming storm",
        "ஆபத்து", "எச்சரிக்கை", "முன்னெச்சரிக்கை",
    )) or any(k in low for k in translator.MULTILINGUAL_RISK_WORDS):
        return "risk"
    if any(k in low for k in ("rain", "precip", "shower", "மழை")) and any(k in low for k in ("predict", "forecast", "will it", "next", "tomorrow", "week", "முன்னறிவிப்பு", "கணிப்பு")):
        return "rain_forecast"
    if any(k in low for k in ("predict", "forecast", "next 7", "next 5", "next 3", "tomorrow", "முன்னறிவிப்பு", "கணிப்பு")):
        return "temp_forecast"
    if any(k in low for k in ("climate", "historical", "history", "trend", "annual", "monthly", "season", "காலநிலை", "வரலாறு")):
        return "climate"
    if (
        any(k in low for k in ("hello", "hi ", "hey", "help", "who are you", "வணக்கம்"))
        or any(k in low for k in translator.MULTILINGUAL_GREETING_WORDS)
    ) and len(low.split()) <= 5 and not any(k in low for k in translator.MULTILINGUAL_WEATHER_WORDS):
        return "greeting"
    if _is_weather_lookup(text) or any(k in low for k in translator.MULTILINGUAL_WEATHER_WORDS):
        return "current_weather"
    return "general_qa"


async def _extract_cities(text: str, allow_geocode: bool = True) -> list[dict[str, Any]]:
    """Extract up to 3 real locations from query text using aliases, coords, and Open-Meteo geocoding."""
    low = text.lower()
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Check direct coordinates
    coord_match = re.search(r"(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)", text)
    if coord_match:
        lat, lon = float(coord_match.group(1)), float(coord_match.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            found.append({"name": f"Coord ({lat:.2f}, {lon:.2f})", "country": "Custom", "latitude": lat, "longitude": lon})
            return found

    # 2. Check known aliases in order of appearance (prefer longer alias matches on overlap)
    hits: list[tuple[int, int, str]] = []
    for alias, canonical in CITY_ALIASES.items():
        pos = low.find(alias)
        if pos != -1:
            hits.append((pos, -len(alias), canonical))
    hits.sort(key=lambda x: (x[0], x[1]))
    for _, _, canonical in hits:
        if canonical.lower() in seen:
            continue
        city = _curated_by_name(canonical)
        if city:
            found.append(dict(city))
            seen.add(canonical.lower())

    if found or not allow_geocode:
        return found[:3]

    # 3. Fallback: extract candidate after preposition OR standalone location phrase and geocode
    prep = re.search(r"(?:\bin\b|\bfor\b|\bat\b|\bwith\b|\babout\b)\s+([a-zA-Z][a-zA-Z\s-]{2,28})", text, re.IGNORECASE)
    raw_candidate = prep.group(1).strip(" ?.,!") if prep else text.strip(" ?.,!")
    words = [w for w in re.split(r"[\s,]+", raw_candidate) if w.lower() not in _STOP_PHRASES and len(w) >= 2]
    clean_q = " ".join(words[:3]).strip()
    if len(clean_q) >= 3:
        alias_hit = weather_client.resolve_known_location(clean_q)
        if alias_hit:
            return [alias_hit]
        try:
            results = await weather_client.search_locations(clean_q, count=1)
            if results:
                return [results[0]]
        except Exception:
            pass
    return []


def _load_last_context(session_id: str) -> dict[str, Any]:
    history = db.get_assistant_history(session_id, limit=20)
    ctx: dict[str, Any] = {}
    for msg in history:
        if msg["role"] == "assistant" and msg.get("metadata", {}).get("context"):
            ctx.update(msg["metadata"]["context"])
    return ctx


async def handle_chat(
    message: str,
    session_id: str,
    active_city: Optional[dict[str, Any]] = None,
    language: str = "en-US",
    user_id: Optional[int] = None,
) -> dict[str, Any]:
    """Process a user query, route to real backend tools, persist history, and reply."""
    text = (message or "").strip()
    if not text:
        raise ValueError("Please enter a weather or climate question.")

    lang_iso = translator.detect_language(text, language)
    lang_info = translator.get_lang_info(lang_iso)
    pack = translator.get_native_pack(lang_iso)
    is_ta = lang_iso == "ta"
    already_localized = lang_iso in ("en", "ta")
    translation_mode = "native"
    route_text = translator.strip_language_instruction(text)
    intent = _detect_intent(route_text)
    force_refresh = _wants_refresh(route_text)
    prior_history = db.get_assistant_history(session_id, limit=40)
    prev_ctx: dict[str, Any] = {}
    for msg in prior_history:
        if msg["role"] == "assistant" and msg.get("metadata", {}).get("context"):
            prev_ctx.update(msg["metadata"]["context"])
    allow_geo = intent not in ("conversation_recap", "recent_data", "tsunami", "greeting", "general_qa")
    extracted = await _extract_cities(route_text, allow_geocode=allow_geo)
    used_llm_flag = False

    # Resolve primary city using extracted -> previous context -> active dashboard city -> London
    fallback_city = prev_ctx.get("last_city") or active_city or _curated_by_name("London")
    city = extracted[0] if extracted else fallback_city
    if city:
        known_city = weather_client.resolve_known_location(city.get("name", ""))
        if known_city and known_city.get("also_known_as") and not city.get("also_known_as"):
            city = {**city, "also_known_as": known_city["also_known_as"]}
    city_label = _display_city_name(city)

    if user_id and extracted:
        try:
            rec_name, rec_country, _ = weather_client.normalize_place_names(city["name"], city.get("country", ""))
            db.record_recent_search(
                user_id,
                rec_name,
                rec_country,
                float(city["latitude"]),
                float(city["longitude"]),
            )
        except Exception:
            pass

    db.save_assistant_message(session_id, "user", text, intent=intent, user_id=user_id)

    cards: list[dict[str, Any]] = []
    chart: Optional[dict[str, Any]] = None
    suggestions: list[str] = []
    data_source = "Open-Meteo API & NEXUS AI ML Engine"
    freshness_label = ""
    fetched_at = ""
    limitations = ""
    new_ctx: dict[str, Any] = {**prev_ctx, "last_city": city, "last_intent": intent}

    try:
        if intent == "greeting":
            reply = f"**NEXUS AI Assistant ({lang_info['native']})**\n{pack['greeting']}" if lang_iso not in ("en", "ta") else (
                "வணக்கம்! நான் **NEXUS AI Assistant**. நேரடி வானிலை, 7-நாள் ML முன்னறிவிப்பு, மழை கணிப்பு, சமீபத்திய தரவு, உரையாடல் சுருக்கம், மற்றும் பொதுக் கேள்விகளுக்கு என்னிடம் கேட்கலாம்."
                if is_ta
                else "Hello! I am **NEXUS AI Assistant**. I query live Open-Meteo weather data, trained ML forecasting models, historical climate analytics, anomaly detection, multi-city comparisons, recent SQLite records, **conversation recaps**, and **general/science questions** — and I respond in **27+ Indian and world languages** (Auto-Detect enabled!)."
            )
            already_localized = True
            speak_text = pack["greeting"] if lang_iso != "en" else reply.replace("**", "")
            suggestions = [
                "Weather in Ooty (Udhagamandalam)",
                "Summarize our conversation",
                "Show recent data",
                "How do cyclones form?",
            ]

        elif intent == "conversation_recap":
            # Build a real turn-by-turn explanation from SQLite prior_history (excludes current prompt)
            turns: list[tuple[dict[str, Any], Optional[dict[str, Any]]]] = []
            i = 0
            while i < len(prior_history):
                m = prior_history[i]
                if m["role"] == "user":
                    ans = prior_history[i + 1] if (i + 1 < len(prior_history) and prior_history[i + 1]["role"] == "assistant") else None
                    turns.append((m, ans))
                    i += 2 if ans else 1
                else:
                    i += 1

            if not turns:
                reply = (
                    "இந்த உரையாடலில் இன்னும் முந்தைய கேள்விகள் எதுவும் இல்லை. வானிலை, கணிப்பு, அல்லது எந்த பொதுக் கேள்வியையும் கேளுங்கள் — பிறகு நான் உரையாடலை விளக்குவேன்!"
                    if is_ta
                    else "We haven't had any earlier messages in this conversation yet! Ask about any city's weather, forecasts, comparisons, or general questions — then ask me to **explain our conversation** anytime."
                )
                speak_text = "There are no earlier messages in this conversation yet."
                cards = [
                    {"label": "User Turns", "value": "0", "meta": "Fresh session"},
                    {"label": "Topics", "value": "0", "meta": "Ready to start"},
                    {"label": "Cities", "value": "0", "meta": "Ask any location"},
                ]
            else:
                topics: list[str] = []
                cities_seen: list[str] = []
                bullet_lines: list[str] = []
                for idx, (u_msg, a_msg) in enumerate(turns[-10:], start=1):
                    t_label = _INTENT_LABELS.get(u_msg.get("intent") or "", "Query")
                    if t_label not in topics:
                        topics.append(t_label)
                    a_ctx = (a_msg or {}).get("metadata", {}).get("context", {}) if a_msg else {}
                    c_name = (a_ctx.get("last_city") or {}).get("name")
                    if c_name and c_name not in cities_seen and u_msg.get("intent") not in ("general_qa", "greeting", "conversation_recap"):
                        cities_seen.append(c_name)
                    q_short = u_msg["content"].replace("\n", " ").strip()[:80]
                    if a_msg:
                        raw_first = a_msg["content"].split("\n")[0].replace("**", "").strip()
                        ans_short = raw_first[:95] + ("…" if len(raw_first) > 95 else "")
                    else:
                        ans_short = "Recorded."
                    bullet_lines.append(f"{idx}. **You asked ({t_label}):** *\"{q_short}\"* → {ans_short}")

                city_str = ", ".join(cities_seen) if cities_seen else "None specifically"
                topic_str = ", ".join(topics)
                header = (
                    f"**உரையாடல் விளக்கம் ({len(turns)} கேள்விகள்)**\n"
                    f"• **தலைப்புகள்:** {topic_str}\n"
                    f"• **பேசப்பட்ட நகரங்கள்:** {city_str}\n\n"
                    if is_ta
                    else f"**Conversation Recap & Explanation ({len(turns)} user turns)**\n"
                    f"• **Topics covered:** {topic_str}\n"
                    f"• **Locations discussed:** {city_str}\n\n"
                    f"**Turn-by-turn breakdown:**\n"
                )
                reply = header + "\n".join(bullet_lines)
                speak_text = f"In this conversation, you asked {len(turns)} questions covering {topic_str}. Locations discussed include {city_str}."
                cards = [
                    {"label": "User Turns", "value": str(len(turns)), "meta": "Stored in SQLite"},
                    {"label": "Topics", "value": str(len(topics)), "meta": topics[0]},
                    {"label": "Cities", "value": str(len(cities_seen)), "meta": cities_seen[-1] if cities_seen else "General"},
                ]

                # Optionally enrich with configured external LLM
                llm_out = await _call_optional_llm(
                    f"Provide a concise natural summary explaining these user questions and outcomes: {text}",
                    prior_history,
                    is_ta,
                    target_iso=lang_iso,
                )
                if llm_out:
                    reply = llm_out[0] + "\n\n" + "\n".join(bullet_lines[-5:])
                    data_source = llm_out[1]
                    used_llm_flag = True
                    already_localized = True
                    translation_mode = "llm"

            if not used_llm_flag:
                data_source = "SQLite Session Conversation Log"
            limitations = "Grounded strictly in the messages recorded inside this browser session."
            suggestions = [
                "Show recent data",
                f"Refresh weather in {city['name']}",
                "What is RMSE?",
            ]

        elif intent == "general_qa":
            # 1. Try external LLM if configured via GEMINI_API_KEY / OPENAI_API_KEY
            llm_out = await _call_optional_llm(text, prior_history, is_ta, target_iso=lang_iso)
            if llm_out:
                reply, data_source = llm_out
                speak_text = reply.replace("**", "")[:260]
                used_llm_flag = True
                already_localized = True
                translation_mode = "llm"
                cards = [{"label": "Mode", "value": "LLM Q&A", "meta": "Context-aware"}]
                limitations = "Generated using configured external LLM with your recent NEXUS conversation context."
            else:
                calc = _safe_calc(text)
                kb_hit = _match_knowledge_base(text)
                if calc:
                    reply = f"**Quick Calculation:**\n{calc}"
                    speak_text = calc.replace("**", "").replace("=", "equals")
                    cards = [{"label": "Type", "value": "Math", "meta": "Exact evaluation"}]
                    data_source = "NEXUS Safe Expression Evaluator"
                    limitations = "Evaluated locally without external services."
                elif kb_hit:
                    topic, answer = kb_hit
                    reply = answer
                    speak_text = answer.replace("**", "").replace("•", "")[:260]
                    cards = [{"label": "Topic", "value": topic.split("—")[0].strip(), "meta": "Grounded KB"}]
                    data_source = f"NEXUS Built-in Knowledge Base ({topic})"
                    limitations = "Scientific/technical reference explanation. Configure GEMINI_API_KEY or OPENAI_API_KEY in .env for open-domain LLM answers."
                else:
                    clean_q = text[:120]
                    reply = (
                        f"**உங்கள் கேள்வி குறித்து:** *\"{clean_q}\"*\n"
                        f"நான் **NEXUS AI Assistant** — நேரடி வானிலை, கணிப்பு, மற்றும் பொதுக் கேள்விகளுக்கு உதவுகிறேன். "
                        f"தற்போது வெளிப்புற LLM சாவி (`.env` இல் `GEMINI_API_KEY` / `OPENAI_API_KEY`) இணைக்கப்படவில்லை, அதனால் வானிலை/அறிவியல்/ML தலைப்புகள், கணக்கீடுகள் மற்றும் உரையாடல் சுருக்கங்களுக்கு உடனே பதிலளிக்கிறேன்."
                        if is_ta
                        else f"**Regarding your question:** *\"{clean_q}\"*\n\n"
                        f"That topic is outside my live weather/ML tools and built-in reference notes right now. "
                        f"Because no external LLM key (`GEMINI_API_KEY` or `OPENAI_API_KEY`) is configured in `.env`, I won't make up an answer for it — "
                        f"adding either key enables full open-domain answers on **any** subject using your chat history.\n\n"
                        f"**What I can answer right now (offline/live):**\n"
                        f"• Live weather, forecasts, anomalies & comparisons (e.g., *Ooty / Udhagamandalam*, *Karur*, *Tokyo*)\n"
                        f"• Weather/climate science (*El Niño, cyclones, monsoons, humidity, lapse rate, pressure*)\n"
                        f"• AI/ML & platform topics (*RMSE, MAE, R², XGBoost, Isolation Forest, SHAP, tech stack, tiers*)\n"
                        f"• Quick math (e.g., *`25 * 4`*) and **explaining our entire conversation** (*\"Summarize our conversation\"*)"
                    )
                    speak_text = f"I noted your question about {clean_q[:60]}. Add a Gemini or OpenAI key in your dot env file to enable full open-domain answers."
                    cards = [
                        {"label": "Status", "value": "No LLM Key", "meta": "Honest grounding"},
                        {"label": "Built-in KB", "value": "Active", "meta": "Science / ML / Math"},
                        {"label": "Session", "value": f"{len(prior_history)} msgs", "meta": "Ask to recap"},
                    ]
                    data_source = "NEXUS Grounded Template Router (No External LLM)"
                    limitations = "No answer was fabricated. Set GEMINI_API_KEY or OPENAI_API_KEY in .env for unrestricted Q&A."
            suggestions = [
                "Summarize our conversation",
                "How do cyclones form?",
                "What is RMSE?",
                "Weather in Ooty (Udhagamandalam)",
            ]

        elif intent == "recent_data":
            snapshots = db.list_recent_live_snapshots(limit=5)
            recent_runs = db.get_recent_model_runs(limit=4)
            recent_searches = db.list_recent_searches(user_id, limit=5) if user_id else []

            lines = [
                "**சமீபத்திய NEXUS AI தரவு சுருக்கம் (SQLite)**" if is_ta else "**Most Recent NEXUS AI Data (Live SQLite Records)**"
            ]
            if snapshots:
                snap_lines = []
                for s in snapshots:
                    age_lbl = weather_client.format_freshness_label(True, s["age_seconds"]).replace("Cached · ", "")
                    known_s = weather_client.resolve_known_location(s["name"])
                    lbl = _display_city_name({**s, "also_known_as": known_s.get("also_known_as") if known_s else None})
                    snap_lines.append(f"  • **{lbl}:** {s['temperature']}°C ({s['condition']}, RH {s['humidity']}%) — updated {age_lbl}")
                lines.append("\n**Recent Live Weather Snapshots:**\n" + "\n".join(snap_lines))
            else:
                lines.append("\nNo cached live snapshots yet — ask about any city to fetch fresh data.")

            if recent_runs:
                run_lines = [
                    f"  • **{r['location_name']}** ({r['target']}): {r['best_model'].replace(' Regressor', '')} · {r['created_at'][:16].replace('T', ' ')}"
                    for r in recent_runs
                ]
                lines.append("\n**Recent ML Forecast Runs:**\n" + "\n".join(run_lines))

            if recent_searches:
                srch = ", ".join(r["name"] for r in recent_searches)
                lines.append(f"\n**Your Recent Searches:** {srch}")

            reply = "\n".join(lines)
            speak_text = (
                f"Showing {len(snapshots)} recent live weather snapshots and {len(recent_runs)} recent machine learning runs from your NEXUS AI database."
            )
            cards = [
                {"label": "Live Snapshots", "value": str(len(snapshots)), "meta": "Most recent cached"},
                {"label": "Recent ML Runs", "value": str(len(recent_runs)), "meta": "Evaluated 70/15/15"},
                {
                    "label": "Latest Station",
                    "value": f"{snapshots[0]['temperature']}°C" if snapshots else "—",
                    "meta": snapshots[0]["name"] if snapshots else "None yet",
                },
            ]
            data_source = "SQLite Live Cache & ML Run Log"
            freshness_label = weather_client.format_freshness_label(True, snapshots[0]["age_seconds"]) if snapshots else "No cached data"
            fetched_at = snapshots[0]["fetched_at"] if snapshots else ""
            limitations = "Shows real stored records only; type 'refresh weather in <city>' to pull brand-new data from Open-Meteo."
            suggestions = [
                "Refresh weather in Ooty",
                "Weather in London",
                "Compare Tokyo and London",
            ]

        elif intent == "tsunami":
            tsu = await weather_client.fetch_tsunami_seismic_feed(force_refresh=force_refresh)
            events = tsu.get("tsunami_events") or []
            fetched_at = tsu.get("fetched_at") or ""
            freshness_label = "Cached" if tsu.get("cached") else "Live · just fetched"
            if events:
                ev_lines = []
                for e in events[:5]:
                    near = e.get("nearest_coastal_cities") or []
                    near_txt = (
                        "\n    ↳ Nearest coasts: " + " • ".join(
                            f"**{c['name']}, {c['country']}** ({c['distance_km']:,} km, {c['eta_label']} deep-water ETA)"
                            for c in near[:3]
                        )
                        if near
                        else ""
                    )
                    ev_lines.append(
                        f"  • **M{e['magnitude']}** — {e['place']} ({e['latitude']:.2f}°, {e['longitude']:.2f}° · depth {e['depth_km']} km · `{(e['time_utc'] or '')[:16].replace('T', ' ')} UTC`){near_txt}"
                    )
                reply = (
                    f"**சுனாமி அலை உருவாகும் இடம் & எச்சரிக்கை செய்தி (USGS நேரடித் தரவு)**\n"
                    f"கடந்த 7 நாட்களில் **{tsu['total_scanned']}** M4.5+ நிலநடுக்கங்களில் **{tsu['tsunami_count']}** சுனாமி-குறியிடப்பட்ட நிகழ்வுகள் கண்டறியப்பட்டன:\n"
                    + "\n".join(ev_lines)
                    + "\n\n_ஆழ்கடல் அலை வேக மதிப்பீடு (~700 km/h) மட்டுமே. அதிகாரப்பூர்வ எச்சரிக்கைகளுக்கு: **tsunami.incois.gov.in** (இந்தியா) மற்றும் **tsunami.gov** (NOAA)._"
                    if is_ta
                    else f"**Wave-Generation Origin & Coastal Alert Message (Live USGS M4.5+ Feed — Past 7 Days)**\n"
                    f"Scanned **{tsu['total_scanned']}** earthquakes worldwide; **{tsu['tsunami_count']}** carry an official USGS tsunami flag:\n"
                    + "\n".join(ev_lines)
                    + "\n\n*Scientific note:* Earthquakes cannot be predicted before rupture, but between detection and coastal arrival there is a warning window. "
                    "Times above use the shallow-water deep-ocean approximation (~700 km/h). Always rely on official bulletins from **NOAA Tsunami.gov**, **INCOIS India** (`tsunami.incois.gov.in`), and local authorities."
                )
                top_near = (events[0].get("nearest_coastal_cities") or [{}])[0]
                near_spoken = (
                    f" Nearest coastal city is {top_near['name']}, {top_near['country']} at {top_near['distance_km']} kilometers."
                    if top_near.get("name")
                    else ""
                )
                speak_text = f"In the past 7 days, USGS flagged {tsu['tsunami_count']} earthquakes for tsunami evaluation. Latest wave origin is magnitude {events[0]['magnitude']} near {events[0]['place']}.{near_spoken}"
            else:
                reply = (
                    f"**Global Tsunami & Seismic Watch (USGS Past 7 Days)**\n"
                    f"Scanned **{tsu['total_scanned']}** M4.5+ global earthquakes — **0** tsunami-flagged events in the past 7 days.\n"
                    f"Always verify official advisories via **NOAA Tsunami.gov** or **INCOIS India** (`tsunami.incois.gov.in`)."
                )
                speak_text = f"Zero tsunami-flagged earthquakes were reported by USGS in the past 7 days across {tsu['total_scanned']} M4.5 plus events."
            cards = [
                {"label": "Tsunami Flags", "value": str(tsu["tsunami_count"]), "meta": "Past 7 days (USGS)"},
                {"label": "Quakes Scanned", "value": str(tsu["total_scanned"]), "meta": "Global M4.5+"},
                {"label": "Latest Flag", "value": f"M{events[0]['magnitude']}" if events else "None", "meta": (events[0]["place"][:22] if events else "All clear")},
            ]
            data_source = tsu["source"]
            limitations = tsu["disclaimer"]
            suggestions = [
                "Show recent data",
                "How do cyclones form?",
                "Summarize our conversation",
            ]

        elif intent == "compare":
            if len(extracted) >= 2:
                c1, c2 = extracted[0], extracted[1]
            elif len(extracted) == 1 and prev_ctx.get("last_city") and prev_ctx["last_city"]["name"].lower() != extracted[0]["name"].lower():
                c1, c2 = prev_ctx["last_city"], extracted[0]
            else:
                c1 = city
                alt_name = "Tokyo" if c1["name"].lower() != "tokyo" else "London"
                c2 = _curated_by_name(alt_name)

            l1, l2, r1, r2 = await asyncio.gather(
                weather_client.fetch_live_weather(c1["latitude"], c1["longitude"], c1["name"], c1.get("country", ""), force_refresh=force_refresh),
                weather_client.fetch_live_weather(c2["latitude"], c2["longitude"], c2["name"], c2.get("country", ""), force_refresh=force_refresh),
                weather_client.fetch_historical_weather(c1["latitude"], c1["longitude"], years=3, name=c1["name"]),
                weather_client.fetch_historical_weather(c2["latitude"], c2["longitude"], years=3, name=c2["name"]),
            )
            cl1 = await asyncio.to_thread(analytics.compute_climate_analytics, r1, c1["name"])
            cl2 = await asyncio.to_thread(analytics.compute_climate_analytics, r2, c2["name"])
            lbl1, lbl2 = _display_city_name(c1), _display_city_name(c2)
            freshness_label = l1.get("freshness_label") or ""
            fetched_at = l1.get("fetched_at") or ""

            t1, t2 = l1["current"]["temperature"], l2["current"]["temperature"]
            tdiff = round((t1 or 0) - (t2 or 0), 1)
            warmer = lbl1 if tdiff >= 0 else lbl2
            rain_diff = round(cl1["summary"]["avg_annual_rainfall"] - cl2["summary"]["avg_annual_rainfall"], 0)

            reply = (
                f"**{lbl1} vs {lbl2} (நேரடி ஒப்பீடு)**\n"
                f"• {lbl1}: **{t1}°C**, ஈரப்பதம் {l1['current']['humidity']}%, ஆண்டு சராசரி மழை **{cl1['summary']['avg_annual_rainfall']:.0f} mm**\n"
                f"• {lbl2}: **{t2}°C**, ஈரப்பதம் {l2['current']['humidity']}%, ஆண்டு சராசரி மழை **{cl2['summary']['avg_annual_rainfall']:.0f} mm**\n"
                f"தற்போது **{warmer}** சுமார் **{abs(tdiff)}°C** அதிக வெப்பமாக உள்ளது."
                if is_ta
                else f"**Live Comparison: {lbl1} vs {lbl2}**\n"
                f"• **{lbl1}:** {t1}°C ({l1['current']['condition']}), RH {l1['current']['humidity']}%, wind {l1['current']['wind_speed']} km/h, 3-yr avg rain {cl1['summary']['avg_annual_rainfall']:.0f} mm/yr.\n"
                f"• **{lbl2}:** {t2}°C ({l2['current']['condition']}), RH {l2['current']['humidity']}%, wind {l2['current']['wind_speed']} km/h, 3-yr avg rain {cl2['summary']['avg_annual_rainfall']:.0f} mm/yr.\n\n"
                f"Currently, **{warmer}** is warmer by **{abs(tdiff)}°C**. Historically, annual rainfall differs by **{abs(rain_diff):.0f} mm/yr**."
            )
            speak_text = f"Comparing {c1['name']} and {c2['name']}. {c1['name']} is {t1} degrees and {c2['name']} is {t2} degrees. {warmer} is warmer by {abs(tdiff)} degrees Celsius."
            cards = [
                {"label": c1["name"], "value": f"{t1}°C", "meta": f"RH {l1['current']['humidity']}% • {cl1['summary']['avg_annual_rainfall']:.0f} mm/yr"},
                {"label": c2["name"], "value": f"{t2}°C", "meta": f"RH {l2['current']['humidity']}% • {cl2['summary']['avg_annual_rainfall']:.0f} mm/yr"},
                {"label": "Temp Diff", "value": f"{abs(tdiff)}°C", "meta": f"{c1['name'] if tdiff >= 0 else c2['name']} warmer"},
            ]
            chart = {
                "type": "compare_rain",
                "title": f"Monthly Avg Rainfall: {c1['name']} vs {c2['name']}",
                "labels": [m["label"] for m in cl1["monthly_climatology"]],
                "series": [
                    {"name": c1["name"], "values": [m["avg_monthly_rainfall"] for m in cl1["monthly_climatology"]]},
                    {"name": c2["name"], "values": [m["avg_monthly_rainfall"] for m in cl2["monthly_climatology"]]},
                ],
            }
            new_ctx["last_comparison"] = {
                "city1": c1["name"],
                "city2": c2["name"],
                "t1": t1,
                "t2": t2,
                "tdiff": tdiff,
                "rh1": l1["current"]["humidity"],
                "rh2": l2["current"]["humidity"],
                "rain1": cl1["summary"]["avg_annual_rainfall"],
                "rain2": cl2["summary"]["avg_annual_rainfall"],
            }
            data_source = "Open-Meteo Forecast & ERA5 Archive"
            limitations = "Historical rainfall compares 3-year ERA5 reanalysis averages at point coordinates."
            suggestions = [
                "Explain the difference",
                f"Predict rainfall in {c1['name']}",
                f"Check anomalies in {c2['name']}",
            ]

        elif intent in ("temp_forecast", "rain_forecast"):
            target = "precipitation" if intent == "rain_forecast" else "temperature"
            live, rows = await asyncio.gather(
                weather_client.fetch_live_weather(city["latitude"], city["longitude"], city["name"], city.get("country", ""), force_refresh=force_refresh),
                weather_client.fetch_historical_weather(city["latitude"], city["longitude"], years=4, name=city["name"]),
            )
            freshness_label = live.get("freshness_label") or ""
            fetched_at = live.get("fetched_at") or ""
            loc_key = db.make_location_key(city["latitude"], city["longitude"])
            fc = await asyncio.to_thread(
                ml_engine.train_and_forecast, rows, city["name"], target, 7, live.get("api_forecast_7d", []), loc_key
            )
            best = next((m for m in fc["metrics"] if m["model"] == fc["best_model"]), fc["metrics"][0])
            db.log_model_run(
                location_key=loc_key,
                location_name=city["name"],
                target=target,
                horizon_days=7,
                best_model=fc["best_model"],
                metrics=fc["metrics"],
                feature_importance=fc["feature_importance"],
                train_rows=fc["train_rows"],
                val_rows=fc["val_rows"],
                test_rows=fc["test_rows"],
                user_id=user_id,
                model_path=fc.get("model_artifact", ""),
                forecast=fc["forecast"],
            )
            unit = fc["unit"]
            day1 = fc["forecast"][0]
            day7 = fc["forecast"][-1]
            t_label = "மழை கணிப்பு" if (is_ta and target == "precipitation") else ("வெப்பநிலை கணிப்பு" if is_ta else ("rainfall" if target == "precipitation" else "mean temperature"))

            reply = (
                f"**{city['name']} — 7-நாள் ML {t_label}**\n"
                f"சிறந்த மாதிரி: **{fc['best_model']}** (RMSE = {best['rmse']:.2f} {unit}, R² = {best['r2']:.3f})\n"
                f"• நாள் 1 ({day1['date']}): **{day1['ml_prediction']} {unit}** (வரம்பு: {day1['lower_bound']}–{day1['upper_bound']})\n"
                f"• நாள் 7 ({day7['date']}): **{day7['ml_prediction']} {unit}**"
                if is_ta
                else f"**7-Day Independent ML {t_label.title()} Forecast — {city['name']}**\n"
                f"Trained & evaluated **{fc['best_model']}** on chronological 70/15/15 split ({fc['test_rows']} unseen test days):\n"
                f"• **MAE:** {best['mae']:.2f} {unit} · **RMSE:** {best['rmse']:.2f} {unit} · **R²:** {best['r2']:.3f}\n"
                f"• **Day 1 ({day1['date']}):** {day1['ml_prediction']} {unit} (80% range {day1['lower_bound']}–{day1['upper_bound']}, API ref: {day1['api_reference']} {unit})\n"
                f"• **Day 7 ({day7['date']}):** {day7['ml_prediction']} {unit} (API ref: {day7['api_reference']} {unit})"
            )
            speak_text = f"For {city['name']}, the {fc['best_model']} predicts {day1['ml_prediction']} {unit} on day 1 and {day7['ml_prediction']} {unit} on day 7, with test RMSE {best['rmse']:.2f} {unit}."
            cards = [
                {"label": "Best Model", "value": fc["best_model"].replace(" Regressor", ""), "meta": f"R² {best['r2']:.3f}"},
                {"label": "Day 1 ML", "value": f"{day1['ml_prediction']} {unit}", "meta": f"API ref {day1['api_reference']} {unit}"},
                {"label": "Test RMSE", "value": f"{best['rmse']:.2f} {unit}", "meta": f"MAE {best['mae']:.2f} {unit}"},
            ]
            chart = {
                "type": "forecast",
                "title": f"ML vs NWP Forecast ({city['name']}, {unit})",
                "labels": [d["date"] for d in fc["forecast"]],
                "series": [
                    {"name": "ML Forecast", "values": [d["ml_prediction"] for d in fc["forecast"]]},
                    {"name": "Open-Meteo API", "values": [d["api_reference"] for d in fc["forecast"]]},
                ],
            }
            new_ctx["last_forecast"] = {
                "city": city["name"],
                "target": target,
                "unit": unit,
                "best_model": fc["best_model"],
                "mae": best["mae"],
                "rmse": best["rmse"],
                "r2": best["r2"],
                "headline": fc["explanation"]["headline"],
                "narrative": fc["explanation"]["narrative"],
                "top_drivers": fc["explanation"]["top_drivers"],
            }
            data_source = "NEXUS AI Trained ML Engine + Open-Meteo ERA5/NWP"
            limitations = fc["explanation"]["scientific_boundary"]
            suggestions = [
                "Explain this prediction",
                f"Compare {city['name']} with Chennai",
                f"Check weather risk in {city['name']}",
            ]

        elif intent == "anomaly":
            rows = await weather_client.fetch_historical_weather(city["latitude"], city["longitude"], years=4, name=city["name"])
            anom = await asyncio.to_thread(analytics.detect_anomalies, rows, city["name"])
            latest = anom["reports"][0] if anom["reports"] else None
            reply = (
                f"**Anomaly Detection — {city['name']}**\n"
                f"Scanned **{anom['total_days_scanned']:,} historical days** using monthly Z-score thresholds + Isolation Forest.\n"
                f"• Flagged anomalies: **{anom['total_anomalies']}** ({anom['anomaly_rate_pct']}% rate; **{anom['recent_180d_anomalies']}** in the past 180 days).\n"
                + (
                    f"• Most recent outlier (**{latest['date']}**): {latest['category']} — {latest['analysis']} (Ref: {latest['reference_range']})."
                    if latest
                    else "• No notable anomalies found."
                )
            )
            speak_text = f"In {city['name']}, {anom['total_anomalies']} statistical anomalies were flagged across {anom['total_days_scanned']} days, including {anom['recent_180d_anomalies']} in the last 180 days."
            cards = [
                {"label": "Scanned", "value": f"{anom['total_days_scanned']:,} d", "meta": "ERA5 archive"},
                {"label": "Flagged", "value": str(anom["total_anomalies"]), "meta": f"{anom['anomaly_rate_pct']}% rate"},
                {"label": "Last 180d", "value": str(anom["recent_180d_anomalies"]), "meta": "Outlier days"},
            ]
            data_source = "Open-Meteo ERA5 + Isolation Forest / Z-Score"
            limitations = "A statistical anomaly indicates deviation from historical baselines — NOT necessarily a confirmed severe weather event."
            suggestions = [
                f"Check extreme risk in {city['name']}",
                f"Show climate trend for {city['name']}",
            ]

        elif intent == "risk":
            live, rows = await asyncio.gather(
                weather_client.fetch_live_weather(city["latitude"], city["longitude"], city["name"], city.get("country", ""), force_refresh=force_refresh),
                weather_client.fetch_historical_weather(city["latitude"], city["longitude"], years=3, name=city["name"]),
            )
            tsu = None
            try:
                tsu = await weather_client.fetch_tsunami_seismic_feed(force_refresh=False)
            except Exception:
                tsu = None
            freshness_label = live.get("freshness_label") or ""
            fetched_at = live.get("fetched_at") or ""
            rk = await asyncio.to_thread(analytics.analyze_extreme_risk, live, rows)
            ew = await asyncio.to_thread(analytics.compute_early_warnings, live, tsu)
            highs = [i["title"] for i in rk["indicators"] if i["level"] == "High"]
            mods = [i["title"] for i in rk["indicators"] if i["level"] == "Moderate"]
            alert_lines = [
                f"  • [{a['severity']}] {a['icon']} **{a['title']}** ({a['lead_time_label']}) — {a['peak_value']}"
                for a in ew["alerts"][:4]
            ]
            alerts_block = (
                "\n\n**Pre-Danger Early Warnings:**\n" + "\n".join(alert_lines)
                if alert_lines
                else "\n\n**Pre-Danger Early Warnings:** All clear — no severe weather thresholds or close tsunami flags detected right now."
            )
            reply = (
                f"**Early Warning & Risk Overview — {city['name']}: {ew['status']} Alerts / {rk['overall_level']} Risk**\n"
                f"• High risk indicators: {', '.join(highs) if highs else 'None'}\n"
                f"• Moderate risk indicators: {', '.join(mods) if mods else 'None'}"
                f"{alerts_block}\n\n"
                f"_{ew['scientific_note']}_"
            )
            speak_text = (
                f"For {city['name']}, early warning status is {ew['status']} with {ew['alert_count']} active upcoming alerts, "
                f"and overall 7-day analytical risk is {rk['overall_level']}."
            )
            cards = [
                {"label": "Alert Status", "value": ew["status"], "meta": f"{ew['alert_count']} upcoming"},
                {"label": "7d Risk", "value": rk["overall_level"], "meta": city["name"]},
                {"label": "High Alerts", "value": str(ew["high_count"]), "meta": "Pre-danger"},
            ]
            data_source = "Open-Meteo Hourly/7d Forecast + Historical Percentiles + USGS Seismic Feed"
            limitations = ew["scientific_note"]
            suggestions = [f"Predict rainfall in {city['name']}", "tsunami", f"Check anomalies in {city['name']}"]

        elif intent == "climate":
            rows = await weather_client.fetch_historical_weather(city["latitude"], city["longitude"], years=4, name=city["name"])
            cl = await asyncio.to_thread(analytics.compute_climate_analytics, rows, city["name"])
            s = cl["summary"]
            reply = (
                f"**Historical Climate Summary — {city['name']}** ({cl['period']['start']} → {cl['period']['end']})\n"
                f"• Mean temperature: **{s['avg_temp']}°C** (short-archive linear slope: {s['temp_trend_per_year']:+.3f} °C/yr)\n"
                f"• Average annual rainfall: **{s['avg_annual_rainfall']} mm**\n"
                f"• Observed extremes: High **{s['hottest_day']['value']}°C** ({s['hottest_day']['date']}), Low **{s['coldest_day']['value']}°C**, Wettest **{s['wettest_day']['value']} mm** ({s['wettest_day']['date']})."
            )
            speak_text = f"Over the archive period, {city['name']} averages {s['avg_temp']} degrees Celsius and {s['avg_annual_rainfall']} millimeters of rainfall per year."
            cards = [
                {"label": "Mean Temp", "value": f"{s['avg_temp']}°C", "meta": f"Trend {s['temp_trend_per_year']:+.3f}/yr"},
                {"label": "Annual Rain", "value": f"{s['avg_annual_rainfall']} mm", "meta": f"{cl['observation_count']} days"},
                {"label": "Record High", "value": f"{s['hottest_day']['value']}°C", "meta": s["hottest_day"]["date"]},
            ]
            data_source = "Open-Meteo ERA5 Reanalysis"
            limitations = "A 4-year archive summarizes recent variability and should not be cited as a 30-year WMO climate normal."
            suggestions = [f"Detect anomalies in {city['name']}", f"Compare {city['name']} with Coimbatore"]

        elif intent == "explain":
            if "difference" in text.lower() and prev_ctx.get("last_comparison"):
                cmp_d = prev_ctx["last_comparison"]
                reply = (
                    f"**Explanation: {cmp_d['city1']} vs {cmp_d['city2']}**\n"
                    f"• Temperature gap is **{cmp_d['tdiff']:+.1f}°C** ({cmp_d['city1']} {cmp_d['t1']}°C vs {cmp_d['city2']} {cmp_d['t2']}°C).\n"
                    f"• Humidity differs by **{cmp_d['rh1'] - cmp_d['rh2']:+.0f}%** ({cmp_d['rh1']}% vs {cmp_d['rh2']}%).\n"
                    f"• Historically, annual rainfall differs by **{cmp_d['rain1'] - cmp_d['rain2']:+.0f} mm/yr** ({cmp_d['rain1']:.0f} vs {cmp_d['rain2']:.0f} mm/yr), reflecting local coastal vs inland climate exposure and seasonal monsoon timing."
                )
                speak_text = f"The difference between {cmp_d['city1']} and {cmp_d['city2']} is {abs(cmp_d['tdiff']):.1f} degrees Celsius and {abs(cmp_d['rain1'] - cmp_d['rain2']):.0f} millimeters of annual rainfall."
                data_source = "Previous Live Comparison Results"
                limitations = "Observed differences reflect point-level conditions and 3-year averages."
            elif prev_ctx.get("last_forecast"):
                lf = prev_ctx["last_forecast"]
                drivers = ", ".join(f"{d['label']} ({d['importance_pct']:.1f}%)" for d in lf.get("top_drivers", []))
                reply = (
                    f"**Explanation: {lf['best_model']} Forecast for {lf['city']}**\n"
                    f"{lf['narrative']}\n\n"
                    f"• **Key statistical drivers (correlations, not proven causes):** {drivers}\n"
                    f"• **Held-out test accuracy:** MAE = {lf['mae']:.2f} {lf['unit']}, RMSE = {lf['rmse']:.2f} {lf['unit']}, R² = {lf['r2']:.3f}."
                )
                speak_text = f"The {lf['best_model']} forecast for {lf['city']} relies mainly on {lf['top_drivers'][0]['label']} and achieved test RMSE of {lf['rmse']:.2f} {lf['unit']}."
                data_source = "Latest Trained ML Evaluation"
                limitations = "Feature importances indicate statistical contribution inside the model, not physical causation."
            else:
                reply = "Run a **forecast** (e.g., *\"Predict temperature in London\"*) or a **comparison** (e.g., *\"Compare Tokyo and London\"*) first, then ask me to explain it!"
                speak_text = "Run a forecast or comparison first, then ask me to explain the result."
                data_source = "NEXUS AI Assistant"
            suggestions = ["Predict temperature in London", "Compare Tokyo and London", "Check anomalies in Tokyo"]

        else:  # current_weather
            live = await weather_client.fetch_live_weather(
                city["latitude"], city["longitude"], city["name"], city.get("country", ""), force_refresh=force_refresh
            )
            cur = live["current"]
            freshness_label = live.get("freshness_label") or ""
            fetched_at = live.get("fetched_at") or ""
            obs_time = cur.get("time", "").replace("T", " ") if cur.get("time") else "Latest"
            cond_local = translator.localize_condition(cur.get("condition", ""), lang_iso)
            t_val = cur.get("temperature")
            h_val = cur.get("humidity")
            w_val = cur.get("wind_speed")
            r_val = cur.get("precipitation") or 0
            # Plain-language explanation summary in Tamil / Hindi
            explain_line = ""
            if lang_iso == "ta":
                t_desc = "மிக வெப்பமாக" if (t_val or 0) >= 34 else ("வெப்பமாக" if (t_val or 0) >= 28 else ("இனிமையாக" if (t_val or 0) >= 20 else "குளிராக"))
                h_desc = "ஈரப்பதம் அதிகமாக" if (h_val or 0) >= 75 else ("மிதமான ஈரப்பதம்" if (h_val or 0) >= 45 else "வறண்ட காற்று")
                r_desc = "தற்போது மழை பெய்து வருகிறது." if r_val > 0 else "தற்போது மழை இல்லை."
                explain_line = f"\n\n**விளக்கம்:** {city_label} பகுதியில் தற்போது வானிலை **{t_desc}** ({t_val}°C) உள்ளது. {h_desc} ({h_val}%) மற்றும் காற்றின் வேகம் {w_val} km/h. {r_desc}"
                speak_text = f"{city_label} தற்போதைய வெப்பநிலை {t_val} டிகிரி செல்சியஸ். வானிலை {cond_local}. ஈரப்பதம் {h_val} சதவீதம். காற்று மணிக்கு {w_val} கிலோமீட்டர் வேகம். {r_desc}"
            elif lang_iso == "hi":
                t_desc = "काफी गर्म" if (t_val or 0) >= 34 else ("गर्म" if (t_val or 0) >= 28 else ("सुहावना" if (t_val or 0) >= 20 else "ठंडा"))
                r_desc = "अभी बारिश हो रही है।" if r_val > 0 else "अभी बारिश नहीं हो रही है।"
                explain_line = f"\n\n**व्याख्या:** {city_label} में इस समय मौसम **{t_desc}** ({t_val}°C) है। आर्द्रता {h_val}% और हवा की गति {w_val} km/h है। {r_desc}"
                speak_text = f"{city_label} का वर्तमान तापमान {t_val} डिग्री सेल्सियस है। मौसम {cond_local} है। नमी {h_val} प्रतिशत है। {r_desc}"
            else:
                speak_text = (
                    f"{pack['weather_title'].format(city=city_label)}: "
                    f"{pack['temp']} {t_val}°C, {cond_local}, {pack['hum']} {h_val}%, {pack['wind']} {w_val} km/h."
                )

            reply = (
                f"**{pack['weather_title'].format(city=city_label)}** ({freshness_label})\n"
                f"• **{pack['temp']}:** {t_val}°C ({pack['feels']}: {cur['apparent_temperature']}°C) — **{cond_local}**\n"
                f"• **{pack['hl']}:** {cur.get('temp_max', '—')}°C / {cur.get('temp_min', '—')}°C\n"
                f"• **{pack['hum']}:** {h_val}% · **{pack['wind']}:** {w_val} km/h · **{pack['press']}:** {cur['pressure']} hPa · **{pack['rain']}:** {r_val} mm\n"
                f"• **{pack['obs']}:** {obs_time} ({live.get('timezone', 'local')})"
                f"{explain_line}"
            )
            if lang_iso in translator._NATIVE_PACKS:
                already_localized = True
                translation_mode = "native"
            cards = [
                {"label": pack["temp"], "value": f"{t_val}°C", "meta": cond_local},
                {"label": pack["hum"], "value": f"{h_val}%", "meta": f"{pack['feels']} {cur['apparent_temperature']}°C"},
                {"label": pack["wind"], "value": f"{w_val} km/h", "meta": freshness_label or f"{cur['pressure']} hPa"},
            ]
            data_source = "Open-Meteo Live Forecast API"
            limitations = "Point-grid observation/analysis updated periodically; say 'refresh' for a fresh fetch."
            suggestions = [
                f"Refresh weather in {city['name']}",
                f"Compare it with {'Chennai' if city['name'].lower() != 'chennai' else 'Ooty'}",
                f"Predict rainfall in {city['name']}",
                "tsunami",
            ]
    except Exception as exc:
        reply = f"I couldn't retrieve live backend data for **{city_label}** right now (`{exc}`). Please verify connectivity or try another city."
        speak_text = f"Sorry, I could not retrieve weather data for {city['name']} right now."
        limitations = "Grounded error reported — no values were fabricated."

    # Translate non-English/non-Tamil replies for intents not already natively localized
    if lang_iso not in ("en", "ta") and not already_localized:
        tr = await translator.translate_text_optional(reply, "en", lang_iso)
        if tr:
            reply, translation_mode = tr
            tr_spk = await translator.translate_text_optional(speak_text, "en", lang_iso)
            if tr_spk:
                speak_text = tr_spk[0]
        else:
            # Honest zero-crash hybrid fallback using native section header
            header_key = "tsunami_title" if intent == "tsunami" else ("risk_title" if intent == "risk" else None)
            if header_key and lang_iso in translator._NATIVE_PACKS:
                reply = f"**[{lang_info['native']}] {pack[header_key]}**\n" + reply
                translation_mode = "hybrid_native"
            else:
                translation_mode = "fallback_en"

    meta = {
        "context": new_ctx,
        "cards": cards,
        "chart": chart,
        "suggestions": suggestions,
        "data_source": data_source,
        "freshness_label": freshness_label,
        "fetched_at": fetched_at,
        "limitations": limitations,
        "reply_language": lang_info["bcp47"],
        "reply_language_code": lang_iso,
        "reply_language_label": f"{lang_info['native']} ({lang_info['name']})",
        "translation_mode": translation_mode,
    }
    db.save_assistant_message(session_id, "assistant", reply, intent=intent, metadata=meta, user_id=user_id)

    return {
        "session_id": session_id,
        "intent": intent,
        "reply": reply,
        "speak_text": speak_text,
        "cards": cards,
        "chart": chart,
        "suggestions": suggestions,
        "context": {"active_city": city_label, "city_name": city["name"]},
        "data_source": data_source,
        "freshness_label": freshness_label,
        "fetched_at": fetched_at,
        "limitations": limitations,
        "used_llm": used_llm_flag,
        "reply_language": lang_info["bcp47"],
        "reply_language_code": lang_iso,
        "reply_language_label": f"{lang_info['native']} ({lang_info['name']})",
        "translation_mode": translation_mode,
    }

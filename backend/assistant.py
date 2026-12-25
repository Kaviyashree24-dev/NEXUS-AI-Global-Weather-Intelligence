"""NEXUS AI Intelligent Context-Aware Weather & Climate Assistant.

Uses structured intent routing and entity extraction to query REAL NEXUS AI
backend services (Open-Meteo live weather, chronological ML forecasting,
climate analytics, Isolation Forest anomaly detection, extreme risk analysis,
and multi-city comparison). Tracks multi-turn conversation context in SQLite.

Supports English (en-US) and Tamil (ta-IN) queries & spoken output summaries.
No external LLM key is required; clearly reports grounded template routing.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

from . import analytics, config, database as db, ml_engine, weather_client

# Single source of truth for city/regional aliases (English, alternate spellings, Tamil script)
CITY_ALIASES: dict[str, str] = weather_client.LOCATION_ALIASES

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
    "வானிலை", "மழை", "வெப்பநிலை", "ஒப்பிடு", "முன்னறிவிப்பு", "காலநிலை", "விளக்கு",
    "சமீபத்திய", "புதிய", "தற்போதைய",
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


def _detect_intent(text: str) -> str:
    low = text.lower()

    if any(k in low for k in ("recent data", "recent update", "recent weather", "recent search", "recent prediction", "recent activity", "latest data", "latest update", "what did i search", "show recent", "சமீபத்திய")):
        return "recent_data"
    if any(k in low for k in ("explain", "why", "feature", "rmse", "mae", "r2", "r²", "accuracy", "difference", "reason", "விளக்கு", "ஏன்", "வேறுபாடு")):
        return "explain"
    if any(k in low for k in ("compare", " vs ", "versus", "better", "hotter", "wetter", "ஒப்பிடு")):
        return "compare"
    if any(k in low for k in ("anomal", "unusual", "abnormal", "outlier", "weird", "அசாதாரண")):
        return "anomaly"
    if any(k in low for k in ("risk", "heatwave", "flood", "drought", "extreme", "danger", "alert", "ஆபத்து", "எச்சரிக்கை")):
        return "risk"
    if any(k in low for k in ("rain", "precip", "shower", "மழை")) and any(k in low for k in ("predict", "forecast", "will it", "next", "tomorrow", "week", "முன்னறிவிப்பு", "கணிப்பு")):
        return "rain_forecast"
    if any(k in low for k in ("predict", "forecast", "next 7", "next 5", "next 3", "tomorrow", "முன்னறிவிப்பு", "கணிப்பு")):
        return "temp_forecast"
    if any(k in low for k in ("climate", "historical", "history", "trend", "annual", "monthly", "season", "காலநிலை", "வரலாறு")):
        return "climate"
    if any(k in low for k in ("hello", "hi ", "hey", "help", "who are you", "வணக்கம்")) and len(low.split()) <= 5:
        return "greeting"
    return "current_weather"


async def _extract_cities(text: str) -> list[dict[str, Any]]:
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

    if found:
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

    is_ta = language.startswith("ta") or any("\u0b80" <= ch <= "\u0bff" for ch in text)
    intent = _detect_intent(text)
    force_refresh = _wants_refresh(text)
    prev_ctx = _load_last_context(session_id)
    extracted = await _extract_cities(text)

    # Resolve primary city using extracted -> previous context -> active dashboard city -> Karur
    fallback_city = prev_ctx.get("last_city") or active_city or _curated_by_name("Karur")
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
            reply = (
                "வணக்கம்! நான் **NEXUS AI Assistant**. நேரடி வானிலை, 7-நாள் ML முன்னறிவிப்பு, மழை கணிப்பு, சமீபத்திய தரவு, மற்றும் நகர ஒப்பீடுகளை என்னிடம் கேட்கலாம்."
                if is_ta
                else "Hello! I am **NEXUS AI Assistant**. I query live Open-Meteo weather data, trained ML forecasting models, historical climate analytics, anomaly detection, multi-city comparisons, and recent SQLite snapshots directly. You can also ask using alternate names like **Ooty / Udhagamandalam**, **Chennai / Madras**, or **Bengaluru / Bangalore**."
            )
            speak_text = reply.replace("**", "")
            suggestions = [
                "Weather in Ooty (Udhagamandalam)",
                "Show recent data",
                "Predict rainfall in Karur",
                "Compare Karur and Coimbatore",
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
                "Weather in Karur",
                "Compare Ooty and Coimbatore",
            ]

        elif intent == "compare":
            if len(extracted) >= 2:
                c1, c2 = extracted[0], extracted[1]
            elif len(extracted) == 1 and prev_ctx.get("last_city") and prev_ctx["last_city"]["name"].lower() != extracted[0]["name"].lower():
                c1, c2 = prev_ctx["last_city"], extracted[0]
            else:
                c1 = city
                alt_name = "Chennai" if c1["name"].lower() != "chennai" else "Karur"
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
            freshness_label = live.get("freshness_label") or ""
            fetched_at = live.get("fetched_at") or ""
            rk = await asyncio.to_thread(analytics.analyze_extreme_risk, live, rows)
            highs = [i["title"] for i in rk["indicators"] if i["level"] == "High"]
            mods = [i["title"] for i in rk["indicators"] if i["level"] == "Moderate"]
            reply = (
                f"**Analytical Risk Overview — {city['name']}: {rk['overall_level']}**\n"
                f"• High indicators: {', '.join(highs) if highs else 'None'}\n"
                f"• Moderate indicators: {', '.join(mods) if mods else 'None'}\n"
                f"Derived from documented thresholds and upcoming 7-day reference forecasts."
            )
            speak_text = f"Analytical risk status for {city['name']} is {rk['overall_level']}, with {rk['high_risk_count']} high and {rk['moderate_risk_count']} moderate indicators."
            cards = [
                {"label": "Overall", "value": rk["overall_level"], "meta": city["name"]},
                {"label": "High", "value": str(rk["high_risk_count"]), "meta": "Indicators"},
                {"label": "Moderate", "value": str(rk["moderate_risk_count"]), "meta": "Indicators"},
            ]
            data_source = "Open-Meteo Forecast + Historical Percentiles"
            limitations = rk["disclaimer"]
            suggestions = [f"Predict rainfall in {city['name']}", f"Check anomalies in {city['name']}"]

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
                reply = "Run a **forecast** (e.g., *\"Predict temperature in Karur\"*) or a **comparison** (e.g., *\"Compare Chennai and Karur\"*) first, then ask me to explain it!"
                speak_text = "Run a forecast or comparison first, then ask me to explain the result."
                data_source = "NEXUS AI Assistant"
            suggestions = ["Predict temperature in Karur", "Compare Chennai and Karur", "Check anomalies in Karur"]

        else:  # current_weather
            live = await weather_client.fetch_live_weather(
                city["latitude"], city["longitude"], city["name"], city.get("country", ""), force_refresh=force_refresh
            )
            cur = live["current"]
            freshness_label = live.get("freshness_label") or ""
            fetched_at = live.get("fetched_at") or ""
            obs_time = cur.get("time", "").replace("T", " ") if cur.get("time") else "Latest"
            reply = (
                f"**{city_label} தற்போதைய வானிலை** ({freshness_label})\n"
                f"• வெப்பநிலை: **{cur['temperature']}°C** (உணர்வு: {cur['apparent_temperature']}°C) — {cur['condition']}\n"
                f"• அதிக / குறைந்தபட்சம்: {cur.get('temp_max', '—')}°C / {cur.get('temp_min', '—')}°C\n"
                f"• ஈரப்பதம்: **{cur['humidity']}%** · காற்று: **{cur['wind_speed']} km/h** · மழை: **{cur['precipitation']} mm**\n"
                f"• பதிவு நேரம்: {obs_time}"
                if is_ta
                else f"**Current Weather in {city_label}** ({freshness_label})\n"
                f"• **Temperature:** {cur['temperature']}°C (feels like {cur['apparent_temperature']}°C) — **{cur['condition']}**\n"
                f"• **High / Low Today:** {cur.get('temp_max', '—')}°C / {cur.get('temp_min', '—')}°C\n"
                f"• **Humidity:** {cur['humidity']}% · **Wind:** {cur['wind_speed']} km/h · **Pressure:** {cur['pressure']} hPa · **Rain:** {cur['precipitation']} mm\n"
                f"• **Observed at:** {obs_time} ({live.get('timezone', 'local')})"
            )
            speak_text = f"In {city_label}, it is currently {cur['temperature']} degrees Celsius with {cur['condition']}, humidity {cur['humidity']} percent, and wind {cur['wind_speed']} kilometers per hour."
            cards = [
                {"label": "Temp", "value": f"{cur['temperature']}°C", "meta": cur["condition"]},
                {"label": "Humidity", "value": f"{cur['humidity']}%", "meta": f"Feels {cur['apparent_temperature']}°C"},
                {"label": "Wind", "value": f"{cur['wind_speed']} km/h", "meta": freshness_label or f"{cur['pressure']} hPa"},
            ]
            data_source = "Open-Meteo Live Forecast API"
            limitations = "Point-grid observation/analysis updated periodically; say 'refresh' for a fresh fetch."
            suggestions = [
                f"Refresh weather in {city['name']}",
                f"Compare it with {'Chennai' if city['name'].lower() != 'chennai' else 'Ooty'}",
                f"Predict rainfall in {city['name']}",
                "Show recent data",
            ]
    except Exception as exc:
        reply = f"I couldn't retrieve live backend data for **{city_label}** right now (`{exc}`). Please verify connectivity or try another city."
        speak_text = f"Sorry, I could not retrieve weather data for {city['name']} right now."
        limitations = "Grounded error reported — no values were fabricated."

    meta = {
        "context": new_ctx,
        "cards": cards,
        "chart": chart,
        "suggestions": suggestions,
        "data_source": data_source,
        "freshness_label": freshness_label,
        "fetched_at": fetched_at,
        "limitations": limitations,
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
        "used_llm": bool(config.LLM_API_KEY),
    }

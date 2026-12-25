"""Open-Meteo weather data client with caching and WMO weather code mapping.

Integrates three Open-Meteo endpoints:
- Geocoding API: city/location search
- Forecast API: live current conditions + 7-day NWP reference forecast
- Archive API: multi-year historical daily observations (ERA5 reanalysis)
"""

from __future__ import annotations

import asyncio
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from . import config, database as db

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
NASA_POWER_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"

COORD_PATTERN = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def parse_coordinates(query: str) -> Optional[tuple[float, float]]:
    """Parse 'lat, lon' coordinate strings if valid."""
    match = COORD_PATTERN.match(query or "")
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
        return (round(lat, 4), round(lon, 4))
    return None

# Curated worldwide weather stations spanning all 7 continents
CURATED_CITIES: list[dict[str, Any]] = [
    # Asia
    {"name": "Tokyo", "country": "Japan", "admin1": "Tokyo", "continent": "Asia", "latitude": 35.6762, "longitude": 139.6503, "timezone": "Asia/Tokyo"},
    {"name": "Mumbai", "country": "India", "admin1": "Maharashtra", "continent": "Asia", "latitude": 19.0760, "longitude": 72.8777, "timezone": "Asia/Kolkata"},
    {"name": "Dubai", "country": "United Arab Emirates", "admin1": "Dubai", "continent": "Asia", "latitude": 25.2048, "longitude": 55.2708, "timezone": "Asia/Dubai"},
    {"name": "Singapore", "country": "Singapore", "admin1": "Central", "continent": "Asia", "latitude": 1.3521, "longitude": 103.8198, "timezone": "Asia/Singapore"},
    {"name": "New Delhi", "country": "India", "admin1": "Delhi", "continent": "Asia", "latitude": 28.6139, "longitude": 77.2090, "timezone": "Asia/Kolkata"},
    {"name": "Chennai", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 13.0827, "longitude": 80.2707, "timezone": "Asia/Kolkata", "also_known_as": "Madras"},
    {"name": "Karur", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 10.9601, "longitude": 78.0766, "timezone": "Asia/Kolkata"},
    {"name": "Coimbatore", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 11.0168, "longitude": 76.9558, "timezone": "Asia/Kolkata", "also_known_as": "Kovai"},
    {"name": "Ooty", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 11.4102, "longitude": 76.6950, "timezone": "Asia/Kolkata", "also_known_as": "Udhagamandalam"},
    # Europe
    {"name": "London", "country": "United Kingdom", "admin1": "England", "continent": "Europe", "latitude": 51.5074, "longitude": -0.1278, "timezone": "Europe/London"},
    {"name": "Paris", "country": "France", "admin1": "Île-de-France", "continent": "Europe", "latitude": 48.8566, "longitude": 2.3522, "timezone": "Europe/Paris"},
    {"name": "Reykjavik", "country": "Iceland", "admin1": "Capital Region", "continent": "Europe", "latitude": 64.1466, "longitude": -21.9426, "timezone": "Atlantic/Reykjavik"},
    # North America
    {"name": "New York", "country": "United States", "admin1": "New York", "continent": "North America", "latitude": 40.7128, "longitude": -74.0060, "timezone": "America/New_York"},
    {"name": "Toronto", "country": "Canada", "admin1": "Ontario", "continent": "North America", "latitude": 43.6532, "longitude": -79.3832, "timezone": "America/Toronto"},
    # South America
    {"name": "São Paulo", "country": "Brazil", "admin1": "São Paulo", "continent": "South America", "latitude": -23.5505, "longitude": -46.6333, "timezone": "America/Sao_Paulo"},
    {"name": "Buenos Aires", "country": "Argentina", "admin1": "Buenos Aires", "continent": "South America", "latitude": -34.6037, "longitude": -58.3816, "timezone": "America/Argentina/Buenos_Aires"},
    # Africa
    {"name": "Cairo", "country": "Egypt", "admin1": "Cairo", "continent": "Africa", "latitude": 30.0444, "longitude": 31.2357, "timezone": "Africa/Cairo"},
    {"name": "Cape Town", "country": "South Africa", "admin1": "Western Cape", "continent": "Africa", "latitude": -33.9249, "longitude": 18.4241, "timezone": "Africa/Johannesburg"},
    # Australia / Oceania
    {"name": "Sydney", "country": "Australia", "admin1": "New South Wales", "continent": "Australia", "latitude": -33.8688, "longitude": 151.2093, "timezone": "Australia/Sydney"},
    # Antarctica
    {"name": "McMurdo Station", "country": "Antarctica", "admin1": "Ross Island", "continent": "Antarctica", "latitude": -77.8419, "longitude": 166.6863, "timezone": "Antarctica/McMurdo"},
]

# Known city/regional aliases (English, alternate spellings, and Tamil script)
EXTRA_LOCATIONS: list[dict[str, Any]] = [
    {"name": "Bengaluru", "country": "India", "admin1": "Karnataka", "continent": "Asia", "latitude": 12.9716, "longitude": 77.5946, "timezone": "Asia/Kolkata", "also_known_as": "Bangalore"},
    {"name": "Kodaikanal", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 10.2381, "longitude": 77.4892, "timezone": "Asia/Kolkata", "also_known_as": "Kodai"},
    {"name": "Madurai", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 9.9252, "longitude": 78.1198, "timezone": "Asia/Kolkata"},
    {"name": "Tiruchirappalli", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 10.7905, "longitude": 78.7047, "timezone": "Asia/Kolkata", "also_known_as": "Trichy"},
    {"name": "Thoothukudi", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 8.7642, "longitude": 78.1348, "timezone": "Asia/Kolkata", "also_known_as": "Tuticorin"},
    {"name": "Tirunelveli", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 8.7139, "longitude": 77.7567, "timezone": "Asia/Kolkata", "also_known_as": "Tinnevelly"},
    {"name": "Salem", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 11.6643, "longitude": 78.1460, "timezone": "Asia/Kolkata"},
    {"name": "Erode", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 11.3410, "longitude": 77.7172, "timezone": "Asia/Kolkata"},
    {"name": "Thanjavur", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 10.7870, "longitude": 79.1378, "timezone": "Asia/Kolkata", "also_known_as": "Tanjore"},
    {"name": "Nagapattinam", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 10.7672, "longitude": 79.8449, "timezone": "Asia/Kolkata", "also_known_as": "Negapatam"},
    {"name": "Kanniyakumari", "country": "India", "admin1": "Tamil Nadu", "continent": "Asia", "latitude": 8.0883, "longitude": 77.5385, "timezone": "Asia/Kolkata", "also_known_as": "Kanyakumari"},
    {"name": "Puducherry", "country": "India", "admin1": "Puducherry", "continent": "Asia", "latitude": 11.9416, "longitude": 79.8083, "timezone": "Asia/Kolkata", "also_known_as": "Pondicherry"},
    {"name": "Kolkata", "country": "India", "admin1": "West Bengal", "continent": "Asia", "latitude": 22.5726, "longitude": 88.3639, "timezone": "Asia/Kolkata", "also_known_as": "Calcutta"},
    {"name": "Thiruvananthapuram", "country": "India", "admin1": "Kerala", "continent": "Asia", "latitude": 8.5241, "longitude": 76.9366, "timezone": "Asia/Kolkata", "also_known_as": "Trivandrum"},
    {"name": "Kochi", "country": "India", "admin1": "Kerala", "continent": "Asia", "latitude": 9.9312, "longitude": 76.2673, "timezone": "Asia/Kolkata", "also_known_as": "Cochin"},
    {"name": "Kozhikode", "country": "India", "admin1": "Kerala", "continent": "Asia", "latitude": 11.2588, "longitude": 75.7804, "timezone": "Asia/Kolkata", "also_known_as": "Calicut"},
    {"name": "Prayagraj", "country": "India", "admin1": "Uttar Pradesh", "continent": "Asia", "latitude": 25.4358, "longitude": 81.8463, "timezone": "Asia/Kolkata", "also_known_as": "Allahabad"},
    {"name": "Gurugram", "country": "India", "admin1": "Haryana", "continent": "Asia", "latitude": 28.4595, "longitude": 77.0266, "timezone": "Asia/Kolkata", "also_known_as": "Gurgaon"},
    {"name": "Chhatrapati Sambhajinagar", "country": "India", "admin1": "Maharashtra", "continent": "Asia", "latitude": 19.8762, "longitude": 75.3433, "timezone": "Asia/Kolkata", "also_known_as": "Aurangabad"},
    {"name": "Dharashiv", "country": "India", "admin1": "Maharashtra", "continent": "Asia", "latitude": 18.1860, "longitude": 76.0419, "timezone": "Asia/Kolkata", "also_known_as": "Osmanabad"},
    {"name": "Ahilyanagar", "country": "India", "admin1": "Maharashtra", "continent": "Asia", "latitude": 19.0948, "longitude": 74.7480, "timezone": "Asia/Kolkata", "also_known_as": "Ahmednagar"},
    {"name": "Mysuru", "country": "India", "admin1": "Karnataka", "continent": "Asia", "latitude": 12.2958, "longitude": 76.6394, "timezone": "Asia/Kolkata", "also_known_as": "Mysore"},
    {"name": "Mangaluru", "country": "India", "admin1": "Karnataka", "continent": "Asia", "latitude": 12.9141, "longitude": 74.8560, "timezone": "Asia/Kolkata", "also_known_as": "Mangalore"},
    {"name": "Varanasi", "country": "India", "admin1": "Uttar Pradesh", "continent": "Asia", "latitude": 25.3176, "longitude": 82.9739, "timezone": "Asia/Kolkata", "also_known_as": "Benares"},
    {"name": "Visakhapatnam", "country": "India", "admin1": "Andhra Pradesh", "continent": "Asia", "latitude": 17.6868, "longitude": 83.2185, "timezone": "Asia/Kolkata", "also_known_as": "Vizag"},
    {"name": "Kyiv", "country": "Ukraine", "admin1": "Kyiv", "continent": "Europe", "latitude": 50.4501, "longitude": 30.5234, "timezone": "Europe/Kyiv", "also_known_as": "Kiev"},
    {"name": "Astana", "country": "Kazakhstan", "admin1": "Astana", "continent": "Asia", "latitude": 51.1694, "longitude": 71.4491, "timezone": "Asia/Almaty", "also_known_as": "Nur-Sultan"},
    {"name": "Ho Chi Minh City", "country": "Vietnam", "admin1": "Ho Chi Minh", "continent": "Asia", "latitude": 10.8231, "longitude": 106.6297, "timezone": "Asia/Ho_Chi_Minh", "also_known_as": "Saigon"},
    {"name": "Istanbul", "country": "Türkiye", "admin1": "Istanbul", "continent": "Europe", "latitude": 41.0082, "longitude": 28.9784, "timezone": "Europe/Istanbul", "also_known_as": "Constantinople"},
]

KNOWN_LOCATION_INDEX: dict[str, dict[str, Any]] = {
    c["name"].lower(): c for c in (*CURATED_CITIES, *EXTRA_LOCATIONS)
}

# Maps legacy/former place names returned by geocoders or typed by users -> official current name
UPDATED_PLACE_NAMES: dict[str, str] = {
    "madras": "Chennai",
    "bombay": "Mumbai",
    "calcutta": "Kolkata",
    "bangalore": "Bengaluru",
    "mysore": "Mysuru",
    "mangalore": "Mangaluru",
    "belgaum": "Belagavi",
    "hubli": "Hubballi",
    "bellary": "Ballari",
    "gulbarga": "Kalaburagi",
    "bijapur": "Vijayapura",
    "shimoga": "Shivamogga",
    "tumkur": "Tumakuru",
    "hospet": "Hosapete",
    "allahabad": "Prayagraj",
    "gurgaon": "Gurugram",
    "aurangabad": "Chhatrapati Sambhajinagar",
    "osmanabad": "Dharashiv",
    "ahmednagar": "Ahilyanagar",
    "trivandrum": "Thiruvananthapuram",
    "cochin": "Kochi",
    "calicut": "Kozhikode",
    "trichur": "Thrissur",
    "quilon": "Kollam",
    "alleppey": "Alappuzha",
    "pondicherry": "Puducherry",
    "tuticorin": "Thoothukudi",
    "trichy": "Tiruchirappalli",
    "trichinopoly": "Tiruchirappalli",
    "tanjore": "Thanjavur",
    "tinnevelly": "Tirunelveli",
    "negapatam": "Nagapattinam",
    "conjeevaram": "Kanchipuram",
    "kanyakumari": "Kanniyakumari",
    "baroda": "Vadodara",
    "benares": "Varanasi",
    "banaras": "Varanasi",
    "poona": "Pune",
    "vizag": "Visakhapatnam",
    "gauhati": "Guwahati",
    "simla": "Shimla",
    "cawnpore": "Kanpur",
    "jubbulpore": "Jabalpur",
    "rajahmundry": "Rajamahendravaram",
    "ootacamund": "Udhagamandalam",
    "kiev": "Kyiv",
    "peking": "Beijing",
    "canton": "Guangzhou",
    "saigon": "Ho Chi Minh City",
    "rangoon": "Yangon",
    "dacca": "Dhaka",
    "nur-sultan": "Astana",
    "nursultan": "Astana",
    "constantinople": "Istanbul",
    "leningrad": "Saint Petersburg",
}

UPDATED_COUNTRY_NAMES: dict[str, str] = {
    "turkey": "Türkiye",
    "czech republic": "Czechia",
    "swaziland": "Eswatini",
    "burma": "Myanmar",
    "holland": "Netherlands",
}

LOCATION_ALIASES: dict[str, str] = {
    "ooty": "Ooty",
    "udhagamandalam": "Ooty",
    "udhagamadalam": "Ooty",
    "udhagamadalm": "Ooty",
    "udagamandalam": "Ooty",
    "udagamadalam": "Ooty",
    "ootacamund": "Ooty",
    "ஊட்டி": "Ooty",
    "உதகமண்டலம்": "Ooty",
    "உதகை": "Ooty",
    "karur": "Karur",
    "கரூர்": "Karur",
    "chennai": "Chennai",
    "madras": "Chennai",
    "சென்னை": "Chennai",
    "coimbatore": "Coimbatore",
    "kovai": "Coimbatore",
    "கோயம்புத்தூர்": "Coimbatore",
    "கோவை": "Coimbatore",
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "பெங்களூர்": "Bengaluru",
    "kodaikanal": "Kodaikanal",
    "kodai": "Kodaikanal",
    "கொடைக்கானல்": "Kodaikanal",
    "madurai": "Madurai",
    "மதுரை": "Madurai",
    "tiruchirappalli": "Tiruchirappalli",
    "tiruchirapalli": "Tiruchirappalli",
    "trichinopoly": "Tiruchirappalli",
    "trichy": "Tiruchirappalli",
    "திருச்சி": "Tiruchirappalli",
    "thoothukudi": "Thoothukudi",
    "tuticorin": "Thoothukudi",
    "தூத்துக்குடி": "Thoothukudi",
    "tirunelveli": "Tirunelveli",
    "tinnevelly": "Tirunelveli",
    "திருநெல்வேலி": "Tirunelveli",
    "salem": "Salem",
    "சேலம்": "Salem",
    "erode": "Erode",
    "ஈரோடு": "Erode",
    "thanjavur": "Thanjavur",
    "tanjore": "Thanjavur",
    "தஞ்சாவூர்": "Thanjavur",
    "nagapattinam": "Nagapattinam",
    "negapatam": "Nagapattinam",
    "நாகப்பட்டினம்": "Nagapattinam",
    "kanniyakumari": "Kanniyakumari",
    "kanyakumari": "Kanniyakumari",
    "கன்னியாகுமரி": "Kanniyakumari",
    "puducherry": "Puducherry",
    "pondicherry": "Puducherry",
    "புதுச்சேரி": "Puducherry",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
    "கொல்கத்தா": "Kolkata",
    "thiruvananthapuram": "Thiruvananthapuram",
    "trivandrum": "Thiruvananthapuram",
    "திருவனந்தபுரம்": "Thiruvananthapuram",
    "kochi": "Kochi",
    "cochin": "Kochi",
    "கொச்சி": "Kochi",
    "kozhikode": "Kozhikode",
    "calicut": "Kozhikode",
    "prayagraj": "Prayagraj",
    "allahabad": "Prayagraj",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "chhatrapati sambhajinagar": "Chhatrapati Sambhajinagar",
    "aurangabad": "Chhatrapati Sambhajinagar",
    "dharashiv": "Dharashiv",
    "osmanabad": "Dharashiv",
    "ahilyanagar": "Ahilyanagar",
    "ahmednagar": "Ahilyanagar",
    "mysuru": "Mysuru",
    "mysore": "Mysuru",
    "mangaluru": "Mangaluru",
    "mangalore": "Mangaluru",
    "varanasi": "Varanasi",
    "benares": "Varanasi",
    "banaras": "Varanasi",
    "visakhapatnam": "Visakhapatnam",
    "vizag": "Visakhapatnam",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "மும்பை": "Mumbai",
    "new delhi": "New Delhi",
    "delhi": "New Delhi",
    "டெல்லி": "New Delhi",
    "dubai": "Dubai",
    "துபாய்": "Dubai",
    "singapore": "Singapore",
    "சிங்கப்பூர்": "Singapore",
    "tokyo": "Tokyo",
    "டோக்கியோ": "Tokyo",
    "london": "London",
    "லண்டன்": "London",
    "paris": "Paris",
    "reykjavik": "Reykjavik",
    "kyiv": "Kyiv",
    "kiev": "Kyiv",
    "astana": "Astana",
    "nur-sultan": "Astana",
    "ho chi minh city": "Ho Chi Minh City",
    "saigon": "Ho Chi Minh City",
    "istanbul": "Istanbul",
    "constantinople": "Istanbul",
    "new york": "New York",
    "nyc": "New York",
    "toronto": "Toronto",
    "sao paulo": "São Paulo",
    "são paulo": "São Paulo",
    "buenos aires": "Buenos Aires",
    "cairo": "Cairo",
    "cape town": "Cape Town",
    "sydney": "Sydney",
    "mcmurdo station": "McMurdo Station",
    "mcmurdo": "McMurdo Station",
    "antarctica": "McMurdo Station",
}


def normalize_place_names(name: str, country: str = "") -> tuple[str, str, Optional[str]]:
    """Map former/legacy city and country names to their current official names.

    Returns (updated_name, updated_country, former_or_alias_name).
    """
    raw_name = (name or "").strip()
    raw_country = (country or "").strip()
    low = raw_name.lower()

    updated_country = UPDATED_COUNTRY_NAMES.get(raw_country.lower(), raw_country)
    aka: Optional[str] = None
    updated_name = raw_name

    # Special dual-name display for Ooty / Udhagamandalam
    if low in ("ooty", "udhagamandalam", "udhagamadalam", "udhagamadalm", "udagamandalam", "udagamadalam", "ootacamund", "ஊட்டி", "உதகமண்டலம்", "உதகை"):
        return ("Ooty", updated_country or "India", "Udhagamandalam")

    if low in UPDATED_PLACE_NAMES:
        updated_name = UPDATED_PLACE_NAMES[low]
        aka = raw_name if raw_name.lower() != updated_name.lower() else None
    else:
        known = KNOWN_LOCATION_INDEX.get(low)
        if known:
            updated_name = known["name"]
            aka = known.get("also_known_as")

    return (updated_name, updated_country, aka)


def resolve_known_location(name_or_alias: str) -> Optional[dict[str, Any]]:
    """Resolve a city name, spelling variant, or Tamil alias to a known location dict."""
    key = (name_or_alias or "").strip().lower()
    if not key:
        return None
    canonical = LOCATION_ALIASES.get(key)
    if canonical and canonical.lower() in KNOWN_LOCATION_INDEX:
        return dict(KNOWN_LOCATION_INDEX[canonical.lower()])
    if key in KNOWN_LOCATION_INDEX:
        return dict(KNOWN_LOCATION_INDEX[key])
    return None


def format_freshness_label(cached: bool, age_seconds: Optional[int] = 0) -> str:
    """Human-readable data freshness label for UI and assistant responses."""
    if not cached:
        return "Live · just fetched"
    age = max(0, int(age_seconds or 0))
    if age < 60:
        return f"Cached · {age}s ago"
    mins = age // 60
    if mins < 60:
        return f"Cached · {mins}m ago"
    hours = mins // 60
    return f"Cached · {hours}h ago"


WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "sun"),
    1: ("Mainly clear", "sun"),
    2: ("Partly cloudy", "cloud-sun"),
    3: ("Overcast", "cloud"),
    45: ("Foggy", "fog"),
    48: ("Depositing rime fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Moderate drizzle", "drizzle"),
    55: ("Dense drizzle", "drizzle"),
    56: ("Light freezing drizzle", "snow"),
    57: ("Dense freezing drizzle", "snow"),
    61: ("Slight rain", "rain"),
    63: ("Moderate rain", "rain"),
    65: ("Heavy rain", "rain-heavy"),
    66: ("Light freezing rain", "snow"),
    67: ("Heavy freezing rain", "snow"),
    71: ("Slight snowfall", "snow"),
    73: ("Moderate snowfall", "snow"),
    75: ("Heavy snowfall", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Slight rain showers", "rain"),
    81: ("Moderate rain showers", "rain"),
    82: ("Violent rain showers", "rain-heavy"),
    85: ("Slight snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm w/ slight hail", "storm"),
    99: ("Thunderstorm w/ heavy hail", "storm"),
}


def describe_wmo(code: Optional[int]) -> tuple[str, str]:
    if code is None:
        return ("Unknown", "cloud")
    return WMO_CODES.get(int(code), (f"Code {code}", "cloud"))


def seed_curated_cities() -> None:
    """Seed curated global monitoring locations into SQLite."""
    for city in CURATED_CITIES:
        db.upsert_location(
            name=city["name"],
            latitude=city["latitude"],
            longitude=city["longitude"],
            country=city["country"],
            admin1=city["admin1"],
            tz=city["timezone"],
            is_curated=True,
        )


async def search_locations(query: str, count: int = 8) -> list[dict[str, Any]]:
    """Search global cities via Open-Meteo Geocoding API or direct 'lat, lon' coordinates."""
    q = query.strip()
    coords = parse_coordinates(q)
    if coords is not None:
        lat, lon = coords
        return [
            {
                "name": f"Coord ({lat:.2f}, {lon:.2f})",
                "country": "Custom Coordinates",
                "admin1": "",
                "latitude": lat,
                "longitude": lon,
                "timezone": "auto",
                "population": None,
            }
        ]
    if len(q) < 2:
        return CURATED_CITIES[:count]

    results: list[dict[str, Any]] = []
    seen_coords: set[tuple[float, float]] = set()

    # Fast exact/alias match (e.g. Ooty <-> Udhagamandalam / Udhagamadalm / ஊட்டி)
    alias_hit = resolve_known_location(q)
    if alias_hit:
        results.append({**alias_hit, "population": None})
        seen_coords.add((round(alias_hit["latitude"], 2), round(alias_hit["longitude"], 2)))
    else:
        q_low = q.lower()
        for alias, canonical in LOCATION_ALIASES.items():
            if len(q_low) >= 3 and (q_low in alias or alias.startswith(q_low)):
                hit = resolve_known_location(canonical)
                if hit:
                    ck = (round(hit["latitude"], 2), round(hit["longitude"], 2))
                    if ck not in seen_coords:
                        results.append({**hit, "population": None})
                        seen_coords.add(ck)

    try:
        params = {"name": q, "count": count, "language": "en", "format": "json"}
        async with httpx.AsyncClient(timeout=config.API_TIMEOUT_SECONDS) as client:
            resp = await client.get(GEOCODING_URL, params=params)
            resp.raise_for_status()
            data = resp.json()

        for item in data.get("results", []):
            lat = float(item["latitude"])
            lon = float(item["longitude"])
            ck = (round(lat, 2), round(lon, 2))
            if ck in seen_coords:
                continue
            seen_coords.add(ck)
            norm_name, norm_country, norm_aka = normalize_place_names(
                item.get("name", q), item.get("country", "")
            )
            results.append(
                {
                    "name": norm_name,
                    "country": norm_country,
                    "admin1": item.get("admin1", ""),
                    "also_known_as": norm_aka,
                    "latitude": lat,
                    "longitude": lon,
                    "timezone": item.get("timezone", "auto"),
                    "population": item.get("population"),
                }
            )
    except Exception:
        if not results:
            raise
    return results[:count]


async def fetch_live_weather(
    latitude: float,
    longitude: float,
    name: str = "Selected Location",
    country: str = "",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch current weather + 7-day NWP reference forecast (incl. sunrise/sunset) from Open-Meteo."""
    loc_key = db.make_location_key(latitude, longitude)
    try:
        settings = db.get_system_settings()
        ttl = int(settings.get("live_cache_ttl_seconds") or config.LIVE_CACHE_TTL_SECONDS)
    except Exception:
        ttl = config.LIVE_CACHE_TTL_SECONDS
    if not force_refresh:
        cached = db.get_cached_live(loc_key, max_age_seconds=ttl)
        if cached:
            age = int(cached.get("cache_age_seconds") or 0)
            cached["cached"] = True
            cached["cache_age_seconds"] = age
            cached["freshness_label"] = format_freshness_label(True, age)
            known = resolve_known_location(cached.get("name", name))
            if known and known.get("also_known_as") and not cached.get("also_known_as"):
                cached["also_known_as"] = known["also_known_as"]
            return cached

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current": ",".join(
            [
                "temperature_2m",
                "relative_humidity_2m",
                "apparent_temperature",
                "precipitation",
                "rain",
                "weather_code",
                "cloud_cover",
                "pressure_msl",
                "wind_speed_10m",
                "wind_direction_10m",
            ]
        ),
        "daily": ",".join(
            [
                "weather_code",
                "temperature_2m_max",
                "temperature_2m_min",
                "temperature_2m_mean",
                "precipitation_sum",
                "precipitation_probability_max",
                "wind_speed_10m_max",
                "relative_humidity_2m_mean",
                "sunrise",
                "sunset",
            ]
        ),
        "hourly": ",".join(
            [
                "temperature_2m",
                "pressure_msl",
                "precipitation_probability",
                "precipitation",
                "weather_code",
                "wind_speed_10m",
            ]
        ),
        "timezone": "auto",
        "forecast_days": 7,
    }

    last_exc: Optional[Exception] = None
    raw: Optional[dict[str, Any]] = None
    timeout_s = max(float(config.API_TIMEOUT_SECONDS), 25.0)
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.get(FORECAST_URL, params=params)
                resp.raise_for_status()
                raw = resp.json()
                break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                await asyncio.sleep(0.8)

    if raw is None:
        stale = db.get_cached_live(loc_key, max_age_seconds=7 * 86400)
        if stale:
            age = int(stale.get("cache_age_seconds") or 0)
            stale["cached"] = True
            stale["stale"] = True
            stale["cache_age_seconds"] = age
            stale["freshness_label"] = f"{format_freshness_label(True, age)} (stale fallback)"
            return stale
        raise last_exc or RuntimeError("Unable to reach Open-Meteo Forecast API.")

    cur = raw.get("current", {})
    wmo_label, wmo_icon = describe_wmo(cur.get("weather_code"))

    daily_raw = raw.get("daily", {})
    times = daily_raw.get("time", [])
    daily_forecast = []
    for i, d_str in enumerate(times):
        d_code = (daily_raw.get("weather_code") or [None])[i] if i < len(daily_raw.get("weather_code") or []) else None
        d_label, d_icon = describe_wmo(d_code)
        daily_forecast.append(
            {
                "date": d_str,
                "temp_max": _idx(daily_raw.get("temperature_2m_max"), i),
                "temp_min": _idx(daily_raw.get("temperature_2m_min"), i),
                "temp_mean": _idx(daily_raw.get("temperature_2m_mean"), i),
                "precipitation_sum": _idx(daily_raw.get("precipitation_sum"), i),
                "precipitation_probability_max": _idx(daily_raw.get("precipitation_probability_max"), i),
                "wind_speed_max": _idx(daily_raw.get("wind_speed_10m_max"), i),
                "humidity_mean": _idx(daily_raw.get("relative_humidity_2m_mean"), i),
                "sunrise": _idx(daily_raw.get("sunrise"), i),
                "sunset": _idx(daily_raw.get("sunset"), i),
                "weather_code": d_code,
                "condition": d_label,
                "icon": d_icon,
            }
        )

    hourly_raw = raw.get("hourly", {})
    all_h_times = hourly_raw.get("time", [])
    h_times = all_h_times[:24]
    hourly_24h = [
        {
            "time": t[11:16] if "T" in t else t,
            "full_time": t,
            "temperature": _idx(hourly_raw.get("temperature_2m"), i),
            "pressure": _idx(hourly_raw.get("pressure_msl"), i),
            "precip_probability": _idx(hourly_raw.get("precipitation_probability"), i),
            "precipitation": _idx(hourly_raw.get("precipitation"), i),
            "weather_code": _idx(hourly_raw.get("weather_code"), i),
            "wind_speed": _idx(hourly_raw.get("wind_speed_10m"), i),
        }
        for i, t in enumerate(h_times)
    ]

    cur_hour_prefix = (cur.get("time") or "")[:13]
    start_idx = 0
    if cur_hour_prefix:
        for i, t in enumerate(all_h_times):
            if t[:13] >= cur_hour_prefix:
                start_idx = i
                break
    hourly_upcoming = [
        {
            "time": all_h_times[i][11:16] if "T" in all_h_times[i] else all_h_times[i],
            "full_time": all_h_times[i],
            "hours_ahead": idx_rel,
            "temperature": _idx(hourly_raw.get("temperature_2m"), i),
            "pressure": _idx(hourly_raw.get("pressure_msl"), i),
            "precip_probability": _idx(hourly_raw.get("precipitation_probability"), i),
            "precipitation": _idx(hourly_raw.get("precipitation"), i),
            "weather_code": _idx(hourly_raw.get("weather_code"), i),
            "wind_speed": _idx(hourly_raw.get("wind_speed_10m"), i),
        }
        for idx_rel, i in enumerate(range(start_idx, min(start_idx + 48, len(all_h_times))))
    ]

    tz_name = raw.get("timezone", "UTC")
    today_f = daily_forecast[0] if daily_forecast else {}
    norm_name, norm_country, norm_aka = normalize_place_names(name, country)
    known = resolve_known_location(norm_name)
    canonical_name = known["name"] if known else norm_name
    canonical_country = norm_country or (known.get("country", "") if known else "")
    canonical_aka = norm_aka or (known.get("also_known_as") if known else None)
    db.upsert_location(name=canonical_name, latitude=latitude, longitude=longitude, country=canonical_country, tz=tz_name)

    payload = {
        "location_key": loc_key,
        "name": canonical_name,
        "also_known_as": canonical_aka,
        "country": canonical_country,
        "latitude": round(latitude, 4),
        "longitude": round(longitude, 4),
        "timezone": tz_name,
        "source": "Open-Meteo Forecast API (NWP Reference)",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "cached": False,
        "cache_age_seconds": 0,
        "freshness_label": format_freshness_label(False, 0),
        "current": {
            "time": cur.get("time"),
            "temperature": cur.get("temperature_2m"),
            "apparent_temperature": cur.get("apparent_temperature"),
            "temp_max": today_f.get("temp_max"),
            "temp_min": today_f.get("temp_min"),
            "sunrise": today_f.get("sunrise"),
            "sunset": today_f.get("sunset"),
            "humidity": cur.get("relative_humidity_2m"),
            "precipitation": cur.get("precipitation"),
            "rain": cur.get("rain"),
            "wind_speed": cur.get("wind_speed_10m"),
            "wind_direction": cur.get("wind_direction_10m"),
            "pressure": cur.get("pressure_msl"),
            "cloud_cover": cur.get("cloud_cover"),
            "weather_code": cur.get("weather_code"),
            "condition": wmo_label,
            "icon": wmo_icon,
        },
        "api_forecast_7d": daily_forecast,
        "hourly_24h": hourly_24h,
        "hourly_upcoming": hourly_upcoming,
    }
    db.set_cached_live(loc_key, payload)
    return payload


async def fetch_global_snapshot(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Fetch current weather conditions for all curated global cities with SQLite cache, retry & stale fallback."""
    cache_key = "__global_snapshot__"
    try:
        settings = db.get_system_settings()
        ttl = int(settings.get("live_cache_ttl_seconds") or config.LIVE_CACHE_TTL_SECONDS)
    except Exception:
        ttl = config.LIVE_CACHE_TTL_SECONDS

    if not force_refresh:
        cached = db.get_cached_live(cache_key, max_age_seconds=ttl)
        if cached and cached.get("cities"):
            return cached["cities"]

    lats = ",".join(str(c["latitude"]) for c in CURATED_CITIES)
    lons = ",".join(str(c["longitude"]) for c in CURATED_CITIES)
    params = {
        "latitude": lats,
        "longitude": lons,
        "current": "temperature_2m,relative_humidity_2m,precipitation,snowfall,weather_code,wind_speed_10m,wind_direction_10m,pressure_msl",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum",
        "timezone": "auto",
        "forecast_days": 1,
    }

    last_exc: Optional[Exception] = None
    data = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=28.0) as client:
                resp = await client.get(FORECAST_URL, params=params)
                resp.raise_for_status()
                data = resp.json()
                break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                import asyncio as _asyncio
                await _asyncio.sleep(0.8)

    if data is None:
        # Honest fallback to last saved real Open-Meteo snapshot (up to 7 days old) rather than blanking the map
        stale = db.get_cached_live(cache_key, max_age_seconds=7 * 86400)
        if stale and stale.get("cities"):
            return stale["cities"]
        raise last_exc or RuntimeError("Unable to reach Open-Meteo global snapshot API.")

    items = data if isinstance(data, list) else [data]
    results = []
    for city, raw in zip(CURATED_CITIES, items):
        cur = raw.get("current", {})
        daily = raw.get("daily", {})
        label, icon = describe_wmo(cur.get("weather_code"))
        results.append(
            {
                "name": city["name"],
                "country": city["country"],
                "admin1": city["admin1"],
                "continent": city.get("continent", "Global"),
                "also_known_as": city.get("also_known_as"),
                "latitude": city["latitude"],
                "longitude": city["longitude"],
                "timezone": raw.get("timezone", city["timezone"]),
                "temperature": cur.get("temperature_2m"),
                "temp_max": _idx(daily.get("temperature_2m_max"), 0),
                "temp_min": _idx(daily.get("temperature_2m_min"), 0),
                "humidity": cur.get("relative_humidity_2m"),
                "precipitation": cur.get("precipitation"),
                "precipitation_today": _idx(daily.get("precipitation_sum"), 0),
                "snowfall": cur.get("snowfall"),
                "snowfall_today": _idx(daily.get("snowfall_sum"), 0),
                "wind_speed": cur.get("wind_speed_10m"),
                "wind_direction": cur.get("wind_direction_10m"),
                "pressure": cur.get("pressure_msl"),
                "weather_code": cur.get("weather_code"),
                "condition": label,
                "icon": icon,
            }
        )
    try:
        db.set_cached_live(cache_key, {"cities": results, "fetched_at": datetime.now(timezone.utc).isoformat()})
    except Exception:
        pass
    return results


USGS_TSUNAMI_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson"
DEEP_OCEAN_TSUNAMI_KMH = 700.0  # Shallow-water approximation c = sqrt(g*h) at ~4 km ocean depth

COASTAL_REFERENCE_CITIES: list[dict[str, Any]] = [
    # Japan / NW Pacific
    {"name": "Nemuro", "country": "Japan", "latitude": 43.33, "longitude": 145.58},
    {"name": "Kushiro", "country": "Japan", "latitude": 42.98, "longitude": 144.38},
    {"name": "Sapporo", "country": "Japan", "latitude": 43.06, "longitude": 141.35},
    {"name": "Sendai", "country": "Japan", "latitude": 38.27, "longitude": 140.87},
    {"name": "Tokyo", "country": "Japan", "latitude": 35.68, "longitude": 139.65},
    {"name": "Osaka", "country": "Japan", "latitude": 34.69, "longitude": 135.50},
    {"name": "Naha (Okinawa)", "country": "Japan", "latitude": 26.21, "longitude": 127.68},
    # Russia / Aleutians / Alaska
    {"name": "Petropavlovsk-Kamchatsky", "country": "Russia", "latitude": 53.04, "longitude": 158.65},
    {"name": "Yuzhno-Sakhalinsk", "country": "Russia", "latitude": 46.96, "longitude": 142.74},
    {"name": "Adak", "country": "United States", "latitude": 51.88, "longitude": -176.66},
    {"name": "Unalaska (Dutch Harbor)", "country": "United States", "latitude": 53.87, "longitude": -166.54},
    {"name": "Kodiak", "country": "United States", "latitude": 57.79, "longitude": -152.41},
    {"name": "Anchorage", "country": "United States", "latitude": 61.22, "longitude": -149.90},
    # Central & East Pacific
    {"name": "Honolulu", "country": "United States", "latitude": 21.31, "longitude": -157.86},
    {"name": "Seattle", "country": "United States", "latitude": 47.61, "longitude": -122.33},
    {"name": "San Francisco", "country": "United States", "latitude": 37.77, "longitude": -122.42},
    {"name": "Los Angeles", "country": "United States", "latitude": 34.05, "longitude": -118.24},
    {"name": "Acapulco", "country": "Mexico", "latitude": 16.85, "longitude": -99.82},
    {"name": "Lima (Callao)", "country": "Peru", "latitude": -12.05, "longitude": -77.12},
    {"name": "Valparaíso", "country": "Chile", "latitude": -33.05, "longitude": -71.62},
    # SE Asia / Oceania
    {"name": "Taipei", "country": "Taiwan", "latitude": 25.03, "longitude": 121.57},
    {"name": "Manila", "country": "Philippines", "latitude": 14.60, "longitude": 120.98},
    {"name": "Davao", "country": "Philippines", "latitude": 7.19, "longitude": 125.46},
    {"name": "Jakarta", "country": "Indonesia", "latitude": -6.21, "longitude": 106.85},
    {"name": "Padang", "country": "Indonesia", "latitude": -0.95, "longitude": 100.42},
    {"name": "Banda Aceh", "country": "Indonesia", "latitude": 5.55, "longitude": 95.32},
    {"name": "Singapore", "country": "Singapore", "latitude": 1.35, "longitude": 103.82},
    {"name": "Port Moresby", "country": "Papua New Guinea", "latitude": -9.44, "longitude": 147.18},
    {"name": "Suva", "country": "Fiji", "latitude": -18.14, "longitude": 178.44},
    {"name": "Sydney", "country": "Australia", "latitude": -33.87, "longitude": 151.21},
    {"name": "Auckland", "country": "New Zealand", "latitude": -36.85, "longitude": 174.76},
    # Indian Ocean / South Asia
    {"name": "Chennai", "country": "India", "latitude": 13.08, "longitude": 80.27},
    {"name": "Nagapattinam", "country": "India", "latitude": 10.77, "longitude": 79.84},
    {"name": "Thoothukudi", "country": "India", "latitude": 8.76, "longitude": 78.13},
    {"name": "Kanniyakumari", "country": "India", "latitude": 8.09, "longitude": 77.54},
    {"name": "Kochi", "country": "India", "latitude": 9.93, "longitude": 76.27},
    {"name": "Visakhapatnam", "country": "India", "latitude": 17.69, "longitude": 83.22},
    {"name": "Port Blair", "country": "India", "latitude": 11.62, "longitude": 92.73},
    {"name": "Colombo", "country": "Sri Lanka", "latitude": 6.93, "longitude": 79.86},
    {"name": "Malé", "country": "Maldives", "latitude": 4.18, "longitude": 73.51},
    {"name": "Mumbai", "country": "India", "latitude": 19.08, "longitude": 72.88},
    {"name": "Muscat", "country": "Oman", "latitude": 23.59, "longitude": 58.38},
    # Atlantic / Mediterranean
    {"name": "Cape Town", "country": "South Africa", "latitude": -33.92, "longitude": 18.42},
    {"name": "Lisbon", "country": "Portugal", "latitude": 38.72, "longitude": -9.14},
    {"name": "Reykjavik", "country": "Iceland", "latitude": 64.15, "longitude": -21.94},
    {"name": "New York", "country": "United States", "latitude": 40.71, "longitude": -74.01},
    {"name": "São Paulo (Santos)", "country": "Brazil", "latitude": -23.96, "longitude": -46.33},
    {"name": "Athens", "country": "Greece", "latitude": 37.98, "longitude": 23.73},
]


def _haversine_km_wc(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return round(2.0 * r * math.asin(min(1.0, math.sqrt(a))), 0)


def _format_eta_minutes(minutes: int) -> str:
    if minutes < 60:
        return f"~{max(1, minutes)} min"
    hrs, rem = divmod(minutes, 60)
    return f"~{hrs}h {rem:02d}m" if rem else f"~{hrs}h"


def _attach_wave_origin_targets(entry: dict[str, Any], now_utc: Optional[datetime] = None) -> dict[str, Any]:
    """Identify nearest coastal countries/cities and estimated deep-water wave ETA from an epicenter."""
    now_dt = now_utc or datetime.now(timezone.utc)
    lat, lon = float(entry["latitude"]), float(entry["longitude"])
    ev_dt: Optional[datetime] = None
    try:
        if entry.get("time_utc"):
            ev_dt = datetime.fromisoformat(entry["time_utc"].replace("Z", "+00:00"))
    except Exception:
        ev_dt = None

    ranked = []
    for c in COASTAL_REFERENCE_CITIES:
        dist_km = _haversine_km_wc(lat, lon, c["latitude"], c["longitude"])
        if dist_km > 5500.0:
            continue
        eta_min = max(1, int(round((dist_km / DEEP_OCEAN_TSUNAMI_KMH) * 60.0)))
        status = "unknown"
        remaining_min: Optional[int] = None
        if ev_dt is not None:
            arrival_dt = ev_dt + timedelta(minutes=eta_min)
            remaining_min = int(round((arrival_dt - now_dt).total_seconds() / 60.0))
            status = "eta_upcoming" if remaining_min > 0 else "eta_passed"
        ranked.append(
            {
                "name": c["name"],
                "country": c["country"],
                "latitude": c["latitude"],
                "longitude": c["longitude"],
                "distance_km": int(dist_km),
                "eta_minutes": eta_min,
                "eta_label": _format_eta_minutes(eta_min),
                "remaining_minutes": remaining_min,
                "time_status": status,
            }
        )
    ranked.sort(key=lambda x: x["distance_km"])
    nearest = ranked[:5]
    entry["nearest_coastal_cities"] = nearest
    entry["wave_speed_note"] = "Shallow-water deep-ocean approximation (~700 km/h). Actual wave impact & arrival depend on fault geometry and bathymetry."

    if nearest:
        top_txt = ", ".join(f"{c['name']}, {c['country']} ({c['distance_km']:,} km · {c['eta_label']})" for c in nearest[:3])
        entry["alert_message"] = (
            f"Wave-generation notice: USGS M{entry.get('magnitude')} detected near {entry.get('place')} "
            f"({lat:.2f}°, {lon:.2f}°). Nearest coastal cities: {top_txt}. "
            f"Verify official coastal bulletins via NOAA, INCOIS, or local authorities."
        )
    else:
        entry["alert_message"] = (
            f"Wave-generation notice: USGS M{entry.get('magnitude')} detected near {entry.get('place')} "
            f"({lat:.2f}°, {lon:.2f}°). Verify official coastal bulletins via NOAA, INCOIS, or local authorities."
        )
    return entry


async def fetch_tsunami_seismic_feed(force_refresh: bool = False) -> dict[str, Any]:
    """Fetch real past-7-day M4.5+ global earthquakes & official USGS tsunami flags (keyless)."""
    cache_key = "__usgs_tsunami__"
    if not force_refresh:
        cached = db.get_cached_live(cache_key, max_age_seconds=600)
        if (
            cached
            and "tsunami_events" in cached
            and all("alert_message" in e and "nearest_coastal_cities" in e for e in cached["tsunami_events"])
        ):
            cached["cached"] = True
            return cached

    raw = None
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=18.0) as client:
                resp = await client.get(USGS_TSUNAMI_URL, headers={"User-Agent": "NEXUS-AI/1.0"})
                resp.raise_for_status()
                raw = resp.json()
                break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                await asyncio.sleep(0.6)

    if raw is None:
        stale = db.get_cached_live(cache_key, max_age_seconds=7 * 86400)
        if stale and "tsunami_events" in stale:
            now_dt = datetime.now(timezone.utc)
            stale["tsunami_events"] = [_attach_wave_origin_targets(dict(e), now_dt) for e in stale["tsunami_events"]]
            stale["cached"] = True
            stale["stale"] = True
            return stale
        raise last_exc or RuntimeError("Unable to reach USGS seismic/tsunami feed.")

    now_dt = datetime.now(timezone.utc)
    tsunami_events: list[dict[str, Any]] = []
    major_quakes: list[dict[str, Any]] = []
    for feat in raw.get("features", []):
        props = feat.get("properties") or {}
        coords = (feat.get("geometry") or {}).get("coordinates") or [None, None, None]
        lon, lat, depth = coords[0], coords[1], coords[2]
        if lat is None or lon is None:
            continue
        mag = props.get("mag")
        tsu_flag = int(props.get("tsunami") or 0)
        ts_ms = props.get("time")
        iso_time = (
            datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()
            if ts_ms is not None
            else ""
        )
        entry = {
            "id": feat.get("id", ""),
            "title": props.get("title", ""),
            "place": props.get("place", "Unknown location"),
            "magnitude": round(float(mag), 1) if mag is not None else None,
            "depth_km": round(float(depth), 1) if depth is not None else None,
            "latitude": round(float(lat), 4),
            "longitude": round(float(lon), 4),
            "tsunami_flag": bool(tsu_flag == 1),
            "alert_level": props.get("alert"),
            "time_utc": iso_time,
            "usgs_url": props.get("url", "https://earthquake.usgs.gov/"),
        }
        if entry["tsunami_flag"]:
            tsunami_events.append(_attach_wave_origin_targets(entry, now_dt))
        elif (entry["magnitude"] or 0) >= 5.8:
            major_quakes.append(entry)

    tsunami_events.sort(key=lambda x: x["time_utc"], reverse=True)
    major_quakes.sort(key=lambda x: x["time_utc"], reverse=True)

    payload = {
        "source": "USGS Real-Time Earthquakes GeoJSON (M4.5+ Past 7 Days)",
        "fetched_at": now_dt.isoformat(),
        "cached": False,
        "total_scanned": len(raw.get("features", [])),
        "tsunami_count": len(tsunami_events),
        "tsunami_events": tsunami_events[:15],
        "major_quakes": major_quakes[:12],
        "disclaimer": (
            "USGS tsunami flags mark past-7-day seismic events flagged for tsunami potential evaluation — "
            "NOT an official local emergency or evacuation warning. Weather ML models do NOT predict tsunamis."
        ),
        "official_sources": [
            {"name": "NOAA / NWS Tsunami Warning Centers", "url": "https://www.tsunami.gov/"},
            {"name": "INCOIS Indian Tsunami Early Warning", "url": "https://tsunami.incois.gov.in/"},
            {"name": "USGS Earthquake Hazards Program", "url": "https://earthquake.usgs.gov/earthquakes/map/"},
        ],
    }
    try:
        db.set_cached_live(cache_key, payload)
    except Exception:
        pass
    return payload


async def fetch_historical_weather(
    latitude: float,
    longitude: float,
    years: int = 4,
    name: str = "Selected Location",
) -> list[dict[str, Any]]:
    """Fetch and cache daily historical weather archive (ERA5 via Open-Meteo).

    Uses a 2-day buffer before today to match Open-Meteo Archive API lag.
    """
    loc_key = db.make_location_key(latitude, longitude)
    end_date = date.today() - timedelta(days=2)
    start_date = date(end_date.year - years, end_date.month, min(end_date.day, 28))
    start_str = start_date.isoformat()
    end_str = end_date.isoformat()

    cached_rows = db.load_historical_rows(loc_key, start_date=start_str)
    expected_days = (end_date - start_date).days
    # Reuse cached history if we already have >= 95% coverage and recent data
    if len(cached_rows) >= int(expected_days * 0.95):
        latest_obs = date.fromisoformat(cached_rows[-1]["obs_date"])
        if (end_date - latest_obs).days <= 5:
            return cached_rows

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start_str,
        "end_date": end_str,
        "daily": ",".join(
            [
                "temperature_2m_mean",
                "temperature_2m_max",
                "temperature_2m_min",
                "precipitation_sum",
                "relative_humidity_2m_mean",
                "wind_speed_10m_max",
                "pressure_msl_mean",
            ]
        ),
        "timezone": "auto",
    }

    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.get(ARCHIVE_URL, params=params)
        resp.raise_for_status()
        raw = resp.json()

    daily = raw.get("daily", {})
    times = daily.get("time", [])
    rows: list[dict[str, Any]] = []
    for i, obs_date in enumerate(times):
        t_mean = _idx(daily.get("temperature_2m_mean"), i)
        if t_mean is None:
            continue
        rows.append(
            {
                "obs_date": obs_date,
                "temp_mean": t_mean,
                "temp_max": _idx(daily.get("temperature_2m_max"), i),
                "temp_min": _idx(daily.get("temperature_2m_min"), i),
                "precipitation_sum": _idx(daily.get("precipitation_sum"), i) or 0.0,
                "humidity_mean": _idx(daily.get("relative_humidity_2m_mean"), i),
                "wind_speed_max": _idx(daily.get("wind_speed_10m_max"), i),
                "pressure_mean": _idx(daily.get("pressure_msl_mean"), i),
            }
        )

    if rows:
        db.upsert_location(name=name, latitude=latitude, longitude=longitude, tz=raw.get("timezone", "UTC"))
        db.save_historical_rows(loc_key, rows, name=name, source="Open-Meteo ERA5")
    return db.load_historical_rows(loc_key, start_date=start_str)


async def fetch_nasa_power_solar(latitude: float, longitude: float, days: int = 14) -> dict[str, Any]:
    """Retrieve recent solar irradiance & temperature reference from NASA POWER API."""
    end_dt = date.today() - timedelta(days=3)
    start_dt = end_dt - timedelta(days=max(7, min(60, days)))
    params = {
        "parameters": "ALLSKY_SFC_SW_DWN,T2M,RH2M",
        "community": "RE",
        "longitude": round(longitude, 4),
        "latitude": round(latitude, 4),
        "start": start_dt.strftime("%Y%m%d"),
        "end": end_dt.strftime("%Y%m%d"),
        "format": "JSON",
    }
    async with httpx.AsyncClient(timeout=config.API_TIMEOUT_SECONDS) as client:
        resp = await client.get(NASA_POWER_URL, params=params)
        resp.raise_for_status()
        raw = resp.json()

    param_data = raw.get("properties", {}).get("parameter", {})
    solar = param_data.get("ALLSKY_SFC_SW_DWN", {})
    t2m = param_data.get("T2M", {})
    rh2m = param_data.get("RH2M", {})
    series = []
    for k in sorted(solar.keys()):
        val = solar.get(k)
        if val is None or val <= -900:
            continue
        series.append(
            {
                "date": f"{k[:4]}-{k[4:6]}-{k[6:8]}",
                "solar_irradiance_kwh_m2": round(float(val), 2),
                "temp_c": round(float(t2m[k]), 2) if k in t2m and t2m[k] > -900 else None,
                "humidity_pct": round(float(rh2m[k]), 1) if k in rh2m and rh2m[k] > -900 else None,
            }
        )
    return {
        "source": "NASA POWER Daily Point API (RE)",
        "latitude": round(latitude, 4),
        "longitude": round(longitude, 4),
        "days": len(series),
        "series": series,
    }


async def check_source_health() -> list[dict[str, Any]]:
    """Probe external weather API status for the Admin Dashboard."""
    checks = [
        ("Open-Meteo Forecast API", FORECAST_URL, {"latitude": 51.51, "longitude": -0.13, "current": "temperature_2m"}),
        ("Open-Meteo Geocoding API", GEOCODING_URL, {"name": "London", "count": 1}),
    ]
    results = []
    async with httpx.AsyncClient(timeout=6.0) as client:
        for label, url, params in checks:
            try:
                r = await client.get(url, params=params)
                results.append({"source": label, "status": "online" if r.status_code == 200 else f"http_{r.status_code}", "configured": True})
            except Exception as exc:
                results.append({"source": label, "status": "unreachable", "detail": str(exc)[:100], "configured": True})
    results.append(
        {
            "source": "NASA POWER Climate API",
            "status": "available (keyless)",
            "configured": True,
        }
    )
    results.append(
        {
            "source": "India Meteorological Department (IMD)",
            "status": "configured" if config.IMD_API_KEY else "api_key_not_configured",
            "configured": bool(config.IMD_API_KEY),
        }
    )
    results.append(
        {
            "source": "Optional External LLM (Gemini/OpenAI)",
            "status": "configured" if config.LLM_API_KEY else "using_grounded_template_engine",
            "configured": bool(config.LLM_API_KEY),
        }
    )
    return results


def _idx(arr: Optional[list[Any]], i: int) -> Any:
    if not arr or i >= len(arr):
        return None
    return arr[i]


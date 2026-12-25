"""SQLite persistence and caching layer for NEXUS AI.

PostgreSQL-compatible relational schema storing:
- users, saved_locations, recent_searches
- locations, historical_daily, live_cache, dataset_metadata
- model_runs (per-user & global ML evaluation history)
- assistant_messages (context-aware chat history)
- error_logs (admin monitoring)
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from . import config

DB_PATH = config.DB_PATH
_DB_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    """Create database tables and apply non-destructive migrations."""
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS locations (
                    location_key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    country TEXT,
                    admin1 TEXT,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    timezone TEXT DEFAULT 'UTC',
                    is_curated INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS historical_daily (
                    location_key TEXT NOT NULL,
                    obs_date TEXT NOT NULL,
                    temp_mean REAL,
                    temp_max REAL,
                    temp_min REAL,
                    precipitation_sum REAL,
                    humidity_mean REAL,
                    wind_speed_max REAL,
                    pressure_mean REAL,
                    PRIMARY KEY (location_key, obs_date)
                );

                CREATE TABLE IF NOT EXISTS live_cache (
                    location_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dataset_metadata (
                    location_key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source TEXT NOT NULL,
                    start_date TEXT,
                    end_date TEXT,
                    row_count INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    preferred_unit TEXT NOT NULL DEFAULT 'C',
                    preferred_lang TEXT NOT NULL DEFAULT 'en-US',
                    default_city TEXT DEFAULT 'London',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS saved_locations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    country TEXT DEFAULT '',
                    admin1 TEXT DEFAULT '',
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (user_id, name, latitude, longitude),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS recent_searches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    name TEXT NOT NULL,
                    country TEXT DEFAULT '',
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    searched_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS model_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    location_key TEXT NOT NULL,
                    location_name TEXT NOT NULL,
                    target TEXT NOT NULL,
                    horizon_days INTEGER NOT NULL,
                    best_model TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    feature_importance_json TEXT NOT NULL,
                    train_rows INTEGER NOT NULL,
                    test_rows INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS assistant_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    user_id INTEGER,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    intent TEXT,
                    metadata_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS error_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    method TEXT,
                    endpoint TEXT,
                    status_code INTEGER,
                    error_message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS system_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS api_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    key_prefix TEXT NOT NULL,
                    key_hash TEXT NOT NULL UNIQUE,
                    scopes TEXT NOT NULL DEFAULT 'weather:read,forecast:read,analytics:read',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_hist_loc_date
                    ON historical_daily (location_key, obs_date);
                CREATE INDEX IF NOT EXISTS idx_model_runs_loc
                    ON model_runs (location_key, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_saved_user
                    ON saved_locations (user_id);
                CREATE INDEX IF NOT EXISTS idx_recent_user
                    ON recent_searches (user_id, searched_at DESC);
                CREATE INDEX IF NOT EXISTS idx_assistant_session
                    ON assistant_messages (session_id, id ASC);
                CREATE INDEX IF NOT EXISTS idx_api_keys_user
                    ON api_keys (user_id, created_at DESC);
                """
            )

            # Safe migrations for existing databases
            _ensure_column(conn, "model_runs", "user_id", "INTEGER")
            _ensure_column(conn, "model_runs", "val_rows", "INTEGER DEFAULT 0")
            _ensure_column(conn, "model_runs", "model_path", "TEXT DEFAULT ''")
            _ensure_column(conn, "model_runs", "forecast_json", "TEXT DEFAULT '[]'")
            _ensure_column(conn, "users", "plan_tier", "TEXT NOT NULL DEFAULT 'standard'")
            conn.commit()
        finally:
            conn.close()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_location_key(latitude: float, longitude: float) -> str:
    return f"{round(latitude, 2):.2f},{round(longitude, 2):.2f}"


# -------------------- Locations & Weather Cache --------------------

def upsert_location(
    name: str,
    latitude: float,
    longitude: float,
    country: str = "",
    admin1: str = "",
    tz: str = "UTC",
    is_curated: bool = False,
) -> str:
    key = make_location_key(latitude, longitude)
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO locations (location_key, name, country, admin1, latitude, longitude, timezone, is_curated, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(location_key) DO UPDATE SET
                    name = excluded.name,
                    country = COALESCE(NULLIF(excluded.country, ''), locations.country),
                    admin1 = COALESCE(NULLIF(excluded.admin1, ''), locations.admin1),
                    timezone = COALESCE(NULLIF(excluded.timezone, ''), locations.timezone),
                    is_curated = MAX(locations.is_curated, excluded.is_curated),
                    updated_at = excluded.updated_at
                """,
                (key, name, country, admin1, latitude, longitude, tz, int(is_curated), _now_iso()),
            )
            conn.commit()
        finally:
            conn.close()
    return key


def get_cached_live(location_key: str, max_age_seconds: int = 900) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM live_cache WHERE location_key = ?",
                (location_key,),
            ).fetchone()
        finally:
            conn.close()
    if not row:
        return None
    try:
        fetched = datetime.fromisoformat(row["fetched_at"])
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=timezone.utc)
        age = max(0, int((datetime.now(timezone.utc) - fetched).total_seconds()))
        if age <= max_age_seconds:
            payload = json.loads(row["payload_json"])
            payload["cache_age_seconds"] = age
            return payload
    except Exception:
        return None
    return None


def list_recent_live_snapshots(limit: int = 6) -> list[dict[str, Any]]:
    """Return the most recently fetched live weather snapshots from SQLite live_cache."""
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT location_key, payload_json, fetched_at FROM live_cache WHERE location_key NOT IN ('__global_snapshot__', '__usgs_tsunami__') ORDER BY fetched_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
    items: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
            fetched = datetime.fromisoformat(row["fetched_at"])
            if fetched.tzinfo is None:
                fetched = fetched.replace(tzinfo=timezone.utc)
            age = max(0, int((now - fetched).total_seconds()))
            cur = payload.get("current", {})
            items.append(
                {
                    "location_key": row["location_key"],
                    "name": payload.get("name", "Unknown"),
                    "country": payload.get("country", ""),
                    "latitude": payload.get("latitude"),
                    "longitude": payload.get("longitude"),
                    "temperature": cur.get("temperature"),
                    "humidity": cur.get("humidity"),
                    "condition": cur.get("condition", ""),
                    "observed_at": cur.get("time"),
                    "fetched_at": row["fetched_at"],
                    "age_seconds": age,
                }
            )
        except Exception:
            continue
    return items


def set_cached_live(location_key: str, payload: dict[str, Any]) -> None:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO live_cache (location_key, payload_json, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(location_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at
                """,
                (location_key, json.dumps(payload), _now_iso()),
            )
            conn.commit()
        finally:
            conn.close()


def save_historical_rows(location_key: str, rows: list[dict[str, Any]], name: str = "", source: str = "Open-Meteo ERA5") -> None:
    if not rows:
        return
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.executemany(
                """
                INSERT INTO historical_daily (
                    location_key, obs_date, temp_mean, temp_max, temp_min,
                    precipitation_sum, humidity_mean, wind_speed_max, pressure_mean
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(location_key, obs_date) DO UPDATE SET
                    temp_mean = excluded.temp_mean,
                    temp_max = excluded.temp_max,
                    temp_min = excluded.temp_min,
                    precipitation_sum = excluded.precipitation_sum,
                    humidity_mean = excluded.humidity_mean,
                    wind_speed_max = excluded.wind_speed_max,
                    pressure_mean = excluded.pressure_mean
                """,
                [
                    (
                        location_key,
                        r["obs_date"],
                        r.get("temp_mean"),
                        r.get("temp_max"),
                        r.get("temp_min"),
                        r.get("precipitation_sum"),
                        r.get("humidity_mean"),
                        r.get("wind_speed_max"),
                        r.get("pressure_mean"),
                    )
                    for r in rows
                ],
            )
            stats = conn.execute(
                "SELECT MIN(obs_date) AS s, MAX(obs_date) AS e, COUNT(*) AS c FROM historical_daily WHERE location_key = ?",
                (location_key,),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO dataset_metadata (location_key, name, source, start_date, end_date, row_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(location_key) DO UPDATE SET
                    name = COALESCE(NULLIF(excluded.name, ''), dataset_metadata.name),
                    source = excluded.source,
                    start_date = excluded.start_date,
                    end_date = excluded.end_date,
                    row_count = excluded.row_count,
                    updated_at = excluded.updated_at
                """,
                (location_key, name or location_key, source, stats["s"], stats["e"], int(stats["c"]), _now_iso()),
            )
            conn.commit()
        finally:
            conn.close()


def load_historical_rows(location_key: str, start_date: Optional[str] = None, end_date: Optional[str] = None) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            clauses = ["location_key = ?"]
            params: list[Any] = [location_key]
            if start_date:
                clauses.append("obs_date >= ?")
                params.append(start_date)
            if end_date:
                clauses.append("obs_date <= ?")
                params.append(end_date)
            sql = (
                "SELECT obs_date, temp_mean, temp_max, temp_min, "
                "precipitation_sum, humidity_mean, wind_speed_max, pressure_mean "
                f"FROM historical_daily WHERE {' AND '.join(clauses)} ORDER BY obs_date ASC"
            )
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
        finally:
            conn.close()


def list_datasets() -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT location_key, name, source, start_date, end_date, row_count, updated_at
                FROM dataset_metadata
                ORDER BY updated_at DESC
                """
            ).fetchall()
            if rows:
                return [dict(r) for r in rows]
            # Fallback backfill for pre-existing historical_daily rows
            fallback = conn.execute(
                """
                SELECT h.location_key, COALESCE(l.name, h.location_key) AS name,
                       'Open-Meteo ERA5' AS source, MIN(h.obs_date) AS start_date,
                       MAX(h.obs_date) AS end_date, COUNT(*) AS row_count, MAX(l.updated_at) AS updated_at
                FROM historical_daily h
                LEFT JOIN locations l ON l.location_key = h.location_key
                GROUP BY h.location_key
                ORDER BY row_count DESC
                """
            ).fetchall()
            return [dict(r) for r in fallback]
        finally:
            conn.close()


# -------------------- Users & Auth --------------------

def _public_user(row: sqlite3.Row | dict[str, Any] | None) -> Optional[dict[str, Any]]:
    if not row:
        return None
    d = dict(row)
    d.pop("password_hash", None)
    return d


def create_user(full_name: str, email: str, password_hash: str, role: str = "user") -> Optional[dict[str, Any]]:
    email_norm = email.strip().lower()
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (full_name.strip(), email_norm, password_hash, role, _now_iso()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _public_user(row)
        except sqlite3.IntegrityError:
            return None
        finally:
            conn.close()


def get_user_by_email(email: str, include_hash: bool = False) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
            if not row:
                return None
            return dict(row) if include_hash else _public_user(row)
        finally:
            conn.close()


def get_user_by_id(user_id: int) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


def update_user_last_login(user_id: int) -> None:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_now_iso(), user_id))
            conn.commit()
        finally:
            conn.close()


def update_user_profile(
    user_id: int,
    full_name: Optional[str] = None,
    preferred_unit: Optional[str] = None,
    preferred_lang: Optional[str] = None,
    default_city: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    fields, values = [], []
    if full_name is not None:
        fields.append("full_name = ?")
        values.append(full_name.strip())
    if preferred_unit in ("C", "F"):
        fields.append("preferred_unit = ?")
        values.append(preferred_unit)
    if preferred_lang in ("en-US", "ta-IN"):
        fields.append("preferred_lang = ?")
        values.append(preferred_lang)
    if default_city is not None:
        fields.append("default_city = ?")
        values.append(default_city.strip())
    if not fields:
        return get_user_by_id(user_id)
    values.append(user_id)
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", tuple(values))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


def list_all_users() -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, full_name, email, role, plan_tier, preferred_unit, preferred_lang,
                       default_city, is_active, created_at, last_login_at
                FROM users
                ORDER BY id ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def set_user_active(user_id: int, is_active: bool) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (int(is_active), user_id))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


# -------------------- Saved Locations & Recent Searches --------------------

def add_saved_location(
    user_id: int, name: str, country: str, admin1: str, latitude: float, longitude: float
) -> dict[str, Any]:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO saved_locations (user_id, name, country, admin1, latitude, longitude, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, name, country, admin1, round(latitude, 4), round(longitude, 4), _now_iso()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM saved_locations WHERE user_id = ? AND name = ? ORDER BY id DESC LIMIT 1",
                (user_id, name),
            ).fetchone()
            return dict(row)
        finally:
            conn.close()


def list_saved_locations(user_id: int) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM saved_locations WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def delete_saved_location(user_id: int, loc_id: int) -> bool:
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM saved_locations WHERE id = ? AND user_id = ?", (loc_id, user_id))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def record_recent_search(user_id: Optional[int], name: str, country: str, latitude: float, longitude: float) -> None:
    if user_id is None:
        return
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "DELETE FROM recent_searches WHERE user_id = ? AND name = ?",
                (user_id, name),
            )
            conn.execute(
                """
                INSERT INTO recent_searches (user_id, name, country, latitude, longitude, searched_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, name, country, round(latitude, 4), round(longitude, 4), _now_iso()),
            )
            conn.execute(
                """
                DELETE FROM recent_searches
                WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM recent_searches WHERE user_id = ? ORDER BY searched_at DESC LIMIT 12
                )
                """,
                (user_id, user_id),
            )
            conn.commit()
        finally:
            conn.close()


def list_recent_searches(user_id: int, limit: int = 8) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM recent_searches WHERE user_id = ? ORDER BY searched_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# -------------------- Model Evaluation Runs --------------------

def log_model_run(
    location_key: str,
    location_name: str,
    target: str,
    horizon_days: int,
    best_model: str,
    metrics: list[dict[str, Any]],
    feature_importance: list[dict[str, Any]],
    train_rows: int,
    test_rows: int,
    val_rows: int = 0,
    user_id: Optional[int] = None,
    model_path: str = "",
    forecast: Optional[list[dict[str, Any]]] = None,
) -> int:
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO model_runs (
                    location_key, location_name, target, horizon_days, best_model,
                    metrics_json, feature_importance_json, train_rows, val_rows,
                    test_rows, user_id, model_path, forecast_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    location_key,
                    location_name,
                    target,
                    horizon_days,
                    best_model,
                    json.dumps(metrics),
                    json.dumps(feature_importance),
                    train_rows,
                    val_rows,
                    test_rows,
                    user_id,
                    model_path,
                    json.dumps(forecast or []),
                    _now_iso(),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def get_recent_model_runs(limit: int = 12, user_id: Optional[int] = None) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, location_key, location_name, target, horizon_days, best_model,
                           metrics_json, train_rows, val_rows, test_rows, model_path, created_at
                    FROM model_runs
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, location_key, location_name, target, horizon_days, best_model,
                           metrics_json, train_rows, val_rows, test_rows, model_path, created_at
                    FROM model_runs
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["metrics"] = json.loads(d.pop("metrics_json"))
                result.append(d)
            return result
        finally:
            conn.close()


# -------------------- Assistant History & Error Logs --------------------

def save_assistant_message(
    session_id: str,
    role: str,
    content: str,
    intent: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    user_id: Optional[int] = None,
) -> int:
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO assistant_messages (session_id, user_id, role, content, intent, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, user_id, role, content, intent, json.dumps(metadata or {}), _now_iso()),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def get_assistant_history(session_id: str, limit: int = 40) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, intent, metadata_json, created_at
                FROM assistant_messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            out = []
            for r in reversed(rows):
                d = dict(r)
                d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
                out.append(d)
            return out
        finally:
            conn.close()


def clear_assistant_history(session_id: str) -> None:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM assistant_messages WHERE session_id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()


def log_error(method: str, endpoint: str, status_code: int, message: str) -> None:
    safe_msg = str(message)[:500]
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO error_logs (method, endpoint, status_code, error_message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (method, endpoint, int(status_code), safe_msg, _now_iso()),
            )
            conn.execute(
                "DELETE FROM error_logs WHERE id NOT IN (SELECT id FROM error_logs ORDER BY id DESC LIMIT 200)"
            )
            conn.commit()
        finally:
            conn.close()


def get_error_logs(limit: int = 30) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM error_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_db_stats() -> dict[str, int]:
    with _DB_LOCK:
        conn = _connect()
        try:
            return {
                "locations": int(conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0]),
                "historical_observations": int(conn.execute("SELECT COUNT(*) FROM historical_daily").fetchone()[0]),
                "model_runs": int(conn.execute("SELECT COUNT(*) FROM model_runs").fetchone()[0]),
                "live_cached_cities": int(conn.execute("SELECT COUNT(*) FROM live_cache").fetchone()[0]),
                "users": int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]),
                "assistant_messages": int(conn.execute("SELECT COUNT(*) FROM assistant_messages").fetchone()[0]),
                "error_logs": int(conn.execute("SELECT COUNT(*) FROM error_logs").fetchone()[0]),
            }
        finally:
            conn.close()


# -------------------- System Settings & Activity (Admin) --------------------

DEFAULT_SETTINGS: dict[str, Any] = {
    "live_cache_ttl_seconds": 900,
    "default_archive_years": 4,
    "default_forecast_horizon": 7,
    "enabled_sources": {
        "open_meteo_forecast": True,
        "open_meteo_era5": True,
        "nasa_power": True,
        "imd_official_alerts": False,
    },
    "assistant_voice_default_lang": "en-US",
    "banner_notice": "",
}


def get_system_settings() -> dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute("SELECT key, value_json FROM system_settings").fetchall()
            for r in rows:
                try:
                    merged[r["key"]] = json.loads(r["value_json"])
                except Exception:
                    pass
        finally:
            conn.close()
    return merged


def update_system_settings(updates: dict[str, Any]) -> dict[str, Any]:
    allowed = set(DEFAULT_SETTINGS.keys())
    now = _now_iso()
    with _DB_LOCK:
        conn = _connect()
        try:
            for k, v in updates.items():
                if k not in allowed:
                    continue
                conn.execute(
                    """
                    INSERT INTO system_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (k, json.dumps(v), now),
                )
            conn.commit()
        finally:
            conn.close()
    return get_system_settings()


def get_system_activity(limit: int = 20) -> dict[str, Any]:
    """Return real active user count, recent logins, prediction activity, and chat volume."""
    with _DB_LOCK:
        conn = _connect()
        try:
            active_users = int(conn.execute("SELECT COUNT(*) FROM users WHERE is_active = 1").fetchone()[0])
            total_users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
            recent_logins = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT full_name, email, role, last_login_at
                    FROM users
                    WHERE last_login_at IS NOT NULL
                    ORDER BY last_login_at DESC
                    LIMIT 8
                    """
                ).fetchall()
            ]
            recent_predictions = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT location_name, target, best_model, horizon_days, created_at
                    FROM model_runs
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            ]
            recent_queries = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT role, intent, content, created_at
                    FROM assistant_messages
                    WHERE role = 'user'
                    ORDER BY id DESC
                    LIMIT 10
                    """
                ).fetchall()
            ]
            return {
                "active_users": active_users,
                "total_users": total_users,
                "recent_logins": recent_logins,
                "recent_predictions": recent_predictions,
                "recent_queries": recent_queries,
            }
        finally:
            conn.close()


# -------------------- Plan Tiers & Enterprise API Keys --------------------

VALID_TIERS = ("standard", "professional", "enterprise")


def update_user_plan_tier(user_id: int, plan_tier: str) -> Optional[dict[str, Any]]:
    tier = plan_tier.strip().lower()
    if tier not in VALID_TIERS:
        return None
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("UPDATE users SET plan_tier = ? WHERE id = ?", (tier, user_id))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


def create_api_key(
    user_id: int,
    name: str,
    key_prefix: str,
    key_hash: str,
    scopes: str = "weather:read,forecast:read,analytics:read",
) -> dict[str, Any]:
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO api_keys (user_id, name, key_prefix, key_hash, scopes, is_active, request_count, created_at)
                VALUES (?, ?, ?, ?, ?, 1, 0, ?)
                """,
                (user_id, name.strip(), key_prefix, key_hash, scopes, _now_iso()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, user_id, name, key_prefix, scopes, is_active, request_count, created_at, last_used_at FROM api_keys WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)
        finally:
            conn.close()


def list_api_keys(user_id: int) -> list[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, user_id, name, key_prefix, scopes, is_active, request_count, created_at, last_used_at
                FROM api_keys
                WHERE user_id = ?
                ORDER BY id DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def revoke_api_key(user_id: int, key_id: int) -> bool:
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE api_keys SET is_active = 0 WHERE id = ? AND user_id = ?",
                (key_id, user_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def verify_and_record_api_key(key_hash: str) -> Optional[dict[str, Any]]:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                """
                SELECT k.id, k.user_id, k.name, k.scopes, k.is_active, u.email, u.plan_tier, u.role, u.is_active AS user_active
                FROM api_keys k
                JOIN users u ON u.id = k.user_id
                WHERE k.key_hash = ?
                """,
                (key_hash,),
            ).fetchone()
            if not row or not row["is_active"] or not row["user_active"]:
                return None
            if row["plan_tier"] != "enterprise" and row["role"] != "admin":
                return None
            conn.execute(
                "UPDATE api_keys SET request_count = request_count + 1, last_used_at = ? WHERE id = ?",
                (_now_iso(), row["id"]),
            )
            conn.commit()
            return dict(row)
        finally:
            conn.close()


def get_developer_metrics(user_id: int) -> dict[str, Any]:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total_keys,
                       SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS active_keys,
                       COALESCE(SUM(request_count), 0) AS total_requests
                FROM api_keys
                WHERE user_id = ?
                """,
                (user_id,),
            ).fetchone()
            return {
                "total_keys": int(row["total_keys"] or 0),
                "active_keys": int(row["active_keys"] or 0),
                "total_requests": int(row["total_requests"] or 0),
                "rate_limit_rpm": 120,
            }
        finally:
            conn.close()

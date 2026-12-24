"""Environment-based configuration for NEXUS AI."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
TRAINED_MODELS_DIR = BASE_DIR / "trained_models"
FRONTEND_DIR = BASE_DIR / "frontend"

# Database path (SQLite default; DATABASE_URL exposed for PostgreSQL deployment)
DATABASE_URL = os.getenv("DATABASE_URL", "")
DB_PATH = Path(os.getenv("NEXUS_DB_PATH", str(DATA_DIR / "nexus_ai.db")))

# Security / Auth settings
# Uses environment secret when provided; falls back to an ephemeral runtime secret
# (with persistence in data/.secret_key for dev restarts so tokens survive reloads).
_SECRET_FILE = DATA_DIR / ".secret_key"


def _load_or_create_secret() -> str:
    env_secret = os.getenv("NEXUS_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if _SECRET_FILE.is_file():
        saved = _SECRET_FILE.read_text(encoding="utf-8").strip()
        if len(saved) >= 32:
            return saved
    generated = secrets.token_urlsafe(48)
    _SECRET_FILE.write_text(generated, encoding="utf-8")
    try:
        os.chmod(_SECRET_FILE, 0o600)
    except OSError:
        pass
    return generated


SECRET_KEY = _load_or_create_secret()
TOKEN_EXPIRE_HOURS = int(os.getenv("NEXUS_TOKEN_EXPIRE_HOURS", "24"))

# Seeded local administrator account (override via .env in any shared deployment)
ADMIN_EMAIL = os.getenv("NEXUS_ADMIN_EMAIL", "admin@nexus-ai.local").strip().lower()
ADMIN_PASSWORD = os.getenv("NEXUS_ADMIN_PASSWORD", "NexusAdmin@2026")
ADMIN_NAME = os.getenv("NEXUS_ADMIN_NAME", "NEXUS Administrator")

# Seeded demo user account for quick hackathon walkthroughs
DEMO_USER_EMAIL = os.getenv("NEXUS_DEMO_EMAIL", "demo@nexus-ai.local").strip().lower()
DEMO_USER_PASSWORD = os.getenv("NEXUS_DEMO_PASSWORD", "NexusDemo@2026")
DEMO_USER_NAME = os.getenv("NEXUS_DEMO_NAME", "OpenVerse Demo User")

# API timeouts & cache TTLs
API_TIMEOUT_SECONDS = float(os.getenv("NEXUS_API_TIMEOUT", "18.0"))
LIVE_CACHE_TTL_SECONDS = int(os.getenv("NEXUS_LIVE_CACHE_TTL", "900"))

# Optional external keys (never hardcoded)
IMD_API_KEY = os.getenv("IMD_API_KEY", "").strip()
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()
LLM_API_KEY = os.getenv("GEMINI_API_KEY", os.getenv("OPENAI_API_KEY", "")).strip()

CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("NEXUS_CORS_ORIGINS", "*").split(",")
    if origin.strip()
]

# Ensure runtime directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
TRAINED_MODELS_DIR.mkdir(parents=True, exist_ok=True)

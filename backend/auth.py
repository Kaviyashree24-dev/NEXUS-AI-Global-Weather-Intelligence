"""Secure authentication & authorization utilities for NEXUS AI.

Uses Python standard library `hashlib.scrypt` with per-user random salts for
password hashing (never stores plaintext passwords) and HMAC-SHA256 signed
expiring tokens verified with constant-time comparison.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Optional

from fastapi import Depends, HTTPException, Request, status

from . import config, database as db


def hash_password(password: str) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode('ascii')}${base64.b64encode(dk).decode('ascii')}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_access_token(user_id: int, email: str, role: str) -> tuple[str, int]:
    """Create an HMAC-SHA256 signed expiring token. Returns (token, exp_ts)."""
    exp = int(time.time()) + config.TOKEN_EXPIRE_HOURS * 3600
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": int(time.time()),
        "exp": exp,
    }
    header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "NXT"}).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(config.SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}", exp


def decode_access_token(token: str) -> Optional[dict[str, Any]]:
    """Verify signature and expiration; return payload dict or None."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(config.SECRET_KEY.encode("utf-8"), signing_input, hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _extract_bearer(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = request.cookies.get("nexus_token")
    if cookie_token:
        return cookie_token.strip()
    return None


def get_optional_user(request: Request) -> Optional[dict[str, Any]]:
    """Return the authenticated user dict if a valid token is present, else None."""
    token = _extract_bearer(request)
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    user = db.get_user_by_id(int(payload["sub"]))
    if not user or not user.get("is_active", 1):
        return None
    return user


def get_current_user(request: Request) -> dict[str, Any]:
    """FastAPI dependency requiring an authenticated user."""
    user = get_optional_user(request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """FastAPI dependency requiring administrator role."""
    if user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required for this operation.",
        )
    return user


def require_enterprise(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """FastAPI dependency requiring Enterprise plan tier or Admin role."""
    if user.get("role") == "admin" or user.get("plan_tier") == "enterprise":
        return user
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Enterprise tier required to access the API Developer Hub.",
    )


def generate_api_key() -> tuple[str, str, str]:
    """Generate a cryptographically random API key. Returns (raw_key, prefix, sha256_hash)."""
    raw = f"nx_live_{secrets.token_urlsafe(24)}"
    prefix = raw[:14] + "…"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, prefix, digest


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def seed_default_accounts() -> None:
    """Create initial admin (enterprise) and demo user (professional) accounts if missing."""
    adm = db.get_user_by_email(config.ADMIN_EMAIL)
    if not adm:
        adm = db.create_user(
            full_name=config.ADMIN_NAME,
            email=config.ADMIN_EMAIL,
            password_hash=hash_password(config.ADMIN_PASSWORD),
            role="admin",
        )
    if adm and adm.get("plan_tier") != "enterprise":
        db.update_user_plan_tier(adm["id"], "enterprise")

    demo = db.get_user_by_email(config.DEMO_USER_EMAIL)
    if not demo:
        demo = db.create_user(
            full_name=config.DEMO_USER_NAME,
            email=config.DEMO_USER_EMAIL,
            password_hash=hash_password(config.DEMO_USER_PASSWORD),
            role="user",
        )
        if demo:
            db.add_saved_location(demo["id"], "London", "United Kingdom", "England", 51.5074, -0.1278)
            db.add_saved_location(demo["id"], "Tokyo", "Japan", "Tokyo", 35.6762, 139.6503)
    if demo and demo.get("plan_tier") == "standard":
        db.update_user_plan_tier(demo["id"], "professional")


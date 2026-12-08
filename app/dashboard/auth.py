"""Single admin login for the web portal; the on-screen kiosk (localhost) is trusted."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time

from fastapi import HTTPException, Request

from .config import DATA_DIR

AUTH_FILE = DATA_DIR / "auth.json"
COOKIE = "dashboard_session"
SESSION_SECONDS = 7 * 24 * 3600


def _load() -> dict:
    try:
        return json.loads(AUTH_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUTH_FILE.write_text(json.dumps(d))
    os.chmod(AUTH_FILE, 0o600)


def _secret() -> bytes:
    d = _load()
    if "secret" not in d:
        d["secret"] = secrets.token_hex(32)
        _save(d)
    return d["secret"].encode()


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()


def has_password() -> bool:
    if "hash" not in _load() and os.environ.get("ADMIN_PASSWORD"):
        set_password(os.environ["ADMIN_PASSWORD"])
    return "hash" in _load()


def set_password(password: str) -> None:
    if len(password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters")
    d = _load()
    d["salt"] = secrets.token_hex(16)
    d["hash"] = _hash(password, d["salt"])
    _save(d)
    _secret()


def check_password(password: str) -> bool:
    d = _load()
    return "hash" in d and hmac.compare_digest(d["hash"], _hash(password, d["salt"]))


def make_session() -> str:
    exp = str(int(time.time()) + SESSION_SECONDS)
    sig = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_session(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    good = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good) and exp.isdigit() and int(exp) > time.time()


def is_kiosk(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1")


def require_admin(request: Request) -> None:
    if not valid_session(request.cookies.get(COOKIE)):
        raise HTTPException(401, "Login required")


def require_kiosk_or_admin(request: Request) -> None:
    if is_kiosk(request) or valid_session(request.cookies.get(COOKIE)):
        return
    raise HTTPException(403, "Only the panel itself or a logged-in admin can do this")


def is_kiosk_ws(ws) -> bool:
    host = ws.client.host if ws.client else ""
    return host in ("127.0.0.1", "::1")

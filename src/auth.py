import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from http.cookies import SimpleCookie
from pathlib import Path

from src.config import DATA_DIR

SESSION_COOKIE_NAME = "climate_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600


def _users_file(data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir or DATA_DIR) / "metadata"
    base.mkdir(parents=True, exist_ok=True)
    return base / "users.json"


def _secret_key(data_dir: Path | str | None = None) -> bytes:
    env_secret = os.getenv("APP_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    secret_path = Path(data_dir or DATA_DIR) / "metadata" / ".session_secret"
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    if secret_path.exists():
        return secret_path.read_text(encoding="utf-8").strip().encode("utf-8")
    generated = secrets.token_hex(32)
    secret_path.write_text(generated, encoding="utf-8")
    return generated.encode("utf-8")


def _hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_hex.encode("utf-8"),
        120_000,
    ).hex()
    return salt_hex, digest


def _load_users(data_dir: Path | str | None = None) -> dict:
    path = _users_file(data_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _save_users(users: dict, data_dir: Path | str | None = None) -> None:
    path = _users_file(data_dir)
    path.write_text(json.dumps(users, indent=2), encoding="utf-8")


def register_user(username: str, password: str, data_dir: Path | str | None = None) -> tuple[bool, str]:
    """Create a new user account with salted PBKDF2 password hash."""
    clean_user = (username or "").strip()
    if len(clean_user) < 3 or len(clean_user) > 40:
        return False, "Username must be between 3 and 40 characters."
    if not all(ch.isalnum() or ch in ("_", "-", ".", "@") for ch in clean_user):
        return False, "Username may only contain letters, numbers, and _ - . @."
    if len(password or "") < 4:
        return False, "Password must be at least 4 characters."

    users = _load_users(data_dir)
    key = clean_user.lower()
    if key in users:
        return False, "Username already exists. Please sign in instead."

    salt, digest = _hash_password(password)
    users[key] = {
        "username": clean_user,
        "salt": salt,
        "password_hash": digest,
        "created_at": int(time.time()),
    }
    _save_users(users, data_dir)
    return True, clean_user


def authenticate_user(username: str, password: str, data_dir: Path | str | None = None) -> str | None:
    """Verify username and password; return canonical username or None."""
    clean_user = (username or "").strip().lower()
    if not clean_user or not password:
        return None
    users = _load_users(data_dir)
    record = users.get(clean_user)
    if not record:
        return None
    _, candidate_hash = _hash_password(password, salt=record.get("salt", ""))
    if hmac.compare_digest(candidate_hash, record.get("password_hash", "")):
        return record.get("username", clean_user)
    return None


def create_session_token(username: str, data_dir: Path | str | None = None) -> str:
    """Create an HMAC-signed session token for the authenticated user."""
    payload = json.dumps({"u": username, "exp": int(time.time()) + SESSION_TTL_SECONDS}).encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).decode("ascii")
    sig = hmac.new(_secret_key(data_dir), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str, data_dir: Path | str | None = None) -> str | None:
    """Verify session token signature and expiry; return username or None."""
    if not token or "." not in token:
        return None
    b64, sig = token.split(".", 1)
    expected = hmac.new(_secret_key(data_dir), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return str(data.get("u") or "") or None
    except Exception:
        return None


def get_current_user(headers, data_dir: Path | str | None = None) -> str | None:
    """Extract and verify the logged-in username from HTTP request headers."""
    raw_cookie = headers.get("Cookie", "") if headers else ""
    if not raw_cookie:
        return None
    cookie = SimpleCookie()
    cookie.load(raw_cookie)
    morsel = cookie.get(SESSION_COOKIE_NAME)
    if not morsel:
        return None
    return verify_session_token(morsel.value, data_dir=data_dir)


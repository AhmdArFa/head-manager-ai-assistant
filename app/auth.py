"""Username/password login with server-side sessions, in front of the same RBAC roles.

Passwords are stored as PBKDF2-HMAC-SHA256 hashes (salted, 200k iterations,
constant-time comparison) - never in plain text. A successful login creates a
bearer token in a sessions table; every request resolves the token back to
the user and their role. API keys keep working as a fallback for the demo,
but the primary flow is real auth.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

PBKDF2_ITERATIONS = 200_000
SESSION_TTL_HOURS = 12


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS).hex()


class UserStore:
    """SQLite-backed users + sessions. A password is never stored or logged."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    role TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT ''
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    username TEXT NOT NULL REFERENCES users(username),
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict:
        return {
            "username": row["username"],
            "role": row["role"],
            "display_name": row["display_name"],
        }

    def has_users(self) -> bool:
        with self._lock, self._connect() as conn:
            return bool(conn.execute("SELECT 1 FROM users LIMIT 1").fetchone())

    def create_user(self, username: str, password: str, role: str, display_name: str = "") -> dict:
        username = username.strip()
        if not username or not password:
            raise ValueError("username and password are required")
        salt = secrets.token_bytes(16)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, salt, role, display_name) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash, "
                "salt=excluded.salt, role=excluded.role, display_name=excluded.display_name",
                (username, _hash_password(password, salt), salt.hex(), role, display_name),
            )
        return {"username": username, "role": role, "display_name": display_name}

    def verify(self, username: str, password: str) -> dict | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
        if row is None:
            return None
        candidate = _hash_password(password, bytes.fromhex(row["salt"]))
        if not hmac.compare_digest(candidate, row["password_hash"]):
            return None
        return self._row_to_user(row)

    def create_session(self, username: str) -> dict:
        now = datetime.now(timezone.utc)
        session = {
            "token": secrets.token_urlsafe(32),
            "username": username,
            "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(hours=SESSION_TTL_HOURS)).isoformat(timespec="seconds"),
        }
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (session["created_at"],))
            conn.execute(
                "INSERT INTO sessions (token, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (session["token"], session["username"], session["created_at"], session["expires_at"]),
            )
        return session

    def resolve_session(self, token: str) -> dict | None:
        if not token:
            return None
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT u.username, u.role, u.display_name FROM sessions s "
                "JOIN users u ON u.username = s.username WHERE s.token = ? AND s.expires_at >= ?",
                (token, now),
            ).fetchone()
        return self._row_to_user(row) if row else None

    def end_session(self, token: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


# Demo logins for the published demo instance (module-level app only, never in
# tests). Same password for all four; the point is showing the login flow and
# the per-role panels, not protecting synthetic data.
DEMO_USERS = (
    ("exec", "executive", "المدير التنفيذي"),
    ("hr", "hr", "مدير الموارد البشرية"),
    ("finance", "finance", "مدير المالية"),
    ("affairs", "employee_affairs", "مدير شؤون الموظفين"),
)
DEMO_PASSWORD = "demo1234"


def seed_demo_users(store: UserStore) -> None:
    for username, role, display_name in DEMO_USERS:
        store.create_user(username, DEMO_PASSWORD, role, display_name)

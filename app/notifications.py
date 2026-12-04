"""In-app notification center with a stubbed email channel.

A notification is a real stored record aimed at a role (every logged-in user of
that role sees it) or at one actor (a session/user id). Read state is tracked
per actor, so a role-wide notification stays unread for the people who have
not opened it yet.

Email is behind the EmailNotifier interface: the demo has no SMTP credentials,
so the default StubEmailNotifier records what would have been sent in an
outbox list. Swap in an SMTP implementation and the rest of the flow is
unchanged. The in-app path is fully real either way.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EmailNotifier:
    """Interface for the email channel. send() returns True when accepted."""

    def send(self, to: str, subject: str, body: str) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass
class StubEmailNotifier(EmailNotifier):
    """Demo email channel: records outgoing mail instead of sending it."""

    outbox: list[dict] = field(default_factory=list)

    def send(self, to: str, subject: str, body: str) -> bool:
        self.outbox.append({"to": to, "subject": subject, "body": body, "at": _now()})
        return True


@dataclass
class Notification:
    id: str
    created_at: str
    kind: str
    title: str
    body: str
    audience_role: str | None = None
    audience_actor: str | None = None
    ref: str | None = None
    read: bool = False


class NotificationStore:
    """SQLite-backed notifications with per-actor read receipts."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    audience_role TEXT,
                    audience_actor TEXT,
                    ref TEXT
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS notification_reads (
                    notification_id TEXT NOT NULL REFERENCES notifications(id),
                    actor TEXT NOT NULL,
                    read_at TEXT NOT NULL,
                    PRIMARY KEY (notification_id, actor)
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def add(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        audience_role: str | None = None,
        audience_actor: str | None = None,
        ref: str | None = None,
    ) -> Notification:
        if not audience_role and not audience_actor:
            raise ValueError("a notification needs an audience_role or an audience_actor")
        notification = Notification(
            id=f"NTF-{uuid4().hex[:8]}",
            created_at=_now(),
            kind=kind,
            title=title,
            body=body,
            audience_role=audience_role,
            audience_actor=audience_actor,
            ref=ref,
        )
        with self._lock, self._connect() as conn:
            if ref:
                # Idempotent on (kind, ref, audience): firing the same alert or
                # schedule twice in one day must not spam the center.
                existing = conn.execute(
                    "SELECT id FROM notifications WHERE kind = ? AND ref = ? "
                    "AND COALESCE(audience_role, '') = COALESCE(?, '') "
                    "AND COALESCE(audience_actor, '') = COALESCE(?, '')",
                    (kind, ref, audience_role, audience_actor),
                ).fetchone()
                if existing:
                    row = conn.execute("SELECT * FROM notifications WHERE id = ?", (existing["id"],)).fetchone()
                    return self._to_notification(row)
            conn.execute(
                "INSERT INTO notifications (id, created_at, kind, title, body, audience_role, audience_actor, ref) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (notification.id, notification.created_at, notification.kind, notification.title,
                 notification.body, audience_role, audience_actor, ref),
            )
        return notification

    @staticmethod
    def _to_notification(row: sqlite3.Row, read: bool = False) -> Notification:
        return Notification(
            id=row["id"], created_at=row["created_at"], kind=row["kind"], title=row["title"],
            body=row["body"], audience_role=row["audience_role"], audience_actor=row["audience_actor"],
            ref=row["ref"], read=read,
        )

    def list_for(self, *, role: str, actor: str, limit: int = 50) -> list[Notification]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT n.*, r.read_at AS read_at FROM notifications n "
                "LEFT JOIN notification_reads r ON r.notification_id = n.id AND r.actor = ? "
                "WHERE n.audience_actor = ? OR n.audience_role = ? "
                "ORDER BY n.created_at DESC LIMIT ?",
                (actor, actor, role, max(1, min(limit, 200))),
            ).fetchall()
        return [self._to_notification(row, read=row["read_at"] is not None) for row in rows]

    def unread_count(self, *, role: str, actor: str) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM notifications n "
                "LEFT JOIN notification_reads r ON r.notification_id = n.id AND r.actor = ? "
                "WHERE (n.audience_actor = ? OR n.audience_role = ?) AND r.read_at IS NULL",
                (actor, actor, role),
            ).fetchone()
        return int(row["n"])

    def mark_read(self, notification_id: str, actor: str, *, role: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT audience_role, audience_actor FROM notifications WHERE id = ?", (notification_id,)
            ).fetchone()
            if row is None:
                return False
            if row["audience_actor"] != actor and row["audience_role"] != role:
                return False
            conn.execute(
                "INSERT OR IGNORE INTO notification_reads (notification_id, actor, read_at) VALUES (?, ?, ?)",
                (notification_id, actor, _now()),
            )
        return True

    def mark_all_read(self, *, role: str, actor: str) -> int:
        now = _now()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT n.id FROM notifications n "
                "LEFT JOIN notification_reads r ON r.notification_id = n.id AND r.actor = ? "
                "WHERE (n.audience_actor = ? OR n.audience_role = ?) AND r.read_at IS NULL",
                (actor, actor, role),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "INSERT OR IGNORE INTO notification_reads (notification_id, actor, read_at) VALUES (?, ?, ?)",
                    (row["id"], actor, now),
                )
        return len(rows)


class NotificationCenter:
    """One entry point: store the notification, then try the email channel."""

    def __init__(self, store: NotificationStore, email: EmailNotifier | None = None):
        self.store = store
        self.email = email or StubEmailNotifier()

    def notify(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        audience_role: str | None = None,
        audience_actor: str | None = None,
        ref: str | None = None,
        email_to: str | None = None,
    ) -> Notification:
        notification = self.store.add(
            kind=kind, title=title, body=body,
            audience_role=audience_role, audience_actor=audience_actor, ref=ref,
        )
        if email_to:
            self.email.send(email_to, title, body)
        return notification

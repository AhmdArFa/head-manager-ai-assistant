"""Scheduled reports: "ابعتلي تقرير المالية كل جمعة" becomes a stored schedule.

The natural-language part is a small deterministic parser (Arabic + English
cadence terms); the report part is whatever is left, and it must resolve to a
sector the report agent understands, exactly like a chat report request. When
a schedule comes due, the report agent builds the report under the schedule
owner's role - same role-scoped read-only queries as a live request - the
result is stored for later retrieval, and the owner gets a notification.

Firing is evaluated lazily on the schedules/notifications endpoints (so tests
are deterministic) and by a background thread in the live app.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from app.agents.report_agent import ReportAgent
from app.notifications import NotificationCenter
from app.rbac import Role

RUN_HOUR_UTC = 9  # reports land at 09:00 UTC (~ morning in Cairo)

# Python weekday(): Monday=0 .. Sunday=6
WEEKDAYS: dict[str, int] = {
    "الاثنين": 0, "الاتنين": 0, "اثنين": 0, "اتنين": 0, "monday": 0,
    "الثلاثاء": 1, "ثلاثاء": 1, "تلات": 1, "tuesday": 1,
    "الأربعاء": 2, "الاربعاء": 2, "اربعاء": 2, "اربع": 2, "wednesday": 2,
    "الخميس": 3, "خميس": 3, "thursday": 3,
    "الجمعة": 4, "جمعة": 4, "جمعه": 4, "friday": 4,
    "السبت": 5, "saturday": 5,
    "الأحد": 6, "الاحد": 6, "احد": 6, "حد": 6, "sunday": 6,
}

DAILY_TERMS = ("كل يوم", "يوميا", "يومياً", "كل يوم الصبح", "every day", "daily")
WEEKLY_TERMS = ("كل أسبوع", "كل اسبوع", "أسبوعيا", "اسبوعياً", "every week", "weekly")
MONTHLY_TERMS = ("كل شهر", "شهريا", "شهرياً", "every month", "monthly")
SCHEDULE_HINT_TERMS = ("كل ", "every ", "يوميا", "أسبوعيا", "اسبوعيا", "شهريا", "daily", "weekly", "monthly")

CADENCE_LABELS = {
    "daily": "كل يوم",
    "weekly": "كل أسبوع",
    "monthly": "كل شهر",
}


@dataclass(frozen=True)
class Cadence:
    kind: str  # daily | weekly | monthly
    weekday: int | None = None  # for weekly
    month_day: int | None = None  # for monthly


def looks_like_schedule_request(text: str) -> bool:
    lowered = text.casefold()
    return any(term in lowered for term in SCHEDULE_HINT_TERMS)


def parse_cadence(text: str) -> tuple[Cadence, str] | None:
    """Extract the cadence and return (cadence, remaining question), or None."""
    lowered = text.casefold()

    for term, weekday in sorted(WEEKDAYS.items(), key=lambda kv: -len(kv[0])):
        # "كل جمعة" / "كل يوم جمعة" / "every friday" / bare "friday" with weekly hint
        for pattern in (f"كل يوم {term}", f"كل {term}", f"every {term}"):
            if pattern in lowered:
                question = _remove_once(text, pattern)
                return Cadence("weekly", weekday=weekday), question

    for term in DAILY_TERMS:
        if term in lowered:
            return Cadence("daily"), _remove_once(text, term)
    for term in WEEKLY_TERMS:
        if term in lowered:
            weekday = next((wd for name, wd in WEEKDAYS.items() if name in lowered), None)
            question = _remove_once(text, term)
            if weekday is not None:
                name = next(n for n, wd in WEEKDAYS.items() if wd == weekday and n in question.casefold())
                question = _remove_once(question, name)
            return Cadence("weekly", weekday=weekday), question
    for term in MONTHLY_TERMS:
        if term in lowered:
            return Cadence("monthly", month_day=1), _remove_once(text, term)
    return None


def _remove_once(text: str, phrase: str) -> str:
    match = re.search(re.escape(phrase), text, flags=re.IGNORECASE)
    if not match:
        return text
    return (text[: match.start()] + " " + text[match.end():]).strip(" ،,") or text


def next_run(cadence: Cadence, after: datetime | None = None) -> datetime:
    """The next 09:00 UTC the cadence fires at, strictly after `after` (default: now)."""
    after = after or datetime.now(timezone.utc)
    candidate = after.replace(hour=RUN_HOUR_UTC, minute=0, second=0, microsecond=0)
    if cadence.kind == "daily":
        if candidate <= after:
            candidate += timedelta(days=1)
        return candidate
    if cadence.kind == "weekly":
        weekday = cadence.weekday if cadence.weekday is not None else after.weekday()
        days_ahead = (weekday - after.weekday()) % 7
        candidate = candidate + timedelta(days=days_ahead)
        if candidate <= after:
            candidate += timedelta(days=7)
        return candidate
    # monthly on month_day (default: 1st)
    day = cadence.month_day or 1
    year, month = after.year, after.month
    while True:
        try:
            candidate = after.replace(year=year, month=month, day=day, hour=RUN_HOUR_UTC,
                                      minute=0, second=0, microsecond=0)
        except ValueError:  # e.g. day 30 in February
            candidate = after.replace(year=year, month=month, day=1, hour=RUN_HOUR_UTC,
                                      minute=0, second=0, microsecond=0) + timedelta(days=32)
            candidate = candidate.replace(day=1) - timedelta(days=1)
        if candidate > after:
            return candidate
        month += 1
        if month > 12:
            month, year = 1, year + 1


class ScheduleStore:
    """SQLite-backed schedules plus the reports they generated."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    owner_actor TEXT NOT NULL,
                    owner_role TEXT NOT NULL,
                    question TEXT NOT NULL,
                    cadence_kind TEXT NOT NULL,
                    cadence_weekday INTEGER,
                    cadence_month_day INTEGER,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    next_run_at TEXT NOT NULL,
                    last_run_at TEXT
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS scheduled_reports (
                    id TEXT PRIMARY KEY,
                    schedule_id TEXT NOT NULL REFERENCES schedules(id),
                    owner_actor TEXT NOT NULL,
                    question TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    data_json TEXT NOT NULL DEFAULT '[]'
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, *, owner_actor: str, owner_role: str, question: str, cadence: Cadence) -> dict:
        now = datetime.now(timezone.utc)
        schedule = {
            "id": f"SCH-{uuid4().hex[:8]}",
            "owner_actor": owner_actor,
            "owner_role": owner_role,
            "question": question,
            "cadence_kind": cadence.kind,
            "cadence_weekday": cadence.weekday,
            "cadence_month_day": cadence.month_day,
            "active": 1,
            "created_at": now.isoformat(timespec="seconds"),
            "next_run_at": next_run(cadence, now).isoformat(timespec="seconds"),
            "last_run_at": None,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO schedules (id, owner_actor, owner_role, question, cadence_kind, cadence_weekday, "
                "cadence_month_day, active, created_at, next_run_at, last_run_at) "
                "VALUES (:id, :owner_actor, :owner_role, :question, :cadence_kind, :cadence_weekday, "
                ":cadence_month_day, :active, :created_at, :next_run_at, :last_run_at)",
                schedule,
            )
        return schedule

    def list_for(self, actor: str, *, include_inactive: bool = False) -> list[dict]:
        where = "" if include_inactive else " AND active = 1"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM schedules WHERE owner_actor = ?{where} ORDER BY created_at DESC", (actor,)
            ).fetchall()
        return [dict(row) for row in rows]

    def cancel(self, schedule_id: str, *, actor: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE schedules SET active = 0 WHERE id = ? AND owner_actor = ? AND active = 1",
                (schedule_id, actor),
            )
        return cursor.rowcount > 0

    def due(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now(timezone.utc)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM schedules WHERE active = 1 AND next_run_at <= ?",
                (now.isoformat(timespec="seconds"),),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_fired(self, schedule: dict, fired_at: datetime) -> None:
        cadence = Cadence(
            schedule["cadence_kind"],
            weekday=schedule["cadence_weekday"],
            month_day=schedule["cadence_month_day"],
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE schedules SET last_run_at = ?, next_run_at = ? WHERE id = ?",
                (fired_at.isoformat(timespec="seconds"),
                 next_run(cadence, fired_at).isoformat(timespec="seconds"),
                 schedule["id"]),
            )

    def save_report(self, *, schedule: dict, answer: str, data_json: str, generated_at: datetime) -> dict:
        report = {
            "id": f"SRP-{uuid4().hex[:8]}",
            "schedule_id": schedule["id"],
            "owner_actor": schedule["owner_actor"],
            "question": schedule["question"],
            "generated_at": generated_at.isoformat(timespec="seconds"),
            "answer": answer,
            "data_json": data_json,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO scheduled_reports (id, schedule_id, owner_actor, question, generated_at, answer, data_json) "
                "VALUES (:id, :schedule_id, :owner_actor, :question, :generated_at, :answer, :data_json)",
                report,
            )
        return report

    def reports_for(self, actor: str, limit: int = 20) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, schedule_id, question, generated_at, answer FROM scheduled_reports "
                "WHERE owner_actor = ? ORDER BY generated_at DESC LIMIT ?",
                (actor, max(1, min(limit, 100))),
            ).fetchall()
        return [dict(row) for row in rows]


class ReportScheduler:
    """Parses schedule requests, stores them, and fires the due ones."""

    def __init__(self, store: ScheduleStore, report_agent: ReportAgent,
                 notifications: NotificationCenter | None = None):
        self.store = store
        self.report_agent = report_agent
        self.notifications = notifications

    def create_from_text(self, text: str, *, actor: str, role: Role) -> dict | None:
        """Parse "تقرير المالية كل جمعة" into a stored schedule, or None."""
        parsed = parse_cadence(text)
        if parsed is None:
            return None
        cadence, question = parsed
        question = question.strip() or text.strip()
        if self.report_agent.resolve_sector(question) is None:
            return None
        return self.store.create(owner_actor=actor, owner_role=role.name, question=question, cadence=cadence)

    def run_due(self, roles: dict[str, Role], now: datetime | None = None) -> list[dict]:
        """Fire every due schedule: build the report under the owner's role, store, notify."""
        import json

        fired_at = now or datetime.now(timezone.utc)
        fired = []
        for schedule in self.store.due(fired_at):
            role = roles.get(schedule["owner_role"])
            if role is None:
                self.store.mark_fired(schedule, fired_at)
                continue
            result = self.report_agent.build(schedule["question"], role)
            if result is None or not result.found:
                self.store.mark_fired(schedule, fired_at)
                continue
            report = self.store.save_report(
                schedule=schedule, answer=result.answer,
                data_json=json.dumps(result.data, ensure_ascii=False, default=str),
                generated_at=fired_at,
            )
            self.store.mark_fired(schedule, fired_at)
            if self.notifications is not None:
                run_day = fired_at.date().isoformat()
                self.notifications.notify(
                    kind="scheduled_report",
                    title="تقريرك المجدول جاهز",
                    body=f"التقرير المجدول اتجهز: {schedule['question']}",
                    audience_actor=schedule["owner_actor"],
                    ref=f"schedule:{schedule['id']}:{run_day}",
                )
            fired.append({"schedule": schedule, "report": report})
        return fired


def present_schedule(schedule: dict) -> dict:
    cadence_label = CADENCE_LABELS.get(schedule["cadence_kind"], schedule["cadence_kind"])
    if schedule["cadence_kind"] == "weekly" and schedule["cadence_weekday"] is not None:
        day_name = next((n for n, wd in WEEKDAYS.items() if wd == schedule["cadence_weekday"] and n.startswith("ال")), None)
        if day_name:
            cadence_label = f"كل {day_name}"
    return {
        "id": schedule["id"],
        "question": schedule["question"],
        "cadence": schedule["cadence_kind"],
        "cadence_label": cadence_label,
        "active": bool(schedule["active"]),
        "created_at": schedule["created_at"],
        "next_run_at": schedule["next_run_at"],
        "last_run_at": schedule["last_run_at"],
    }

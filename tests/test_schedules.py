"""Scheduled reports: cadence parsing, firing, storage, notifications, endpoints."""

import sqlite3
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.agents.report_agent import ReportAgent
from app.db import DatabaseBackend, initialize_database
from app.main import create_app
from app.notifications import NotificationCenter, NotificationStore
from app.rbac import SQLITE_ROLES
from app.schedules import Cadence, ReportScheduler, ScheduleStore, next_run, parse_cadence


def test_parse_weekly_arabic_friday():
    parsed = parse_cadence("ابعتلي تقرير المالية كل جمعة")
    assert parsed is not None
    cadence, question = parsed
    assert cadence == Cadence("weekly", weekday=4)
    assert "تقرير" in question and "جمعة" not in question


def test_parse_weekly_english_and_daily_and_monthly():
    assert parse_cadence("finance report every friday")[0] == Cadence("weekly", weekday=4)
    assert parse_cadence("تقرير الشركة كل يوم")[0] == Cadence("daily")
    assert parse_cadence("تقرير المبيعات شهريا")[0] == Cadence("monthly", month_day=1)


def test_parse_ignores_plain_report_requests():
    assert parse_cadence("اعملي تقرير عن قسم الهندسة") is None
    assert parse_cadence("تقرير عن كل الأقسام") is None


def test_next_run_weekly_lands_on_the_named_weekday():
    monday = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    run = next_run(Cadence("weekly", weekday=4), monday)
    assert run.weekday() == 4 and run > monday and run.hour == 9
    # same-day before 09:00 fires that day; after 09:00 it rolls a week
    friday_morning = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    assert next_run(Cadence("weekly", weekday=4), friday_morning).date() == friday_morning.date()
    friday_evening = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)
    assert next_run(Cadence("weekly", weekday=4), friday_evening).date() > friday_evening.date()


def test_next_run_daily_and_monthly():
    before_nine = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    assert next_run(Cadence("daily"), before_nine).date() == before_nine.date()
    after_nine = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    assert next_run(Cadence("daily"), after_nine).date() > after_nine.date()
    run = next_run(Cadence("monthly", month_day=1), after_nine)
    assert run.day == 1 and (run.year, run.month) == (2027, 1)


def make_scheduler(tmp_path):
    db_path = tmp_path / "app.db"
    initialize_database(db_path)
    db = DatabaseBackend(str(db_path))
    store = ScheduleStore(tmp_path / "schedules.db")
    center = NotificationCenter(NotificationStore(tmp_path / "notifications.db"))
    return ReportScheduler(store, ReportAgent(db), center), store, center


def test_run_due_builds_the_report_and_notifies(tmp_path):
    scheduler, store, center = make_scheduler(tmp_path)
    schedule = scheduler.create_from_text("تقرير المالية كل جمعة", actor="user:fin", role=SQLITE_ROLES["finance"])
    assert schedule is not None

    # backdate so it is due, then fire at a fixed time
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE schedules SET next_run_at = '2026-12-04T09:00:00+00:00'")
    fired = scheduler.run_due(SQLITE_ROLES, now=datetime(2026, 12, 4, 9, 1, tzinfo=timezone.utc))

    assert len(fired) == 1
    reports = store.reports_for("user:fin")
    assert len(reports) == 1 and "تقرير قسم Finance" in reports[0]["answer"]
    # next run moved a week ahead, and the owner was notified
    updated = store.list_for("user:fin")[0]
    assert updated["next_run_at"] > "2026-12-04T09:01"
    notes = center.store.list_for(role="finance", actor="user:fin")
    assert any(n.kind == "scheduled_report" for n in notes)


def test_create_from_text_rejects_unknown_sector(tmp_path):
    scheduler, _, _ = make_scheduler(tmp_path)
    assert scheduler.create_from_text("كل جمعة الصبح", actor="a", role=SQLITE_ROLES["hr"]) is None


def test_cancel_only_by_owner(tmp_path):
    scheduler, store, _ = make_scheduler(tmp_path)
    schedule = scheduler.create_from_text("تقرير الشركة كل يوم", actor="user:a", role=SQLITE_ROLES["hr"])
    assert store.cancel(schedule["id"], actor="user:b") is False
    assert store.cancel(schedule["id"], actor="user:a") is True
    assert store.list_for("user:a") == []


def test_chat_request_creates_a_schedule_and_endpoints_manage_it(tmp_path):
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        asked = client.post("/api/v1/ask", json={"question": "ابعتلي تقرير المالية كل جمعة"})
        assert asked.status_code == 200
        body = asked.json()
        assert body["intent"] == "schedule_created"

        listing = client.get("/api/v1/schedules").json()
        assert listing["count"] == 1
        schedule = listing["schedules"][0]
        assert schedule["cadence"] == "weekly" and schedule["active"] is True
        assert "الجمعة" in schedule["cadence_label"]

        schedule_id = schedule["id"]
        assert client.delete(f"/api/v1/schedules/{schedule_id}").status_code == 200
        assert client.get("/api/v1/schedules").json()["count"] == 0


def test_schedule_create_endpoint_rejects_unparseable(tmp_path):
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        assert client.post("/api/v1/schedules", json={"question": "اهلا"}).status_code == 400

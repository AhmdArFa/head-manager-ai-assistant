"""End-to-end notification flows: approval decisions and fired alerts."""

from fastapi.testclient import TestClient

from app.main import create_app


def test_approval_decision_notifies_the_requester(tmp_path):
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        # file a leave request in open demo mode (actor: open-executive)
        asked = client.post("/api/v1/ask", json={"question": "بقدم طلب إجازة 3 أيام ابتداء من 10 ديسمبر"})
        assert asked.status_code == 200
        approval_id = asked.json()["data"][0]["id"]

        decided = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approved"})
        assert decided.status_code == 200

        inbox = client.get("/api/v1/notifications").json()
        assert inbox["unread"] >= 1
        approval_notes = [n for n in inbox["notifications"] if n["kind"] == "approval_decided"]
        assert approval_notes and approval_id in approval_notes[0]["body"]

        # deciding again must not duplicate the notification
        client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approved"})
        inbox2 = client.get("/api/v1/notifications").json()
        assert len([n for n in inbox2["notifications"] if n["kind"] == "approval_decided"]) == 1

        note_id = approval_notes[0]["id"]
        assert client.post(f"/api/v1/notifications/{note_id}/read").status_code == 200
        after = client.get("/api/v1/notifications").json()
        read_note = next(n for n in after["notifications"] if n["id"] == note_id)
        assert read_note["read"] is True


def test_fired_alert_creates_a_deduped_notification(tmp_path):
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        alerts = client.get("/api/v1/alerts").json()
        assert alerts["count"] > 0  # demo data triggers at least one rule

        inbox = client.get("/api/v1/notifications").json()
        alert_notes = [n for n in inbox["notifications"] if n["kind"] == "alert"]
        assert len(alert_notes) == alerts["count"]

        # re-evaluating the same day does not spam the center
        client.get("/api/v1/alerts")
        inbox2 = client.get("/api/v1/notifications").json()
        assert len([n for n in inbox2["notifications"] if n["kind"] == "alert"]) == alerts["count"]


def test_read_all_marks_everything(tmp_path):
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        client.get("/api/v1/alerts")
        assert client.get("/api/v1/notifications").json()["unread"] > 0
        marked = client.post("/api/v1/notifications/read-all").json()
        assert marked["marked_read"] > 0
        assert client.get("/api/v1/notifications").json()["unread"] == 0


def test_scheduled_report_fires_into_the_callers_bell(tmp_path):
    """UI asks carry a random session_id; ownership must still key on the caller."""
    import sqlite3

    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        asked = client.post(
            "/api/v1/ask",
            json={"question": "ابعتلي تقرير المالية كل جمعة", "session_id": "ui-random-1"},
        )
        assert asked.status_code == 200
        assert asked.json()["intent"] == "schedule_created"

        # fast-forward the schedule, then let the lazy fire run
        conn = sqlite3.connect(tmp_path / "schedules.db")
        conn.execute("UPDATE schedules SET next_run_at='2020-01-01T00:00:00+00:00' WHERE active=1")
        conn.commit()
        conn.close()
        assert client.get("/api/v1/schedules").status_code == 200

        inbox = client.get("/api/v1/notifications").json()
        fired = [n for n in inbox["notifications"] if n["kind"] == "scheduled_report"]
        assert fired and "تقريرك المجدول جاهز" in fired[0]["title"]


def test_approval_filed_with_ui_session_notifies_the_caller(tmp_path):
    """A request filed from a chat session must notify the caller, not the session."""
    app = create_app(tmp_path / "app.db", use_llm=False)
    with TestClient(app) as client:
        asked = client.post(
            "/api/v1/ask",
            json={"question": "بقدم طلب إجازة يومين الأسبوع الجاي", "session_id": "ui-random-2"},
        )
        approval_id = asked.json()["data"][0]["id"]
        decided = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approved"})
        assert decided.status_code == 200

        inbox = client.get("/api/v1/notifications").json()
        notes = [n for n in inbox["notifications"] if n["kind"] == "approval_decided"]
        assert notes and approval_id in notes[0]["body"]

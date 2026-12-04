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

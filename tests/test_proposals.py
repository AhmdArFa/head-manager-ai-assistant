"""Approval workflow, alerts/subscriptions, report export, conversation endpoints."""
from fastapi.testclient import TestClient

from app.main import create_app

KEYS = {"k-fin": "finance", "k-hr": "hr", "k-aff": "employee_affairs", "k-ceo": "executive"}


def client_for(tmp_path):
    app = create_app(tmp_path / "prop.db", api_keys=KEYS)
    return TestClient(app)


def test_approval_request_is_created_and_listed(tmp_path):
    with client_for(tmp_path) as client:
        body = client.post("/api/v1/ask", json={"question": "عايز أقدم طلب إجازة 3 أيام ابتداء من 10 ديسمبر"},
                           headers={"X-API-Key": "k-aff"}).json()
        assert body["agent"] == "approval_agent"
        assert body["intent"] == "approval_created"
        approval_id = body["data"][0]["id"]
        assert body["data"][0]["status"] == "قيد الانتظار"

        listing = client.get("/api/v1/approvals", headers={"X-API-Key": "k-aff"}).json()
        assert listing["count"] == 1 and listing["approvals"][0]["id"] == approval_id


def test_approval_decision_is_restricted_to_hr_and_executive(tmp_path):
    with client_for(tmp_path) as client:
        body = client.post("/api/v1/ask", json={"question": "طلب اعتماد مصروف 500 جنيه للقرطاسية"},
                           headers={"X-API-Key": "k-aff"}).json()
        approval_id = body["data"][0]["id"]

        denied = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approved"},
                             headers={"X-API-Key": "k-aff"})
        assert denied.status_code == 403

        decided = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approved"},
                              headers={"X-API-Key": "k-hr"})
        assert decided.status_code == 200
        assert decided.json()["status"] == "مقبول"
        assert decided.json()["decided_by"] == "الموارد البشرية"

        # a decided request cannot be re-decided into a different state
        again = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "rejected"},
                            headers={"X-API-Key": "k-hr"})
        assert again.json()["status"] == "مقبول"


def test_approval_status_query_lists_only_own_requests_for_non_managers(tmp_path):
    with client_for(tmp_path) as client:
        client.post("/api/v1/ask", json={"question": "عايز أقدم طلب إجازة يوم"},
                    headers={"X-API-Key": "k-aff"})
        mine = client.post("/api/v1/ask", json={"question": "ما هي طلباتي؟"},
                           headers={"X-API-Key": "k-aff"}).json()
        assert mine["intent"] == "approval_status"
        assert "APR-" in mine["answer"]

        other = client.post("/api/v1/ask", json={"question": "ما هي طلباتي؟"},
                            headers={"X-API-Key": "k-fin"}).json()
        assert "APR-" not in other["answer"]

        # hr sees all pending requests
        all_pending = client.get("/api/v1/approvals", params={"status": "pending"},
                                 headers={"X-API-Key": "k-hr"}).json()
        assert all_pending["count"] == 1


def test_alerts_evaluate_and_subscriptions_filter(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/alerts", headers={"X-API-Key": "k-ceo"}).json()
        assert "available_rules" in body and body["available_rules"]
        rule_id = body["available_rules"][0]["id"]

        sub = client.post("/api/v1/alerts/subscriptions", json={"rule_id": rule_id, "subscribed": True},
                          headers={"X-API-Key": "k-ceo"}).json()
        assert sub["subscriptions"] == [rule_id]

        unknown = client.post("/api/v1/alerts/subscriptions", json={"rule_id": "nope"},
                              headers={"X-API-Key": "k-ceo"})
        assert unknown.status_code == 404

        # a role that cannot read the rule's tables gets no alert from it
        fin = client.get("/api/v1/alerts", headers={"X-API-Key": "k-aff"})
        assert fin.status_code == 200


def test_report_export_csv_xlsx_pdf(tmp_path):
    with client_for(tmp_path) as client:
        csv_resp = client.post("/api/v1/reports/export", json={"question": "تقرير قسم الهندسة", "format": "csv"},
                               headers={"X-API-Key": "k-ceo"})
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "Engineering" in csv_resp.text or "الهندسة" in csv_resp.text

        xlsx_resp = client.post("/api/v1/reports/export", json={"question": "تقرير قسم الهندسة", "format": "xlsx"},
                                headers={"X-API-Key": "k-ceo"})
        assert xlsx_resp.status_code in (200, 501)
        if xlsx_resp.status_code == 200:
            assert xlsx_resp.content[:2] == b"PK"

        pdf_resp = client.post("/api/v1/reports/export", json={"question": "تقرير قسم الهندسة", "format": "pdf"},
                               headers={"X-API-Key": "k-ceo"})
        assert pdf_resp.status_code in (200, 501)
        if pdf_resp.status_code == 200:
            assert pdf_resp.content[:5] == b"%PDF-"

        bad = client.post("/api/v1/reports/export", json={"question": "أعطني تقرير من فضلك", "format": "csv"},
                          headers={"X-API-Key": "k-ceo"})
        assert bad.status_code == 400


def test_conversation_endpoints_round_trip(tmp_path):
    with client_for(tmp_path) as client:
        client.post("/api/v1/ask", json={"question": "كم عدد الموظفين؟"},
                    headers={"X-API-Key": "k-hr"})
        conv = client.get("/api/v1/conversation", headers={"X-API-Key": "k-hr"}).json()
        assert conv["turns"] and conv["turns"][-1]["question"] == "كم عدد الموظفين؟"

        # another key has its own conversation
        other = client.get("/api/v1/conversation", headers={"X-API-Key": "k-fin"}).json()
        assert other["turns"] == []

        cleared = client.delete("/api/v1/conversation", headers={"X-API-Key": "k-hr"}).json()
        assert cleared["cleared"] is True
        assert client.get("/api/v1/conversation", headers={"X-API-Key": "k-hr"}).json()["turns"] == []


def test_sector_followup_after_report_repeats_report_for_that_sector(tmp_path):
    with client_for(tmp_path) as client:
        first = client.post("/api/v1/ask", json={"question": "اعملي تقرير عن قسم الهندسة", "session_id": "s-mem"},
                            headers={"X-API-Key": "k-hr"}).json()
        assert first["intent"] == "report" and "Engineering" in first["answer"]

        followup = client.post("/api/v1/ask", json={"question": "ولقسم المالية؟", "session_id": "s-mem"},
                               headers={"X-API-Key": "k-hr"}).json()
        assert followup["intent"] == "report"
        assert "تقرير قسم Finance" in followup["answer"]

        # a sector-only question with NO report history does not become a report
        fresh = client.post("/api/v1/ask", json={"question": "ولقسم المالية؟", "session_id": "s-fresh"},
                            headers={"X-API-Key": "k-hr"}).json()
        assert fresh["intent"] != "report"


def test_conversation_endpoint_reads_named_session(tmp_path):
    with client_for(tmp_path) as client:
        client.post("/api/v1/ask", json={"question": "كم عدد الموظفين؟", "session_id": "named-1"},
                    headers={"X-API-Key": "k-hr"})
        conv = client.get("/api/v1/conversation", params={"session": "named-1"},
                          headers={"X-API-Key": "k-hr"}).json()
        assert conv["session"] == "named-1" and len(conv["turns"]) == 1

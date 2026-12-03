from fastapi.testclient import TestClient

from app.llm import OllamaClient
from app.main import create_app
from app.semantic import configured_currency, semantic_notes_for

KEYS = {"k-fin": "finance", "k-hr": "hr", "k-ceo": "executive"}


def test_semantic_notes_are_scoped_to_visible_tables():
    sqlite_notes = semantic_notes_for(["employees"], "sqlite")
    assert "employees" in sqlite_notes
    assert "payroll" not in sqlite_notes
    assert "expenses" not in sqlite_notes

    mssql_notes = semantic_notes_for(["Employee", "Department"], "mssql")
    assert "WorkDepartmentCode = Department.DepartmentCode" in mssql_notes
    assert "CustomerBalance" not in mssql_notes
    assert configured_currency("mssql") == "ريال"


def test_multi_turn_session_memory_is_role_isolated(tmp_path, fake_llm_factory):
    q1 = "How many employees are there?"
    q2 = "Break them down by department"
    llm = fake_llm_factory(
        {
            q1: "SELECT COUNT(*) AS employee_count FROM employees",
            q2: "SELECT department, COUNT(*) AS emp_count FROM employees GROUP BY department",
        }
    )
    app = create_app(tmp_path / "mem.db", api_keys=KEYS, llm_client=llm)

    with TestClient(app) as client:
        r1 = client.post(
            "/api/v1/ask",
            json={"question": q1, "session_id": "s-1"},
            headers={"X-API-Key": "k-ceo"},
        )
        assert r1.status_code == 200
        assert r1.json()["session_id"] == "s-1"

        r2 = client.post(
            "/api/v1/ask",
            json={"question": q2, "session_id": "s-1"},
            headers={"X-API-Key": "k-ceo"},
        )
        assert r2.status_code == 200
        assert q1 in llm.sql_requests[-1]["schema"]

        # Same session_id under a different role must NOT leak executive's history
        r3 = client.post(
            "/api/v1/ask",
            json={"question": q2, "session_id": "s-1"},
            headers={"X-API-Key": "k-fin"},
        )
        assert r3.status_code == 200
        assert q1 not in llm.sql_requests[-1]["schema"]


def test_audit_and_review_endpoints_record_events_and_enforce_executive_rbac(tmp_path, fake_llm_factory):
    q_ok = "Count employees"
    q_bad = "Delete everything"
    llm = fake_llm_factory(
        {
            q_ok: "SELECT COUNT(*) AS n FROM employees",
            q_bad: "DELETE FROM employees",
        }
    )
    app = create_app(tmp_path / "audit.db", api_keys=KEYS, llm_client=llm)

    with TestClient(app) as client:
        ok_res = client.post(
            "/api/v1/ask",
            json={"question": q_ok},
            headers={"X-API-Key": "k-ceo"},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["review_id"] is None

        bad_res = client.post(
            "/api/v1/ask",
            json={"question": q_bad},
            headers={"X-API-Key": "k-fin"},
        )
        assert bad_res.status_code == 200
        assert bad_res.json()["review_id"] is not None

        # Non-executive role is denied access to audit and review logs
        assert client.get("/api/v1/audit", headers={"X-API-Key": "k-fin"}).status_code == 403
        assert client.get("/api/v1/reviews", headers={"X-API-Key": "k-fin"}).status_code == 403

        # Executive can inspect both logs
        audit_resp = client.get("/api/v1/audit", headers={"X-API-Key": "k-ceo"})
        assert audit_resp.status_code == 200
        entries = audit_resp.json()["entries"]
        assert len(entries) == 2
        assert {e["question"] for e in entries} == {q_ok, q_bad}

        reviews_resp = client.get("/api/v1/reviews", headers={"X-API-Key": "k-ceo"})
        assert reviews_resp.status_code == 200
        reviews = reviews_resp.json()["reviews"]
        assert len(reviews) == 1
        assert reviews[0]["question"] == q_bad
        assert reviews[0]["status"] == "pending_review"


def test_health_reports_backend_and_llm_status(tmp_path):
    app = create_app(tmp_path / "health.db", use_llm=False)
    with TestClient(app) as client:
        body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["backend"] == "sqlite"
    assert body["llm_enabled"] is False


def test_ollama_compose_answer_uses_currency_prompt_rule(monkeypatch):
    captured = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {"message": {"content": "الإجمالي 100 ريال."}}

    class FakeHttpxClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json):
            captured["messages"] = json["messages"]
            return FakeResp()

    client = OllamaClient(enabled=True, currency="ريال")
    monkeypatch.setattr(client, "resolve_model", lambda: "qwen2.5:3b")
    monkeypatch.setattr("app.llm.httpx.Client", FakeHttpxClient)

    ans, model = client.compose_answer("كام المديونية؟", "text_to_sql", [{"total": 100}], "100")
    assert model == "qwen2.5:3b"
    assert "ريال" in ans
    assert "ريال" in captured["messages"][0]["content"]

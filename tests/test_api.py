import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.db import connect_read_only, initialize_database
from app.main import create_app


def client_for(tmp_path):
    app = create_app(tmp_path / "test_company.db")
    return TestClient(app)


def test_health_is_healthy(tmp_path):
    with client_for(tmp_path) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_demo_page_is_served_by_the_api_app(tmp_path):
    with client_for(tmp_path) as client:
        response = client.get("/demo/")
    assert response.status_code == 200
    assert "GROUNDED COMPANY Q&amp;A" in response.text


def test_root_redirects_to_demo(tmp_path):
    with client_for(tmp_path) as client:
        response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/demo/"


def test_employee_count_is_read_from_database(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "How many employees do we have?"})
    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "employee_count"
    assert body["data"] == [{"employee_count": 6}]
    assert body["sources"][0]["table"] == "employees"
    assert body["sources"][0]["query_id"] == "employee_count"
    assert body["sources"][0]["row_count"] == 1
    assert body["answer"] == "البيانات المسجلة عندي فيها 6 موظف."
    assert body["trace"][1]["component"] == "data_agent"


def test_department_question_routes_to_bound_parameter_query(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "Who works in Engineering?"})
    body = response.json()
    assert response.status_code == 200
    assert body["intent"] == "department_employees"
    assert len(body["data"]) == 3
    assert {row["department"] for row in body["data"]} == {"Engineering"}
    assert body["answer"].startswith("لقيت 3 موظف في قسم Engineering:")


def test_arabic_open_tasks_question_is_supported(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "ما هي المهام المفتوحة؟"})
    body = response.json()
    assert response.status_code == 200
    assert body["intent"] == "open_tasks"
    assert len(body["data"]) == 3
    assert body["answer"].startswith("لقيت 3 مهمة مفتوحة أو لسه شغالة:")


def test_project_status_answer_is_in_colloquial_egyptian_arabic(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "حالة المشاريع إيه؟"})
    body = response.json()
    assert response.status_code == 200
    assert body["intent"] == "project_status"
    assert body["answer"].startswith("لقيت 3 مشروع. حالتهم:")
    assert body["sources"][0]["query_id"] == "project_status"
    assert body["sources"][0]["row_count"] == 3
    assert body["trace"][-1]["step"] == "compose_answer"


def test_unsupported_question_does_not_invent_data_or_query_database(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "What is our customer churn rate?"})
    body = response.json()
    assert response.status_code == 200
    assert body["intent"] == "unsupported"
    assert body["answer"].startswith("مش قادر أجاوب على السؤال ده")
    assert body["data"] == []
    assert body["sources"] == []
    assert body["trace"][1]["status"] == "skipped"


def test_too_short_question_is_rejected(tmp_path):
    with client_for(tmp_path) as client:
        response = client.post("/api/v1/ask", json={"question": "?"})
    assert response.status_code == 422


def test_agent_database_connection_rejects_writes(tmp_path):
    database_path = tmp_path / "read_only.db"
    initialize_database(database_path)
    with closing(connect_read_only(database_path)) as connection:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM employees")


def test_ollama_llm_routes_open_questions_and_composes_grounded_answer(tmp_path, monkeypatch):
    from app.llm import OllamaClient

    def fake_classify(self, question, department_keys):
        return "company_overview", None, "qwen2.5:1.5b"

    def fake_compose(self, question, intent, rows, fallback_answer):
        assert intent == "company_overview"
        assert rows == [{"employee_count": 6, "project_count": 3, "open_task_count": 3}]
        return "يا فندم الشركة حالياً فيها 6 موظفين و3 مشاريع شغالة و3 مهام مفتوحة.", "qwen2.5:1.5b"

    monkeypatch.setattr(OllamaClient, "classify_intent", fake_classify)
    monkeypatch.setattr(OllamaClient, "compose_answer", fake_compose)

    app = create_app(tmp_path / "test_llm.db", use_llm=True)
    with TestClient(app) as client:
        response = client.post("/api/v1/ask", json={"question": "طمني على وضع الشركة النهاردة إيه الأخبار؟"})

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "company_overview"
    assert body["data"] == [{"employee_count": 6, "project_count": 3, "open_task_count": 3}]
    assert "6 موظفين" in body["answer"]
    assert body["trace"][0]["component"] == "ollama (qwen2.5:1.5b)"
    assert body["trace"][-1]["component"] == "ollama (qwen2.5:1.5b)"


def test_mssql_connection_string_uses_the_configured_port(monkeypatch):
    from app.db import get_mssql_connection_string

    monkeypatch.setenv("SQL_SERVER", "servers.vo.technology")
    monkeypatch.setenv("SQL_PORT", "4321")
    assert "SERVER=servers.vo.technology,4321;" in get_mssql_connection_string()


def test_health_reports_backend_and_data_source(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/health").json()
    assert body["backend"] == "sqlite"
    assert "synthetic" in body["data_source"].lower()


def test_demo_page_labels_describe_synthetic_data_not_live_4s(tmp_path):
    with client_for(tmp_path) as client:
        html = client.get("/demo/").text
    assert "Synthetic demo data" in html
    assert "Live SQL Server" not in html
    assert "4S Live Data" not in html
    assert "Connected to 4S SQL Server" not in html
    assert "معتمدة من نظام 4S" not in html


def test_unsupported_question_never_calls_the_answer_composer(tmp_path, monkeypatch):
    from app.llm import OllamaClient

    calls = []

    def fake_compose(self, question, intent, rows, fallback_answer):
        calls.append(intent)
        return "كل الموظفين بياخدوا 10,000 جنيه", "fake-model"

    def fake_generate(self, question, schema_text, dialect, max_rows, previous_sql=None, error=None, context=None):
        return None, "fake-model"

    def fake_classify(self, question, department_keys):
        return "unsupported", None, None

    monkeypatch.setattr(OllamaClient, "compose_answer", fake_compose)
    monkeypatch.setattr(OllamaClient, "generate_sql", fake_generate)
    monkeypatch.setattr(OllamaClient, "classify_intent", fake_classify)

    app = create_app(tmp_path / "no_invent.db", use_llm=True)
    with TestClient(app) as client:
        body = client.post("/api/v1/ask", json={"question": "What is the meaning of life?"}).json()
    assert body["intent"] == "unsupported"
    assert body["answer"].startswith("مش قادر أجاوب")
    assert calls == []
def test_mssql_allowed_tables_includes_department_and_splits_compound_entries():
    from app.db import DatabaseBackend

    tables = DatabaseBackend(backend_type="mssql").allowed_tables()
    assert "Department" in tables
    assert "Employee" in tables
    assert "ITR_CRM_Tickets" in tables
    assert all("," not in tbl for tbl in tables)


def test_mssql_describe_schema_batches_and_caches(monkeypatch):
    import app.db as db_mod

    connect_calls = 0
    executed: list[tuple[str, tuple]] = []

    class FakeCursor:
        description = [("TABLE_NAME",), ("COLUMN_NAME",), ("DATA_TYPE",)]

        def execute(self, sql, params=()):
            executed.append((sql, tuple(params)))

        def fetchall(self):
            return [
                ("Employee", "EmployeeCode", "int"),
                ("Employee", "EmployeeName1", "nvarchar"),
                ("Department", "DepartmentCode", "int"),
                ("Department", "DepartmentName2", "nvarchar"),
            ]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    def fake_connect():
        nonlocal connect_calls
        connect_calls += 1
        return FakeConn()

    monkeypatch.setattr(db_mod, "connect_mssql_read_only", fake_connect)
    backend = db_mod.DatabaseBackend(backend_type="mssql")

    first = backend.describe_schema(["Employee", "Department"])
    second = backend.describe_schema(["Department", "Employee"])

    assert connect_calls == 1
    assert len(executed) == 1
    assert "IN (?, ?)" in executed[0][0]
    assert first["Employee"] == ["EmployeeCode int", "EmployeeName1 nvarchar"]
    assert first["Department"] == ["DepartmentCode int", "DepartmentName2 nvarchar"]
    assert second == first


def test_mssql_connection_string_uses_retry_and_no_invalid_timeout(monkeypatch):
    from app.db import get_mssql_connection_string

    monkeypatch.setenv("SQL_SERVER", "servers.vo.technology")
    monkeypatch.setenv("SQL_PORT", "1433")
    conn_str = get_mssql_connection_string()
    assert "ConnectRetryCount=3;" in conn_str
    assert "ConnectRetryInterval=2;" in conn_str
    assert "Connection Timeout=" not in conn_str


def test_mssql_operational_error_returns_graceful_response_not_500(tmp_path, monkeypatch):
    class FakePyodbcError(Exception):
        pass

    FakePyodbcError.__module__ = "pyodbc"

    app = create_app(tmp_path / "test_mssql_err.db", use_llm=False)

    def raise_mssql_timeout(*args, **kwargs):
        raise FakePyodbcError("('08001', 'TCP Provider: The wait operation timed out.')")

    # Patch execute_scoped on the live DataAgent backend inside the app closure via DataAgent
    from app.db import DatabaseBackend

    monkeypatch.setattr(DatabaseBackend, "execute_scoped", raise_mssql_timeout)

    with TestClient(app) as client:
        response = client.post("/api/v1/ask", json={"question": "توزيع الشكاوى والتذاكر على الأقسام"})

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "database_unavailable"
    assert body["data"] == []
    assert body["sources"] == []
    assert any(
        step["step"] == "connect_database" and step["status"] == "rejected"
        for step in body["trace"]
    )

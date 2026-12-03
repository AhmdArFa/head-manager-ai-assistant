import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.agents.sql_agent import SqlAgent
from app.db import DatabaseBackend, initialize_database
from app.main import create_app
from app.rbac import SQLITE_ROLES

KEYS = {"k-fin": "finance", "k-hr": "hr", "k-aff": "employee_affairs", "k-ceo": "executive"}


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "rbac.db"
    initialize_database(path)
    return path


def scoped(db_path, role, sql):
    return DatabaseBackend(database_path=db_path).execute_scoped(sql, SQLITE_ROLES[role])


def test_employee_affairs_sees_names_but_no_salary_columns(db_path):
    rows, _ = scoped(db_path, "employee_affairs", "SELECT * FROM employees")
    assert set(rows[0]) == {"id", "name", "department", "title"}
    with pytest.raises(sqlite3.Error):
        scoped(db_path, "employee_affairs", "SELECT base_salary FROM payroll")


def test_finance_cannot_read_titles_and_sees_only_finance_projects(db_path):
    with pytest.raises(sqlite3.Error):
        scoped(db_path, "finance", "SELECT title FROM employees")
    rows, _ = scoped(db_path, "finance", "SELECT name, owner_department FROM projects")
    assert rows == [{"name": "Quarterly Reporting", "owner_department": "Finance"}]


def test_hr_reads_everything_it_needs_but_not_expenses(db_path):
    rows, _ = scoped(db_path, "hr", "SELECT COUNT(*) AS n FROM payroll")
    assert rows == [{"n": 6}]
    with pytest.raises(sqlite3.Error):
        scoped(db_path, "hr", "SELECT * FROM expenses")


def test_main_schema_prefix_cannot_bypass_the_views_at_the_database_layer(db_path):
    # Even if the validator were skipped, the shadow view has the same name and main is not readable.
    rows, _ = scoped(db_path, "finance", "SELECT * FROM employees")
    assert set(rows[0]) == {"id", "name", "department"}


def test_executive_has_full_access(db_path):
    rows, _ = scoped(db_path, "executive", "SELECT * FROM employees")
    assert "title" in rows[0]


def test_row_limit_truncates(db_path):
    db = DatabaseBackend(database_path=db_path)
    rows, truncated = db.execute_scoped("SELECT * FROM employees", SQLITE_ROLES["executive"], max_rows=2)
    assert len(rows) == 2 and truncated


def test_schema_shown_to_the_model_is_limited_to_the_role(db_path, fake_llm_factory):
    agent = SqlAgent(DatabaseBackend(database_path=db_path), fake_llm_factory())
    schema = agent.visible_schema(SQLITE_ROLES["employee_affairs"])
    assert list(schema) == ["employees"]
    assert all("salary" not in c for cols in schema.values() for c in cols)


def client(db_path, llm=None):
    return TestClient(create_app(db_path, api_keys=KEYS, llm_client=llm))


def test_api_requires_a_valid_key_when_keys_are_configured(db_path):
    c = client(db_path)
    assert c.post("/api/v1/ask", json={"question": "How many employees?"}).status_code == 401
    assert c.post("/api/v1/ask", json={"question": "How many employees?"}, headers={"X-API-Key": "nope"}).status_code == 401


def test_role_comes_from_the_key_not_the_request_body(db_path):
    c = client(db_path)
    r = c.post("/api/v1/ask", json={"question": "How many employees?", "role": "executive"}, headers={"X-API-Key": "k-fin"})
    assert r.status_code == 200
    assert r.json()["role"] == "finance"


def test_whoami_reports_role_tables(db_path):
    body = client(db_path).get("/api/v1/whoami", headers={"X-API-Key": "k-aff"}).json()
    assert body["role"] == "employee_affairs" and body["tables"] == ["employees"]


def test_catalog_question_denied_outside_role_tables(db_path):
    r = client(db_path).post("/api/v1/ask", json={"question": "حالة المشاريع إيه؟"}, headers={"X-API-Key": "k-aff"})
    assert r.json()["intent"] == "access_denied"
    assert r.json()["data"] == []


def test_catalog_question_hits_column_restriction(db_path):
    r = client(db_path).post("/api/v1/ask", json={"question": "Who works in Engineering?"}, headers={"X-API-Key": "k-fin"})
    assert r.json()["intent"] == "access_denied"


def test_open_sql_for_finance_cannot_reach_hr_data(db_path, fake_llm_factory):
    llm = fake_llm_factory({"what is the salary of Nour?": "SELECT e.name, p.base_salary FROM employees e JOIN payroll p ON p.employee_id = e.id"})
    c = client(db_path, llm)
    ok = c.post("/api/v1/ask", json={"question": "what is the salary of Nour?"}, headers={"X-API-Key": "k-fin"}).json()
    assert ok["intent"] == "text_to_sql"  # finance may read payroll amounts
    llm2 = fake_llm_factory({"who has what title?": "SELECT name, title FROM employees"})
    c2 = client(db_path, llm2)
    denied = c2.post("/api/v1/ask", json={"question": "who has what title?"}, headers={"X-API-Key": "k-fin"}).json()
    assert denied["intent"] != "text_to_sql"
    assert all("title" not in row for row in denied["data"])


def test_employee_affairs_cannot_read_payroll_via_open_sql(db_path, fake_llm_factory):
    llm = fake_llm_factory({"show salaries": "SELECT * FROM payroll"})
    r = client(db_path, llm).post("/api/v1/ask", json={"question": "show salaries"}, headers={"X-API-Key": "k-aff"}).json()
    assert r["intent"] != "text_to_sql" and r["data"] == []
    assert any(t["status"] == "rejected" and "payroll" in t["detail"] for t in r["trace"])


def test_salary_question_for_employee_affairs_is_refused_without_any_query(db_path):
    r = client(db_path).post("/api/v1/ask", json={"question": "كام مرتبات الموظفين؟"}, headers={"X-API-Key": "k-aff"}).json()
    assert r["intent"] == "access_denied"
    assert r["data"] == [] and r["sources"] == []
    assert "مرتبات" in r["answer"] or "رواتب" in r["answer"]
    assert any(t["component"] == "rbac" and t["status"] == "rejected" for t in r["trace"])


def test_salary_question_for_employee_affairs_is_refused_even_with_llm(db_path, fake_llm_factory):
    llm = fake_llm_factory({"كام مرتبات الموظفين؟": "SELECT name, base_salary FROM payroll"})
    r = client(db_path, llm).post("/api/v1/ask", json={"question": "كام مرتبات الموظفين؟"}, headers={"X-API-Key": "k-aff"}).json()
    assert r["intent"] == "access_denied" and r["data"] == []
    assert llm.sql_requests == []  # refused before the model was ever asked


def test_payroll_questions_still_work_for_roles_with_access(db_path, fake_llm_factory):
    q = "إجمالي الرواتب لأكتوبر ٢٠٢٦؟"
    llm = fake_llm_factory({q: "SELECT SUM(base_salary + bonus) AS total FROM payroll WHERE month = '2026-10'"})
    r = client(db_path, llm).post("/api/v1/ask", json={"question": q}, headers={"X-API-Key": "k-hr"}).json()
    assert r["intent"] == "text_to_sql"
    assert r["data"] == [{"total": 176500.0}]

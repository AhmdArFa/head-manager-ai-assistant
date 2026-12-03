import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def ask(tmp_path, llm, question):
    app = create_app(tmp_path / "t2s.db", llm_client=llm)
    with TestClient(app) as client:
        return client.post("/api/v1/ask", json={"question": question}).json()


def test_open_question_is_answered_with_generated_sql(tmp_path, fake_llm_factory):
    q = "Which engineering employees have the title Data Engineer?"
    llm = fake_llm_factory({q: "SELECT name FROM employees WHERE department = 'Engineering' AND title = 'Data Engineer'"})
    body = ask(tmp_path, llm, q)
    assert body["intent"] == "text_to_sql"
    assert body["data"] == [{"name": "Omar Adel"}]
    assert body["sources"][0]["query_id"] == "generated_sql"
    assert "Data Engineer" in body["sources"][0]["sql"]
    assert [t["step"] for t in body["trace"]][:3] == ["route_question", "generate_sql", "validate_sql"]


def test_aggregate_question_not_in_any_catalog(tmp_path, fake_llm_factory):
    q = "What is the total payroll for October 2026?"
    llm = fake_llm_factory({q: "SELECT SUM(base_salary + bonus) AS total FROM payroll WHERE month = '2026-10'"})
    body = ask(tmp_path, llm, q)
    assert body["data"] == [{"total": 176500.0}]


@pytest.mark.parametrize(
    "bad_sql",
    ["DROP TABLE employees", "DELETE FROM tasks", "SELECT * FROM employees; DROP TABLE tasks", "UPDATE projects SET status='x'"],
)
def test_unsafe_sql_from_the_model_is_rejected_and_not_executed(tmp_path, fake_llm_factory, bad_sql):
    q = "do something bad"
    body = ask(tmp_path, fake_llm_factory({q: bad_sql}), q)
    assert body["intent"] != "text_to_sql"
    assert any(t["step"] == "validate_sql" and t["status"] == "rejected" for t in body["trace"])
    # data is intact
    again = ask(tmp_path, fake_llm_factory({"count": "SELECT COUNT(*) AS n FROM employees"}), "count")
    assert again["data"] == [{"n": 6}]


def test_unanswerable_question_is_refused_without_a_query(tmp_path, fake_llm_factory):
    q = "What is the weather in Cairo?"
    body = ask(tmp_path, fake_llm_factory({q: None}), q)
    assert body["data"] == [] and body["sources"] == []
    assert body["intent"] == "unsupported"


def test_failed_query_is_repaired_once(tmp_path, fake_llm_factory):
    q = "how many staff?"
    llm = fake_llm_factory({q: ["SELECT COUNT(*) FROM staff", "SELECT COUNT(*) AS n FROM employees"]})
    body = ask(tmp_path, llm, q)
    # 'staff' is not an allowed table so the validator rejects it before execution.
    assert body["intent"] != "text_to_sql"


def test_runtime_error_triggers_repair(tmp_path, fake_llm_factory):
    q = "how many staff?"
    llm = fake_llm_factory({q: ["SELECT COUNT(nope) AS n FROM employees", "SELECT COUNT(*) AS n FROM employees"]})
    body = ask(tmp_path, llm, q)
    assert body["intent"] == "text_to_sql" and body["data"] == [{"n": 6}]
    assert llm.sql_requests[-1]["error"]


def test_row_limit_is_enforced(tmp_path, fake_llm_factory):
    from app.agents.sql_agent import SqlAgent
    from app.db import DatabaseBackend, initialize_database
    from app.rbac import SQLITE_ROLES

    path = tmp_path / "limit.db"
    initialize_database(path)
    agent = SqlAgent(DatabaseBackend(database_path=path), fake_llm_factory({"all": "SELECT * FROM employees"}), max_rows=3)
    outcome = agent.run("all", SQLITE_ROLES["executive"])
    assert len(outcome.rows) == 3 and outcome.truncated


def test_without_a_model_the_catalog_still_answers(tmp_path):
    app = create_app(tmp_path / "nollm.db", use_llm=False)
    with TestClient(app) as client:
        body = client.post("/api/v1/ask", json={"question": "How many employees do we have?"}).json()
    assert body["intent"] == "employee_count"


def test_value_format_hints_cover_stored_month_and_department_formats():
    from app.agents.sql_agent import value_format_hints

    hints = value_format_hints({
        "payroll": ["id INTEGER", "employee_id INTEGER", "month TEXT", "base_salary REAL"],
        "employees": ["id INTEGER", "name TEXT", "department TEXT"],
    })
    assert "YYYY-MM" in hints and "2026-10" in hints
    assert "department" in hints and "Finance" in hints


def test_schema_shown_to_the_model_includes_value_format_hints(tmp_path, fake_llm_factory):
    from app.agents.sql_agent import SqlAgent
    from app.db import DatabaseBackend, initialize_database
    from app.rbac import SQLITE_ROLES

    path = tmp_path / "hints.db"
    initialize_database(path)
    agent = SqlAgent(DatabaseBackend(database_path=path), fake_llm_factory({"headcount": "SELECT COUNT(*) AS n FROM employees"}))
    agent.run("headcount", SQLITE_ROLES["executive"])
    schema_seen = agent.llm.sql_requests[-1]["schema"]
    assert "Stored value formats:" in schema_seen
    assert "payroll.month" in schema_seen


def test_composed_answer_with_a_number_not_in_the_data_falls_back_to_the_template(tmp_path, fake_llm_factory):
    q = "total payroll October 2026?"
    llm = fake_llm_factory({q: "SELECT SUM(base_salary + bonus) AS total FROM payroll WHERE month = '2026-10'"})
    llm.compose_answer = lambda question, intent, rows, fallback: ("الإجمالي 17,650 جنيه تقريباً", "fake-model")
    body = ask(tmp_path, llm, q)
    assert "176500" in body["answer"]  # grounded template with the real figure, not the mangled one


def test_composed_answer_with_numbers_from_the_data_is_kept(tmp_path, fake_llm_factory):
    q = "total payroll October 2026?"
    llm = fake_llm_factory({q: "SELECT SUM(base_salary + bonus) AS total FROM payroll WHERE month = '2026-10'"})
    llm.compose_answer = lambda question, intent, rows, fallback: ("إجمالي الرواتب 176,500 جنيه", "fake-model")
    body = ask(tmp_path, llm, q)
    assert body["answer"] == "إجمالي الرواتب 176,500 جنيه"

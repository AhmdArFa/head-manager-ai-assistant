from fastapi.testclient import TestClient

from app.main import create_app

KEYS = {"k-aff": "employee_affairs", "k-hr": "hr", "k-fin": "finance", "k-ceo": "executive"}


def client_for(tmp_path):
    return TestClient(create_app(tmp_path / "dash.db", api_keys=KEYS, use_llm=False))


def test_dashboard_sections_and_numbers_for_executive(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-ceo"}).json()
    by_key = {s["key"]: s for s in body["sections"]}
    assert by_key["open_tasks"]["note"] == "3 مهمة مفتوحة أو جارية"
    titles = [r["title"] for r in by_key["open_tasks"]["rows"]]
    assert "Review API access controls" in titles
    assert sum(r["project_count"] for r in by_key["projects"]["rows"]) == 3
    expenses = {r["department"]: r["total_expenses"] for r in by_key["expenses"]["rows"]}
    assert expenses == {"Engineering": 16700.0, "Finance": 9000.0, "Sales": 6800.0, "Operations": 1750.0}
    assert by_key["payroll"]["rows"][0]["total_payroll"] == 176500.0
    assert sum(r["employee_count"] for r in by_key["headcount"]["rows"]) == 6
    for section in body["sections"]:
        assert section["source"]["row_count"] == len(section["rows"])


def test_dashboard_is_role_scoped(tmp_path):
    with client_for(tmp_path) as client:
        fin = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-fin"}).json()
        aff = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-aff"}).json()
    fin_keys = {s["key"] for s in fin["sections"]}
    assert "expenses" in fin_keys and "payroll" in fin_keys and "open_tasks" not in fin_keys
    assert {s["key"] for s in aff["sections"]} == {"headcount"}


def test_dashboard_requires_a_key_when_keys_are_configured(tmp_path):
    with client_for(tmp_path) as client:
        assert client.get("/api/v1/dashboard").status_code == 401


def test_department_report_is_grounded_in_real_rows(tmp_path):
    with client_for(tmp_path) as client:
        body = client.post("/api/v1/ask", json={"question": "اعملي تقرير عن قسم الهندسة"}, headers={"X-API-Key": "k-ceo"}).json()
    assert body["agent"] == "report_agent" and body["intent"] == "report"
    answer = body["answer"]
    assert "Engineering" in answer and "الموظفين (3)" in answer
    assert "Nour Hassan" in answer and "Customer Portal" in answer
    assert "16,700" in answer  # 12,500 + 4,200
    assert "96,000" in answer  # payroll: 34000+30000+32000
    query_ids = {s["query_id"] for s in body["sources"]}
    assert {"report_employees", "report_projects", "report_tasks", "report_expenses", "report_payroll"} <= query_ids


def test_report_respects_role_restrictions(tmp_path):
    with client_for(tmp_path) as client:
        fin = client.post("/api/v1/ask", json={"question": "تقرير عن قسم المالية"}, headers={"X-API-Key": "k-fin"}).json()
    assert fin["intent"] == "report"
    # finance sees employee names but no titles, and no tasks
    assert "Karim Samir" in fin["answer"] and "Financial Analyst" not in fin["answer"]
    assert "المهام" not in fin["answer"]
    query_ids = {s["query_id"] for s in fin["sources"]}
    assert "report_tasks" not in query_ids and "report_expenses" in query_ids


def test_company_wide_report(tmp_path):
    with client_for(tmp_path) as client:
        body = client.post("/api/v1/ask", json={"question": "عايز تقرير عام عن الشركة"}, headers={"X-API-Key": "k-ceo"}).json()
    assert body["intent"] == "report"
    for dept in ("Engineering", "Operations", "Sales", "Finance"):
        assert dept in body["answer"]


def test_report_request_without_a_sector_falls_through(tmp_path):
    with client_for(tmp_path) as client:
        body = client.post("/api/v1/ask", json={"question": "اعملي تقرير"}, headers={"X-API-Key": "k-ceo"}).json()
    assert body["intent"] != "report"

"""Role panel charts and the Arabic/English panel language."""

from fastapi.testclient import TestClient

from app.main import create_app


def client(tmp_path, **kwargs):
    return TestClient(create_app(tmp_path / "app.db", use_llm=False, **kwargs))


def chart_keys(panel):
    return [c["key"] for c in (panel or {}).get("charts", [])]


def test_executive_panel_has_expenses_and_headcount_charts(tmp_path):
    with client(tmp_path) as c:
        panel = c.get("/api/v1/dashboard").json()["panel"]
    assert chart_keys(panel) == ["expenses_by_month", "headcount_by_department"]
    for chart in panel["charts"]:
        assert chart["kind"] == "bar"
        assert len(chart["labels"]) == len(chart["values"]) > 0
        assert chart["source"]["row_count"] == len(chart["labels"])


def test_each_role_gets_its_own_chart(tmp_path):
    with client(tmp_path, api_keys={"k-fin": "finance", "k-hr": "hr", "k-aff": "employee_affairs"}) as c:
        finance = c.get("/api/v1/dashboard", headers={"X-API-Key": "k-fin"}).json()["panel"]
        hr = c.get("/api/v1/dashboard", headers={"X-API-Key": "k-hr"}).json()["panel"]
        affairs = c.get("/api/v1/dashboard", headers={"X-API-Key": "k-aff"}).json()["panel"]
    assert chart_keys(finance) == ["expenses_by_month"]
    assert chart_keys(hr) == ["headcount_by_department"]
    assert chart_keys(affairs) == ["headcount_by_department"]


def test_chart_values_match_real_data(tmp_path):
    with client(tmp_path) as c:
        panel = c.get("/api/v1/dashboard").json()["panel"]
    headcount = next(c for c in panel["charts"] if c["key"] == "headcount_by_department")
    total = sum(headcount["values"])
    headcount_section = next(s for s in client_sections(tmp_path) if s["key"] == "headcount")
    assert total == sum(int(r["employee_count"]) for r in headcount_section["rows"])


def client_sections(tmp_path):
    with TestClient(create_app(tmp_path / "app.db", use_llm=False)) as c:
        return c.get("/api/v1/dashboard").json()["sections"]


def test_dashboard_english_language(tmp_path):
    with client(tmp_path) as c:
        body = c.get("/api/v1/dashboard?lang=en").json()
    panel = body["panel"]
    assert panel["title"] == "Executive Management panel"
    assert panel["role_label"] == "Executive Management"
    titles = {s["title"] for s in body["sections"]}
    assert "Headcount by department" in titles
    chart_titles = {c["title"] for c in panel["charts"]}
    assert chart_titles == {"Expenses over months", "Employees by department"}
    labels = {h["label"] for h in panel["headline"]}
    assert "Employees" in labels


def test_dashboard_defaults_to_arabic(tmp_path):
    with client(tmp_path) as c:
        body = c.get("/api/v1/dashboard").json()
    assert body["panel"]["title"] == "لوحة الإدارة التنفيذية"
    chart_titles = {c["title"] for c in body["panel"]["charts"]}
    assert "المصروفات عبر الشهور" in chart_titles

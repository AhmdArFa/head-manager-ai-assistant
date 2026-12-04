"""Role panels: each role's dashboard leads with the metrics of its scope.

All numbers must come from real role-scoped queries (or the approval store),
and the headline stats must agree with the section rows they summarise.
"""
from fastapi.testclient import TestClient

from app.main import create_app

KEYS = {"k-fin": "finance", "k-hr": "hr", "k-aff": "employee_affairs", "k-ceo": "executive"}


def client_for(tmp_path):
    return TestClient(create_app(tmp_path / "panel.db", api_keys=KEYS, use_llm=False))


def section_keys(body):
    return [s["key"] for s in body["sections"]]


def headline_map(body):
    return {s["key"]: s["value"] for s in body["panel"]["headline"]}


def test_executive_panel_covers_everything_with_headline(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-ceo"}).json()
    assert body["panel"]["title"] == "لوحة الإدارة التنفيذية"
    assert body["panel"]["role_label"] == "الإدارة التنفيذية"
    for key in ("pending_approvals", "open_tasks", "projects", "expenses", "payroll", "headcount"):
        assert key in section_keys(body)
    headline = headline_map(body)
    assert headline["employees"] == 6
    assert headline["projects"] == 3
    assert headline["open_tasks"] == 3
    assert headline["pending_approvals"] == 0


def test_finance_panel_focuses_on_money(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-fin"}).json()
    assert body["panel"]["title"] == "لوحة المالية"
    keys = section_keys(body)
    assert keys[0] == "pending_financial_approvals"
    assert "expenses" in keys and "payroll" in keys and "projects" in keys
    assert "open_tasks" not in keys and "headcount" not in keys
    headline = headline_map(body)
    assert headline["expenses"] == 34250.0  # 16700 + 9000 + 6800 + 1750
    assert headline["payroll"] == 176500.0
    assert headline["pending_approvals"] == 0
    # finance projects are row-filtered to Finance-owned ones by RBAC
    projects = next(s for s in body["sections"] if s["key"] == "projects")
    assert sum(r["project_count"] for r in projects["rows"]) == 1
    assert projects["note"] == "1 مشروع مملوك للمالية"


def test_hr_panel_focuses_on_people_and_decisions(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-hr"}).json()
    assert body["panel"]["title"] == "لوحة الموارد البشرية"
    keys = section_keys(body)
    assert keys[0] == "pending_approvals"
    assert "headcount" in keys and "open_tasks" in keys and "payroll" in keys
    headline = headline_map(body)
    assert headline["employees"] == 6
    assert headline["leave_requests"] == 0


def test_employee_affairs_panel_is_headcount_only(tmp_path):
    with client_for(tmp_path) as client:
        body = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-aff"}).json()
    assert body["panel"]["title"] == "لوحة شؤون الموظفين"
    assert section_keys(body) == ["headcount"]
    headline = headline_map(body)
    assert headline["employees"] == 6
    assert headline["departments"] == 4


def test_panels_track_pending_approvals_per_role(tmp_path):
    with client_for(tmp_path) as client:
        client.post("/api/v1/ask", json={"question": "عايز أقدم طلب إجازة 3 أيام"},
                    headers={"X-API-Key": "k-aff"})
        client.post("/api/v1/ask", json={"question": "طلب اعتماد مصروف 500 جنيه"},
                    headers={"X-API-Key": "k-aff"})

        hr = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-hr"}).json()
        hr_pending = next(s for s in hr["sections"] if s["key"] == "pending_approvals")
        assert hr_pending["source"]["row_count"] == 2
        assert len(hr_pending["rows"]) == 2
        assert {r["kind"] for r in hr_pending["rows"]} == {"طلب إجازة", "اعتماد مصروف"}
        assert headline_map(hr)["pending_approvals"] == 2
        assert headline_map(hr)["leave_requests"] == 1

        fin = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-fin"}).json()
        fin_pending = next(s for s in fin["sections"] if s["key"] == "pending_financial_approvals")
        assert len(fin_pending["rows"]) == 1
        assert fin_pending["rows"][0]["kind"] == "اعتماد مصروف"
        assert headline_map(fin)["pending_approvals"] == 1

        # employee_affairs never sees other people's requests on its panel
        aff = client.get("/api/v1/dashboard", headers={"X-API-Key": "k-aff"}).json()
        assert section_keys(aff) == ["headcount"]


def test_open_demo_mode_gets_the_executive_panel(tmp_path):
    app = create_app(tmp_path / "open.db", use_llm=False)
    with TestClient(app) as client:
        body = client.get("/api/v1/dashboard").json()
    assert body["role"] == "executive"
    assert body["panel"]["title"] == "لوحة الإدارة التنفيذية"


def test_every_section_row_count_matches_its_rows(tmp_path):
    with client_for(tmp_path) as client:
        for key in KEYS:
            body = client.get("/api/v1/dashboard", headers={"X-API-Key": key}).json()
            for section in body["sections"]:
                assert section["source"]["row_count"] == len(section["rows"])

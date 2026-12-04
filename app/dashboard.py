"""Role panels: each role opens on the numbers that matter to it.

Every section is a real read-only query through the caller's restricted access
(or, for approvals, a read from the approval store under the same rules the
approvals API applies). Sections the role cannot read are never shown, so the
panel never displays a number with no query behind it. The headline stats are
derived from the same section rows, never computed separately.

Each panel also carries at least one chart built from the same role-scoped
queries, and every label is available in Arabic (default) and English.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.agents.approval_agent import (
    KIND_LABELS,
    ROLE_LABELS,
    ApprovalStore,
    present,
)
from app.db import DatabaseBackend
from app.rbac import Role
from app.schemas import DashboardSection, HeadlineStat, PanelChart, RolePanel

FINANCIAL_KINDS = ("expense_approval", "purchase_approval")
LEAVE_KIND = "leave_request"

ROLE_LABELS_EN = {
    "hr": "Human Resources",
    "executive": "Executive Management",
    "employee_affairs": "Employee Affairs",
    "finance": "Finance",
}

# The sections each role's panel leads with, in display order. Executive sees
# everything; each other role sees the metrics its scope is about.
PANEL_SECTIONS: dict[str, tuple[str, ...]] = {
    "executive": ("pending_approvals", "open_tasks", "projects", "expenses", "payroll", "headcount"),
    "hr": ("pending_approvals", "headcount", "open_tasks", "projects", "payroll"),
    "finance": ("pending_financial_approvals", "expenses", "payroll", "projects"),
    "employee_affairs": ("headcount",),
}
DEFAULT_SECTIONS = ("open_tasks", "projects", "expenses", "payroll", "headcount")

# The charts each role's panel shows, fed by the same role-scoped queries.
PANEL_CHARTS: dict[str, tuple[str, ...]] = {
    "executive": ("expenses_by_month", "headcount_by_department"),
    "hr": ("headcount_by_department",),
    "finance": ("expenses_by_month",),
    "employee_affairs": ("headcount_by_department",),
}


def _tr(lang: str, ar: str, en: str) -> str:
    return en if lang == "en" else ar


def _section(key: str, title: str, rows: list[dict[str, Any]], table: str, query_id: str, note: str = "") -> DashboardSection:
    return DashboardSection(
        key=key, title=title, rows=rows, note=note,
        source={"table": table, "query_id": query_id, "row_count": len(rows)},
    )


def _approval_rows(approvals) -> list[dict[str, Any]]:
    rows = []
    for approval in approvals:
        row = {k: v for k, v in present(approval).items() if v is not None}
        rows.append(row)
    return rows


def build_dashboard(
    db: DatabaseBackend,
    role: Role,
    backend_type: str,
    approval_store: ApprovalStore | None = None,
    lang: str = "ar",
) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sections: list[DashboardSection] = []
    role_label = _tr(lang, ROLE_LABELS.get(role.name, role.name), ROLE_LABELS_EN.get(role.name, role.name))

    if backend_type != "sqlite":
        return {
            "role": role.name,
            "generated_at": generated_at,
            "backend": backend_type,
            "panel": None,
            "sections": [
                DashboardSection(
                    key="unavailable", title=_tr(lang, "الملخص اليومي", "Daily brief"),
                    rows=[], note=_tr(
                        lang,
                        "الملخص اليومي متاح حالياً على قاعدة البيانات التجريبية (SQLite) بس.",
                        "The daily brief is currently available on the demo database (SQLite) only.",
                    ),
                    source=None,
                ).model_dump()
            ],
        }

    def run(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        rows, _ = db.execute_scoped(sql, role, params)
        return rows

    def build_section(key: str) -> DashboardSection | None:
        if key == "pending_approvals":
            if approval_store is None or role.name not in ("hr", "executive"):
                return None
            pending = approval_store.list(status="pending")
            rows = _approval_rows(pending)
            return _section(
                "pending_approvals", _tr(lang, "طلبات بانتظار قرارك", "Requests awaiting your decision"),
                rows, "approvals", "dashboard_pending_approvals",
                note=_tr(lang, f"{len(rows)} طلب معلق", f"{len(rows)} pending request(s)") if rows
                else _tr(lang, "مفيش طلبات معلقة، كله متقرر.", "No pending requests; everything is decided."),
            )
        if key == "pending_financial_approvals":
            if approval_store is None:
                return None
            pending = [a for a in approval_store.list(status="pending") if a.kind in FINANCIAL_KINDS]
            rows = _approval_rows(pending)
            return _section(
                "pending_financial_approvals", _tr(lang, "اعتمادات مالية معلقة", "Pending financial approvals"),
                rows, "approvals", "dashboard_pending_financial_approvals",
                note=_tr(lang, f"{len(rows)} اعتماد مالي معلق", f"{len(rows)} pending financial approval(s)") if rows
                else _tr(lang, "مفيش اعتمادات مالية معلقة.", "No pending financial approvals."),
            )
        if key == "open_tasks":
            if not role.can_read_table("tasks"):
                return None
            sql = (
                "SELECT t.title AS title, t.status AS status, e.name AS assigned_to "
                "FROM tasks t LEFT JOIN employees e ON t.assigned_to = e.id "
                "WHERE t.status IN ('open', 'in_progress') ORDER BY t.id"
                if role.can_read_table("employees")
                else "SELECT title, status FROM tasks WHERE status IN ('open', 'in_progress') ORDER BY id"
            )
            rows = run(sql)
            return _section(
                "open_tasks", _tr(lang, "مهام مفتوحة تحتاج متابعة", "Open tasks to follow up"),
                rows, "tasks", "dashboard_open_tasks",
                note=_tr(lang, f"{len(rows)} مهمة مفتوحة أو جارية", f"{len(rows)} open or in-progress task(s)") if rows
                else _tr(lang, "مفيش مهام مفتوحة، كله تمام.", "No open tasks; all clear."),
            )
        if key == "projects":
            if not role.can_read_table("projects"):
                return None
            sql = "SELECT status, COUNT(*) AS project_count FROM projects GROUP BY status ORDER BY project_count DESC"
            rows = run(sql)
            total = sum(int(r["project_count"]) for r in rows)
            note = (
                _tr(lang, f"{total} مشروع إجمالاً", f"{total} projects in total")
                if role.name != "finance"
                else _tr(lang, f"{total} مشروع مملوك للمالية", f"{total} projects owned by Finance")
            )
            return _section("projects", _tr(lang, "حالة المشاريع", "Project status"), rows, "projects",
                            "dashboard_projects", note=note)
        if key == "expenses":
            if not role.can_read_table("expenses"):
                return None
            sql = (
                "SELECT department, SUM(amount) AS total_expenses FROM expenses "
                "GROUP BY department ORDER BY total_expenses DESC"
            )
            rows = run(sql)
            total = sum(float(r["total_expenses"]) for r in rows)
            return _section(
                "expenses", _tr(lang, "المصروفات المسجلة لكل قسم", "Recorded expenses per department"),
                rows, "expenses", "dashboard_expenses",
                note=_tr(lang, f"الإجمالي {total:,.0f} جنيه", f"Total {total:,.0f} EGP"),
            )
        if key == "payroll":
            if not role.can_read_table("payroll"):
                return None
            sql = (
                "SELECT month, SUM(base_salary + bonus) AS total_payroll FROM payroll "
                "WHERE month = (SELECT MAX(month) FROM payroll) GROUP BY month"
            )
            rows = run(sql)
            note = (
                _tr(lang, f"إجمالي {float(rows[0]['total_payroll']):,.0f} جنيه عن {rows[0]['month']}",
                    f"Total {float(rows[0]['total_payroll']):,.0f} EGP for {rows[0]['month']}")
                if rows else ""
            )
            return _section("payroll", _tr(lang, "رواتب أحدث شهر", "Latest month payroll"), rows, "payroll",
                            "dashboard_payroll", note=note)
        if key == "headcount":
            if not role.can_read_table("employees"):
                return None
            sql = "SELECT department, COUNT(*) AS employee_count FROM employees GROUP BY department ORDER BY employee_count DESC"
            rows = run(sql)
            total = sum(int(r["employee_count"]) for r in rows)
            return _section(
                "headcount", _tr(lang, "توزيع الموظفين على الأقسام", "Headcount by department"),
                rows, "employees", "dashboard_headcount",
                note=_tr(lang, f"{total} موظف إجمالاً", f"{total} employees in total"),
            )
        return None

    def build_chart(key: str) -> PanelChart | None:
        if key == "expenses_by_month":
            if not role.can_read_table("expenses"):
                return None
            sql = (
                "SELECT substr(expense_date, 1, 7) AS month, SUM(amount) AS total "
                "FROM expenses GROUP BY month ORDER BY month"
            )
            rows = run(sql)
            if not rows:
                return None
            return PanelChart(
                key=key,
                title=_tr(lang, "المصروفات عبر الشهور", "Expenses over months"),
                kind="bar",
                labels=[str(r["month"]) for r in rows],
                values=[float(r["total"]) for r in rows],
                unit=_tr(lang, "جنيه", "EGP"),
                source={"table": "expenses", "query_id": "chart_expenses_by_month", "row_count": len(rows)},
            )
        if key == "headcount_by_department":
            if not role.can_read_table("employees"):
                return None
            sql = "SELECT department, COUNT(*) AS n FROM employees GROUP BY department ORDER BY n DESC"
            rows = run(sql)
            if not rows:
                return None
            return PanelChart(
                key=key,
                title=_tr(lang, "الموظفين حسب القسم", "Employees by department"),
                kind="bar",
                labels=[str(r["department"]) for r in rows],
                values=[int(r["n"]) for r in rows],
                unit=_tr(lang, "موظف", "employees"),
                source={"table": "employees", "query_id": "chart_headcount_by_department", "row_count": len(rows)},
            )
        return None

    order = PANEL_SECTIONS.get(role.name, DEFAULT_SECTIONS)
    for key in order:
        section = build_section(key)
        if section is not None:
            sections.append(section)

    charts: list[PanelChart] = []
    for key in PANEL_CHARTS.get(role.name, ()):
        chart = build_chart(key)
        if chart is not None:
            charts.append(chart)

    if not sections:
        sections.append(DashboardSection(
            key="no_access", title=_tr(lang, "الملخص اليومي", "Daily brief"), rows=[],
            note=_tr(
                lang,
                f"صلاحيتك ({role_label}) مش بتعرض أي قسم من الملخص اليومي.",
                f"Your role ({role_label}) does not expose any daily brief section.",
            ), source=None,
        ))

    panel = RolePanel(
        key=role.name,
        title=_tr(lang, f"لوحة {role_label}", f"{role_label} panel"),
        role_label=role_label,
        headline=_headline(role.name, sections, lang),
        charts=charts,
    )

    return {
        "role": role.name,
        "generated_at": generated_at,
        "backend": backend_type,
        "panel": panel.model_dump(),
        "sections": [s.model_dump() for s in sections],
    }


def _headline(role_name: str, sections: list[DashboardSection], lang: str = "ar") -> list[HeadlineStat]:
    """Top-line numbers for the panel, derived from the same section rows."""
    by_key = {s.key: s for s in sections}

    def total(section_key: str, column: str) -> float:
        return sum(float(r[column]) for r in by_key[section_key].rows)

    stats: dict[str, HeadlineStat] = {}
    if "headcount" in by_key:
        stats["employees"] = HeadlineStat(
            key="employees", label=_tr(lang, "عدد الموظفين", "Employees"),
            value=int(total("headcount", "employee_count")),
        )
    if "projects" in by_key:
        stats["projects"] = HeadlineStat(
            key="projects", label=_tr(lang, "عدد المشاريع", "Projects"),
            value=int(total("projects", "project_count")),
        )
    if "open_tasks" in by_key:
        stats["open_tasks"] = HeadlineStat(
            key="open_tasks", label=_tr(lang, "مهام مفتوحة", "Open tasks"),
            value=len(by_key["open_tasks"].rows),
        )
    if "expenses" in by_key:
        stats["expenses"] = HeadlineStat(
            key="expenses", label=_tr(lang, "إجمالي المصروفات (جنيه)", "Total expenses (EGP)"),
            value=total("expenses", "total_expenses"),
        )
    if "payroll" in by_key and by_key["payroll"].rows:
        month = by_key["payroll"].rows[0]["month"]
        stats["payroll"] = HeadlineStat(
            key="payroll", label=_tr(lang, f"رواتب {month} (جنيه)", f"Payroll {month} (EGP)"),
            value=float(by_key["payroll"].rows[0]["total_payroll"]),
        )
    approvals_section = by_key.get("pending_approvals") or by_key.get("pending_financial_approvals")
    if approvals_section is not None:
        stats["pending_approvals"] = HeadlineStat(
            key="pending_approvals", label=_tr(lang, "طلبات معلقة", "Pending requests"),
            value=len(approvals_section.rows),
        )
        if role_name == "hr":
            leave = sum(1 for r in approvals_section.rows if r.get("kind") == KIND_LABELS[LEAVE_KIND])
            stats["leave_requests"] = HeadlineStat(
                key="leave_requests", label=_tr(lang, "طلبات إجازة معلقة", "Pending leave requests"), value=leave,
            )
    if role_name == "employee_affairs" and "headcount" in by_key:
        stats["departments"] = HeadlineStat(
            key="departments", label=_tr(lang, "عدد الأقسام", "Departments"),
            value=len(by_key["headcount"].rows),
        )

    order = {
        "executive": ("employees", "projects", "open_tasks", "pending_approvals"),
        "hr": ("employees", "open_tasks", "pending_approvals", "leave_requests"),
        "finance": ("expenses", "payroll", "pending_approvals"),
        "employee_affairs": ("employees", "departments"),
    }.get(role_name, tuple(stats))
    return [stats[key] for key in order if key in stats]

"""Daily brief: the day's key items at a glance, role-scoped like everything else.

Every section is a real read-only query through the caller's restricted access.
Sections the role cannot read are marked unavailable instead of hidden, so the
panel never shows a number with no query behind it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.db import DatabaseBackend
from app.rbac import Role
from app.schemas import DashboardSection


def _section(key: str, title: str, rows: list[dict[str, Any]], table: str, query_id: str, note: str = "") -> DashboardSection:
    return DashboardSection(
        key=key, title=title, rows=rows, note=note,
        source={"table": table, "query_id": query_id, "row_count": len(rows)},
    )


def build_dashboard(db: DatabaseBackend, role: Role, backend_type: str) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sections: list[DashboardSection] = []

    if backend_type != "sqlite":
        return {
            "role": role.name,
            "generated_at": generated_at,
            "backend": backend_type,
            "sections": [
                DashboardSection(
                    key="unavailable", title="الملخص اليومي",
                    rows=[], note="الملخص اليومي متاح حالياً على قاعدة البيانات التجريبية (SQLite) بس.",
                    source=None,
                )
            ],
        }

    def run(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        rows, _ = db.execute_scoped(sql, role, params)
        return rows

    # 1. Open work items first - what needs attention today.
    if role.can_read_table("tasks"):
        sql = (
            "SELECT t.title AS title, t.status AS status, e.name AS assigned_to "
            "FROM tasks t LEFT JOIN employees e ON t.assigned_to = e.id "
            "WHERE t.status IN ('open', 'in_progress') ORDER BY t.id"
            if role.can_read_table("employees")
            else "SELECT title, status FROM tasks WHERE status IN ('open', 'in_progress') ORDER BY id"
        )
        rows = run(sql)
        sections.append(_section(
            "open_tasks", "مهام مفتوحة تحتاج متابعة", rows, "tasks", "dashboard_open_tasks",
            note=f"{len(rows)} مهمة مفتوحة أو جارية" if rows else "مفيش مهام مفتوحة، كله تمام.",
        ))

    # 2. Projects by status.
    if role.can_read_table("projects"):
        sql = "SELECT status, COUNT(*) AS project_count FROM projects GROUP BY status ORDER BY project_count DESC"
        rows = run(sql)
        total = sum(int(r["project_count"]) for r in rows)
        sections.append(_section(
            "projects", "حالة المشاريع", rows, "projects", "dashboard_projects",
            note=f"{total} مشروع إجمالاً",
        ))

    # 3. Money out: expenses by department.
    if role.can_read_table("expenses"):
        sql = (
            "SELECT department, SUM(amount) AS total_expenses FROM expenses "
            "GROUP BY department ORDER BY total_expenses DESC"
        )
        rows = run(sql)
        total = sum(float(r["total_expenses"]) for r in rows)
        sections.append(_section(
            "expenses", "المصروفات المسجلة لكل قسم", rows, "expenses", "dashboard_expenses",
            note=f"الإجمالي {total:,.0f} جنيه",
        ))

    # 4. Payroll for the latest month.
    if role.can_read_table("payroll"):
        sql = (
            "SELECT month, SUM(base_salary + bonus) AS total_payroll FROM payroll "
            "WHERE month = (SELECT MAX(month) FROM payroll) GROUP BY month"
        )
        rows = run(sql)
        note = f"إجمالي {float(rows[0]['total_payroll']):,.0f} جنيه عن {rows[0]['month']}" if rows else ""
        sections.append(_section("payroll", "رواتب أحدث شهر", rows, "payroll", "dashboard_payroll", note=note))

    # 5. Headcount.
    if role.can_read_table("employees"):
        sql = "SELECT department, COUNT(*) AS employee_count FROM employees GROUP BY department ORDER BY employee_count DESC"
        rows = run(sql)
        total = sum(int(r["employee_count"]) for r in rows)
        sections.append(_section(
            "headcount", "توزيع الموظفين على الأقسام", rows, "employees", "dashboard_headcount",
            note=f"{total} موظف إجمالاً",
        ))

    if not sections:
        sections.append(DashboardSection(
            key="no_access", title="الملخص اليومي", rows=[],
            note=f"صلاحيتك ({role.name}) مش بتعرض أي قسم من الملخص اليومي.", source=None,
        ))

    return {
        "role": role.name,
        "generated_at": generated_at,
        "backend": backend_type,
        "sections": [s.model_dump() for s in sections],
    }

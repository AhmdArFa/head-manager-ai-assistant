"""Role panels: each role opens on the numbers that matter to it.

Every section is a real read-only query through the caller's restricted access
(or, for approvals, a read from the approval store under the same rules the
approvals API applies). Sections the role cannot read are never shown, so the
panel never displays a number with no query behind it. The headline stats are
derived from the same section rows, never computed separately.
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
from app.schemas import DashboardSection, HeadlineStat, RolePanel

FINANCIAL_KINDS = ("expense_approval", "purchase_approval")
LEAVE_KIND = "leave_request"

# The sections each role's panel leads with, in display order. Executive sees
# everything; each other role sees the metrics its scope is about.
PANEL_SECTIONS: dict[str, tuple[str, ...]] = {
    "executive": ("pending_approvals", "open_tasks", "projects", "expenses", "payroll", "headcount"),
    "hr": ("pending_approvals", "headcount", "open_tasks", "projects", "payroll"),
    "finance": ("pending_financial_approvals", "expenses", "payroll", "projects"),
    "employee_affairs": ("headcount",),
}
DEFAULT_SECTIONS = ("open_tasks", "projects", "expenses", "payroll", "headcount")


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
) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sections: list[DashboardSection] = []
    role_label = ROLE_LABELS.get(role.name, role.name)

    if backend_type != "sqlite":
        return {
            "role": role.name,
            "generated_at": generated_at,
            "backend": backend_type,
            "panel": None,
            "sections": [
                DashboardSection(
                    key="unavailable", title="الملخص اليومي",
                    rows=[], note="الملخص اليومي متاح حالياً على قاعدة البيانات التجريبية (SQLite) بس.",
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
                "pending_approvals", "طلبات بانتظار قرارك", rows, "approvals", "dashboard_pending_approvals",
                note=f"{len(rows)} طلب معلق" if rows else "مفيش طلبات معلقة، كله متقرر.",
            )
        if key == "pending_financial_approvals":
            if approval_store is None:
                return None
            pending = [a for a in approval_store.list(status="pending") if a.kind in FINANCIAL_KINDS]
            rows = _approval_rows(pending)
            return _section(
                "pending_financial_approvals", "اعتمادات مالية معلقة", rows, "approvals",
                "dashboard_pending_financial_approvals",
                note=f"{len(rows)} اعتماد مالي معلق" if rows else "مفيش اعتمادات مالية معلقة.",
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
                "open_tasks", "مهام مفتوحة تحتاج متابعة", rows, "tasks", "dashboard_open_tasks",
                note=f"{len(rows)} مهمة مفتوحة أو جارية" if rows else "مفيش مهام مفتوحة، كله تمام.",
            )
        if key == "projects":
            if not role.can_read_table("projects"):
                return None
            sql = "SELECT status, COUNT(*) AS project_count FROM projects GROUP BY status ORDER BY project_count DESC"
            rows = run(sql)
            total = sum(int(r["project_count"]) for r in rows)
            note = f"{total} مشروع إجمالاً" if role.name != "finance" else f"{total} مشروع مملوك للمالية"
            return _section("projects", "حالة المشاريع", rows, "projects", "dashboard_projects", note=note)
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
                "expenses", "المصروفات المسجلة لكل قسم", rows, "expenses", "dashboard_expenses",
                note=f"الإجمالي {total:,.0f} جنيه",
            )
        if key == "payroll":
            if not role.can_read_table("payroll"):
                return None
            sql = (
                "SELECT month, SUM(base_salary + bonus) AS total_payroll FROM payroll "
                "WHERE month = (SELECT MAX(month) FROM payroll) GROUP BY month"
            )
            rows = run(sql)
            note = f"إجمالي {float(rows[0]['total_payroll']):,.0f} جنيه عن {rows[0]['month']}" if rows else ""
            return _section("payroll", "رواتب أحدث شهر", rows, "payroll", "dashboard_payroll", note=note)
        if key == "headcount":
            if not role.can_read_table("employees"):
                return None
            sql = "SELECT department, COUNT(*) AS employee_count FROM employees GROUP BY department ORDER BY employee_count DESC"
            rows = run(sql)
            total = sum(int(r["employee_count"]) for r in rows)
            return _section(
                "headcount", "توزيع الموظفين على الأقسام", rows, "employees", "dashboard_headcount",
                note=f"{total} موظف إجمالاً",
            )
        return None

    order = PANEL_SECTIONS.get(role.name, DEFAULT_SECTIONS)
    for key in order:
        section = build_section(key)
        if section is not None:
            sections.append(section)

    if not sections:
        sections.append(DashboardSection(
            key="no_access", title="الملخص اليومي", rows=[],
            note=f"صلاحيتك ({role_label}) مش بتعرض أي قسم من الملخص اليومي.", source=None,
        ))

    panel = RolePanel(
        key=role.name,
        title=f"لوحة {role_label}",
        role_label=role_label,
        headline=_headline(role.name, sections),
    )

    return {
        "role": role.name,
        "generated_at": generated_at,
        "backend": backend_type,
        "panel": panel.model_dump(),
        "sections": [s.model_dump() for s in sections],
    }


def _headline(role_name: str, sections: list[DashboardSection]) -> list[HeadlineStat]:
    """Top-line numbers for the panel, derived from the same section rows."""
    by_key = {s.key: s for s in sections}

    def total(section_key: str, column: str) -> float:
        return sum(float(r[column]) for r in by_key[section_key].rows)

    stats: dict[str, HeadlineStat] = {}
    if "headcount" in by_key:
        stats["employees"] = HeadlineStat(key="employees", label="عدد الموظفين", value=int(total("headcount", "employee_count")))
    if "projects" in by_key:
        stats["projects"] = HeadlineStat(key="projects", label="عدد المشاريع", value=int(total("projects", "project_count")))
    if "open_tasks" in by_key:
        stats["open_tasks"] = HeadlineStat(key="open_tasks", label="مهام مفتوحة", value=len(by_key["open_tasks"].rows))
    if "expenses" in by_key:
        stats["expenses"] = HeadlineStat(key="expenses", label="إجمالي المصروفات (جنيه)", value=total("expenses", "total_expenses"))
    if "payroll" in by_key and by_key["payroll"].rows:
        stats["payroll"] = HeadlineStat(
            key="payroll", label=f"رواتب {by_key['payroll'].rows[0]['month']} (جنيه)",
            value=float(by_key["payroll"].rows[0]["total_payroll"]),
        )
    approvals_section = by_key.get("pending_approvals") or by_key.get("pending_financial_approvals")
    if approvals_section is not None:
        stats["pending_approvals"] = HeadlineStat(
            key="pending_approvals", label="طلبات معلقة", value=len(approvals_section.rows),
        )
        if role_name == "hr":
            leave = sum(1 for r in approvals_section.rows if r.get("kind") == KIND_LABELS[LEAVE_KIND])
            stats["leave_requests"] = HeadlineStat(key="leave_requests", label="طلبات إجازة معلقة", value=leave)
    if role_name == "employee_affairs" and "headcount" in by_key:
        stats["departments"] = HeadlineStat(key="departments", label="عدد الأقسام", value=len(by_key["headcount"].rows))

    order = {
        "executive": ("employees", "projects", "open_tasks", "pending_approvals"),
        "hr": ("employees", "open_tasks", "pending_approvals", "leave_requests"),
        "finance": ("expenses", "payroll", "pending_approvals"),
        "employee_affairs": ("employees", "departments"),
    }.get(role_name, tuple(stats))
    return [stats[key] for key in order if key in stats]

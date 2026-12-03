"""Report agent: on-demand, role-scoped reports about a department or the whole company.

Every number comes from a real read-only query through the role's restricted
access (shadow views / row filters). A section the role cannot read is left out
and said so, never filled with guesses. No LLM is involved in the numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.db import DatabaseBackend
from app.rbac import Role

REPORT_TERMS = ("تقرير", "تقارير", "report")
COMPANY_WIDE_TERMS = ("الشركة", "كل الأقسام", "كل الاقسام", "عام", "كاملة", "company", "all departments")

# Arabic/English sector aliases -> the department name stored in the demo data.
SECTOR_ALIASES: dict[str, str] = {
    "هندسة": "Engineering",
    "الهندسة": "Engineering",
    "التقنية": "Engineering",
    "engineering": "Engineering",
    "عمليات": "Operations",
    "العمليات": "Operations",
    "التشغيل": "Operations",
    "operations": "Operations",
    "مبيعات": "Sales",
    "المبيعات": "Sales",
    "sales": "Sales",
    "مالية": "Finance",
    "المالية": "Finance",
    "محاسبة": "Finance",
    "المحاسبة": "Finance",
    "finance": "Finance",
}


@dataclass
class ReportResult:
    answer: str
    data: list[dict[str, Any]]
    sources: list[dict[str, Any]] = field(default_factory=list)
    notes: list[dict[str, str]] = field(default_factory=list)
    found: bool = True


SECTION_LABELS = {
    "report_employees": "الموظفين",
    "report_projects": "المشاريع",
    "report_tasks": "المهام",
    "report_expenses": "المصروفات",
    "report_payroll": "الرواتب",
}


class ReportAgent:
    def __init__(self, db: DatabaseBackend):
        self.db = db

    @staticmethod
    def looks_like_report_request(question: str) -> bool:
        lowered = question.casefold()
        return any(term in lowered for term in REPORT_TERMS)

    @staticmethod
    def resolve_sector(question: str) -> str | None:
        """Return the stored department name, 'company' for a whole-company report, or None."""
        lowered = question.casefold()
        for alias, department in SECTOR_ALIASES.items():
            if alias in lowered:
                return department
        if any(term in lowered for term in COMPANY_WIDE_TERMS):
            return "company"
        return None

    def _run(self, sql: str, role: Role, params: tuple = ()) -> list[dict[str, Any]] | None:
        try:
            rows, _ = self.db.execute_scoped(sql, role, params)
            return rows
        except Exception:
            return None  # e.g. a column the role's view does not expose

    def build(self, question: str, role: Role) -> ReportResult | None:
        """Build the report, or None when the question names no sector at all."""
        sector = self.resolve_sector(question)
        if sector is None:
            return None
        departments = [sector] if sector != "company" else self._departments_in_data(role)
        if not departments:
            return None

        notes: list[dict[str, str]] = []
        sources: list[dict[str, Any]] = []
        data: list[dict[str, Any]] = []
        lines: list[str] = []
        title = "تقرير شامل عن الشركة" if sector == "company" else f"تقرير قسم {sector}"
        lines.append(f"📋 {title}")
        lines.append(f"(الصلاحية: {role.name} - كل الأرقام من استعلامات قراءة فقط على البيانات التجريبية)")

        for department in departments:
            lines.append("")
            lines.append(f"━━ {department} ━━")
            self._employees_section(department, role, lines, data, sources, notes)
            self._projects_section(department, role, lines, data, sources, notes)
            self._tasks_section(department, role, lines, data, sources, notes)
            self._expenses_section(department, role, lines, data, sources, notes)
            self._payroll_section(department, role, lines, data, sources, notes)

        notes.append({"step": "compose_report", "component": "report_agent", "status": "completed",
                      "detail": "Report composed from the returned rows only; no model-generated figures."})
        return ReportResult("\n".join(lines), data, sources, notes)

    def _departments_in_data(self, role: Role) -> list[str]:
        if not role.can_read_table("employees"):
            return []
        rows = self._run("SELECT DISTINCT department FROM employees ORDER BY department", role)
        return [r["department"] for r in rows]

    def _record(self, sources: list, data: list, query_id: str, table: str, rows: list[dict[str, Any]], sql: str) -> None:
        sources.append({"table": table, "query_id": query_id, "row_count": len(rows), "sql": sql})
        section = SECTION_LABELS.get(query_id, query_id)
        data.extend({**row, "section": section} for row in rows)

    def _employees_section(self, department, role, lines, data, sources, notes) -> None:
        if not role.can_read_table("employees"):
            lines.append("👥 الموظفين: غير متاح لصلاحيتك.")
            return
        policy = None if role.all_access else role.tables.get("employees")
        can_see_title = policy is None or policy.columns is None or "title" in {c.casefold() for c in policy.columns}
        columns = "name, department, title" if can_see_title else "name, department"
        sql = f"SELECT {columns} FROM employees WHERE department = ? ORDER BY name"
        rows = self._run(sql, role, (department,))
        if rows is None:
            lines.append("👥 الموظفين: غير متاح لصلاحيتك.")
            return
        self._record(sources, data, "report_employees", "employees", rows, sql)
        if not rows:
            lines.append("👥 الموظفين: مفيش موظفين مسجلين في القسم ده.")
            return
        sample = rows[0]
        if "title" in sample:
            listing = "؛ ".join(f"{r['name']} ({r['title']})" for r in rows)
        else:
            listing = "؛ ".join(r["name"] for r in rows)
        lines.append(f"👥 الموظفين ({len(rows)}): {listing}.")

    def _projects_section(self, department, role, lines, data, sources, notes) -> None:
        if not role.can_read_table("projects"):
            return
        sql = "SELECT name, status FROM projects WHERE owner_department = ? ORDER BY id"
        rows = self._run(sql, role, (department,))
        if rows is None:
            return
        self._record(sources, data, "report_projects", "projects", rows, sql)
        if not rows:
            lines.append("📁 المشاريع: مفيش مشاريع مملوكة للقسم ده.")
            return
        listing = "؛ ".join(f"{r['name']} ({r['status']})" for r in rows)
        lines.append(f"📁 المشاريع ({len(rows)}): {listing}.")

    def _tasks_section(self, department, role, lines, data, sources, notes) -> None:
        if not (role.can_read_table("tasks") and role.can_read_table("projects")):
            return
        sql = (
            "SELECT t.title AS title, t.status AS status FROM tasks t "
            "JOIN projects p ON t.project_id = p.id WHERE p.owner_department = ? ORDER BY t.id"
        )
        rows = self._run(sql, role, (department,))
        if rows is None:
            return
        self._record(sources, data, "report_tasks", "tasks", rows, sql)
        open_rows = [r for r in rows if r["status"] in ("open", "in_progress")]
        if not rows:
            lines.append("✅ المهام: مفيش مهام مسجلة على مشاريع القسم.")
            return
        if open_rows:
            listing = "؛ ".join(f"{r['title']} ({r['status']})" for r in open_rows)
            lines.append(f"✅ المهام: {len(open_rows)} مفتوحة/جارية من إجمالي {len(rows)}: {listing}.")
        else:
            lines.append(f"✅ المهام: كل مهام القسم مكتملة ({len(rows)}).")

    def _expenses_section(self, department, role, lines, data, sources, notes) -> None:
        if not role.can_read_table("expenses"):
            return
        sql = "SELECT category, amount, expense_date FROM expenses WHERE department = ? ORDER BY expense_date DESC"
        rows = self._run(sql, role, (department,))
        if rows is None:
            return
        self._record(sources, data, "report_expenses", "expenses", rows, sql)
        if not rows:
            lines.append("💰 المصروفات: مفيش مصروفات مسجلة للقسم ده.")
            return
        total = sum(float(r["amount"]) for r in rows)
        listing = "؛ ".join(f"{r['category']} {float(r['amount']):,.0f}" for r in rows[:5])
        lines.append(f"💰 المصروفات: إجمالي {total:,.0f} جنيه ({listing}).")

    def _payroll_section(self, department, role, lines, data, sources, notes) -> None:
        if not (role.can_read_table("payroll") and role.can_read_table("employees")):
            return
        sql = (
            "SELECT p.month AS month, SUM(p.base_salary + p.bonus) AS total "
            "FROM payroll p JOIN employees e ON p.employee_id = e.id "
            "WHERE e.department = ? GROUP BY p.month ORDER BY p.month DESC"
        )
        rows = self._run(sql, role, (department,))
        if not rows:
            return
        self._record(sources, data, "report_payroll", "payroll", rows, sql)
        latest = rows[0]
        lines.append(f"🧾 الرواتب: إجمالي {float(latest['total']):,.0f} جنيه عن شهر {latest['month']}.")

from __future__ import annotations

import os
from typing import Iterable


def configured_currency(backend_type: str = "sqlite") -> str:
    env_currency = os.getenv("COMPANY_CURRENCY", "").strip()
    if env_currency:
        return env_currency
    return "ريال" if backend_type == "mssql" else "جنيه"


MSSQL_TABLE_HINTS: dict[str, str] = {
    "Employee": "Active employees have EmployeeStatus = 'A'; prefer EmployeeName2 (Arabic) with COALESCE(NULLIF(EmployeeName2, ''), EmployeeName1).",
    "Department": "DepartmentName2 is Arabic department name; DepartmentName1 is English.",
    "Customer": "Prefer CustomerName2 (Arabic) with COALESCE(NULLIF(CustomerName2, ''), CustomerName1).",
    "CustomerBalance": "CurrentBalance > 0 represents outstanding customer debt/receivables (currency: {currency}).",
    "ITR_CRM_Tickets": "Support tickets and customer complaints; Notes has description; DepartmentID is text.",
    "ITR_CRM_Lead": "CRM leads and sales opportunities (NameAr, NameEN, Title, Phone, Status).",
    "HR_Employee_CR_Penalties": "Disciplinary penalties/deductions (PenaltyAmount, BasicSalary, PenaltyDate; currency: {currency}).",
    "IMSSalesOrder": "Sales orders (SalesOrderNumber, SalesOrderDate, CustomerName2, CustomerName1).",
    "Project": "Company projects (ProjectID, ProjectDescription1, ProjectType).",
}

MSSQL_JOIN_HINTS: tuple[tuple[str, str, str], ...] = (
    ("Employee", "Department", "Employee.WorkDepartmentCode = Department.DepartmentCode"),
    ("CustomerBalance", "Customer", "CustomerBalance.CustomerCode = Customer.CustomerCode"),
    ("HR_Employee_CR_Penalties", "Employee", "HR_Employee_CR_Penalties.EmployeeCode = Employee.EmployeeCode"),
    ("ITR_CRM_Tickets", "Department", "TRY_CAST(ITR_CRM_Tickets.DepartmentID AS INT) = Department.DepartmentCode"),
)

SQLITE_TABLE_HINTS: dict[str, str] = {
    "employees": "Company staff directory (id, name, department, title).",
    "projects": "Projects (id, name, status in ['in_progress', 'planned', 'completed'], owner_department).",
    "tasks": "Project tasks (id, title, status in ['open', 'in_progress', 'completed'], project_id, assigned_to).",
    "payroll": "Monthly employee compensation (employee_id, month, base_salary, bonus; currency: {currency}).",
    "expenses": "Department expenses (department, category, amount, expense_date; currency: {currency}).",
}

SQLITE_JOIN_HINTS: tuple[tuple[str, str, str], ...] = (
    ("tasks", "employees", "tasks.assigned_to = employees.id"),
    ("tasks", "projects", "tasks.project_id = projects.id"),
    ("payroll", "employees", "payroll.employee_id = employees.id"),
)


def semantic_notes_for(tables: Iterable[str], backend_type: str = "sqlite") -> str:
    """Returns role-scoped business & join hints limited strictly to `tables`."""
    visible = {t.casefold(): t for t in tables}
    if not visible:
        return ""

    currency = configured_currency(backend_type)
    table_hints = MSSQL_TABLE_HINTS if backend_type == "mssql" else SQLITE_TABLE_HINTS
    join_hints = MSSQL_JOIN_HINTS if backend_type == "mssql" else SQLITE_JOIN_HINTS

    lines: list[str] = []
    for table_key, hint in table_hints.items():
        if table_key.casefold() in visible:
            lines.append(f"- {visible[table_key.casefold()]}: {hint.format(currency=currency)}")

    for tbl_a, tbl_b, join_expr in join_hints:
        if tbl_a.casefold() in visible and tbl_b.casefold() in visible:
            lines.append(f"- Join {visible[tbl_a.casefold()]} & {visible[tbl_b.casefold()]}: {join_expr}")

    return "\n".join(lines)

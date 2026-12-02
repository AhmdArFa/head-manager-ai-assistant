"""Role-based access control enforced at the data layer.

A role decides which tables, which columns and which rows a caller can reach.
The role comes from the server-side API key, never from the request body, and
it is applied where the data is read (restricted SQLite views plus an authorizer
for the text-to-SQL agent, and per-role document filters for the RAG agent).
Hiding things in the UI is not relied on.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class TablePolicy:
    """What a role may read from one table.

    columns: allowed column names, or None for all columns.
    row_filter: SQL boolean expression added as a WHERE clause (trusted, written
    by the operator, never by the model), or None for all rows.
    """

    columns: tuple[str, ...] | None = None
    row_filter: str | None = None


@dataclass(frozen=True)
class Role:
    name: str
    description: str = ""
    tables: dict[str, TablePolicy] = field(default_factory=dict)
    all_access: bool = False
    document_scopes: tuple[str, ...] = ()  # document groups this role may cite

    def table_names(self) -> list[str]:
        return sorted(self.tables)

    def can_read_table(self, table: str) -> bool:
        return self.all_access or table.casefold() in {t.casefold() for t in self.tables}

    def can_read_document(self, scopes: tuple[str, ...]) -> bool:
        if self.all_access or "all" in scopes:
            return True
        return bool(set(scopes) & set(self.document_scopes))


ALL = TablePolicy()

SQLITE_ROLES: dict[str, Role] = {
    "executive": Role(
        "executive", "Executive: full access to every table, column, row and document.",
        all_access=True,
    ),
    "hr": Role(
        "hr", "HR head: all people, project and task data, payroll, HR policies.",
        tables={"employees": ALL, "projects": ALL, "tasks": ALL, "payroll": ALL},
        document_scopes=("hr",),
    ),
    "employee_affairs": Role(
        "employee_affairs",
        "Employee affairs head: employee names, departments and titles only. No salary or other data.",
        tables={"employees": TablePolicy(columns=("id", "name", "department", "title"))},
        document_scopes=("hr",),
    ),
    "finance": Role(
        "finance",
        "Finance head: expenses, payroll amounts, Finance-owned projects. Employees limited to id, name, department.",
        tables={
            "expenses": ALL,
            "payroll": ALL,
            "employees": TablePolicy(columns=("id", "name", "department")),
            "projects": TablePolicy(row_filter="owner_department = 'Finance'"),
        },
        document_scopes=("finance",),
    ),
}

MSSQL_ROLES: dict[str, Role] = {
    "executive": SQLITE_ROLES["executive"],
    "hr": Role(
        "hr", "HR head: employees, departments, penalties.",
        tables={"Employee": ALL, "Department": ALL, "HR_Employee_CR_Penalties": ALL},
        document_scopes=("hr",),
    ),
    "employee_affairs": Role(
        "employee_affairs", "Employee affairs head: employees and departments.",
        tables={"Employee": ALL, "Department": ALL},
        document_scopes=("hr",),
    ),
    "finance": Role(
        "finance", "Finance head: customers and balances.",
        tables={"Customer": ALL, "CustomerBalance": ALL},
        document_scopes=("finance",),
    ),
}


def _role_from_json(name: str, raw: dict) -> Role:
    tables = {}
    for table, policy in (raw.get("tables") or {}).items():
        policy = policy or {}
        columns = policy.get("columns")
        tables[table] = TablePolicy(
            columns=tuple(columns) if columns else None, row_filter=policy.get("row_filter")
        )
    return Role(
        name,
        raw.get("description", ""),
        tables=tables,
        all_access=bool(raw.get("all_access", False)),
        document_scopes=tuple(raw.get("document_scopes", ())),
    )


def load_roles(backend_type: str = "sqlite") -> dict[str, Role]:
    """Built-in roles, or the JSON file named by ROLES_FILE (same shape as the dataclasses)."""
    path = os.getenv("ROLES_FILE")
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {name: _role_from_json(name, raw) for name, raw in data.items()}
    return dict(MSSQL_ROLES if backend_type == "mssql" else SQLITE_ROLES)


def load_api_keys() -> dict[str, str]:
    """API_KEYS='key1:finance,key2:hr' maps a secret key to a role name."""
    mapping: dict[str, str] = {}
    for item in os.getenv("API_KEYS", "").split(","):
        if ":" in item:
            key, role = item.split(":", 1)
            if key.strip() and role.strip():
                mapping[key.strip()] = role.strip()
    return mapping

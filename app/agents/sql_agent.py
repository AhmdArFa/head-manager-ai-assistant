"""Open-ended text-to-SQL agent.

Flow: question -> schema (limited to what the caller's role can see) -> local LLM
writes one SELECT -> validator -> role-scoped read-only execution -> grounded answer.
Anything the validator rejects, or the model cannot answer, is refused safely
without running a query.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.db import DatabaseBackend
from app.llm import OllamaClient
from app.rbac import Role
from app.semantic import semantic_notes_for
from app.sql_guard import DEFAULT_MAX_ROWS, SqlValidationError, validate_select


@dataclass
class SqlOutcome:
    status: str  # answered | rejected | unavailable | failed
    sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    tables: tuple[str, ...] = ()
    truncated: bool = False
    model: str | None = None
    reason: str = ""



def value_format_hints(schema: dict[str, list[str]]) -> str:
    """Stored-value formats the model must use, derived from the schema it can see.

    Small models fail text-to-SQL mostly by writing values the way the user said
    them ('October 2026', أكتوبر ٢٠٢٦) instead of the way they are stored.
    """
    cols_by_table = {
        table.casefold(): [col.split()[0].casefold() for col in cols]
        for table, cols in schema.items()
    }
    hints: list[str] = []
    if "month" in cols_by_table.get("payroll", []):
        hints.append(
            "- payroll.month stores the month as text 'YYYY-MM' (October 2026 / أكتوبر ٢٠٢٦ -> '2026-10'). "
            "Never write the month's name."
        )
    if "expense_date" in cols_by_table.get("expenses", []):
        hints.append("- expenses.expense_date stores dates as text 'YYYY-MM-DD'.")
    if "department" in cols_by_table.get("employees", []):
        hints.append(
            "- employees.department stores English names such as 'Engineering', 'Operations', 'Sales', 'Finance' "
            "(قسم المحاسبة / المالية -> 'Finance')."
        )
    if "department" in cols_by_table.get("expenses", []):
        hints.append("- expenses.department stores the same English department names as employees.")
    if "status" in cols_by_table.get("tasks", []):
        hints.append("- tasks.status is one of 'open', 'in_progress', 'completed'.")
    if "status" in cols_by_table.get("projects", []):
        hints.append("- projects.status is one of 'planned', 'in_progress', 'completed'.")
    if not hints:
        return ""
    return "\n".join(hints)


class SqlAgent:
    def __init__(self, db: DatabaseBackend, llm: OllamaClient, max_rows: int = DEFAULT_MAX_ROWS):
        self.db = db
        self.llm = llm
        self.max_rows = max_rows

    def visible_schema(self, role: Role) -> dict[str, list[str]]:
        tables = self.db.allowed_tables() if role.all_access else role.table_names()
        schema = self.db.describe_schema(tables)
        if role.all_access:
            return schema
        restricted: dict[str, list[str]] = {}
        for table, cols in schema.items():
            policy = next((p for t, p in role.tables.items() if t.casefold() == table.casefold()), None)
            if policy and policy.columns is not None:
                allowed = {c.casefold() for c in policy.columns}
                cols = [c for c in cols if c.split()[0].casefold() in allowed]
            restricted[table] = cols
        return restricted

    @staticmethod
    def schema_text(schema: dict[str, list[str]], backend_type: str = "sqlite") -> str:
        base = "\n".join(f"- {table}({', '.join(cols)})" for table, cols in schema.items())
        parts = [base]
        hints = value_format_hints(schema)
        if hints:
            parts.append(f"Stored value formats:\n{hints}")
        notes = semantic_notes_for(schema.keys(), backend_type)
        if notes:
            parts.append(f"Business notes & joins:\n{notes}")
        return "\n\n".join(parts)

    def run(self, question: str, role: Role, history: str = "") -> SqlOutcome:
        dialect = "sql server (T-SQL, use TOP)" if self.db.backend_type == "mssql" else "sqlite (use LIMIT)"
        try:
            schema = self.visible_schema(role)
        except Exception as exc:  # database unreachable
            return SqlOutcome("failed", reason=f"schema unavailable: {type(exc).__name__}")
        if not schema:
            return SqlOutcome("rejected", reason="this role has no readable tables")
        schema_text = self.schema_text(schema, self.db.backend_type)
        if history:
            schema_text = (
                f"{schema_text}\n\nRecent conversation context (for resolving follow-ups only):\n{history}"
            )
        allowed = set(schema)

        sql, model = self.llm.generate_sql(question, schema_text, dialect, self.max_rows)
        if model is None:
            return SqlOutcome("unavailable", reason="no local model is reachable")
        if sql is None:
            return SqlOutcome("rejected", model=model, reason="the question cannot be answered from the tables this role can read")

        for attempt in range(2):
            try:
                checked = validate_select(sql, allowed)
            except SqlValidationError as exc:
                return SqlOutcome("rejected", sql=sql, model=model, reason=str(exc))
            try:
                rows, truncated = self.db.execute_scoped(checked.sql, role, max_rows=self.max_rows)
                return SqlOutcome("answered", sql=checked.sql, rows=rows, tables=checked.tables,
                                  truncated=truncated, model=model)
            except Exception as exc:
                is_db_error = isinstance(exc, sqlite3.Error) or type(exc).__module__.startswith("pyodbc")
                if not is_db_error:
                    raise
                if attempt == 1:
                    return SqlOutcome("failed", sql=sql, model=model, reason=f"query error: {exc}")
                # One repair attempt: show the model the error (a denied column reads as 'no such column').
                sql2, _ = self.llm.generate_sql(question, schema_text, dialect, self.max_rows,
                                                previous_sql=sql, error=str(exc))
                if sql2 is None:
                    return SqlOutcome("failed", sql=sql, model=model, reason=f"query error: {exc}")
                sql = sql2
        return SqlOutcome("failed", sql=sql, model=model, reason="unreachable")

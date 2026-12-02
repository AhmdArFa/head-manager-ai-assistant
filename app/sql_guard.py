"""Validation for model-generated SQL.

The language model is never trusted. Every generated statement must pass this
guard before it touches the database, and the database connection itself is
read-only as a second layer of defense.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_MAX_ROWS = 100

FORBIDDEN_KEYWORDS = (
    "insert", "update", "delete", "drop", "alter", "create", "attach", "detach",
    "pragma", "vacuum", "replace", "truncate", "exec", "execute", "merge",
    "grant", "revoke", "into", "reindex", "analyze", "begin", "commit",
    "rollback", "savepoint", "call", "load_extension", "openrowset",
    "opendatasource", "xp_cmdshell",
)


class SqlValidationError(ValueError):
    """Raised when a generated statement is not safe to run."""


@dataclass(frozen=True)
class ValidatedSql:
    sql: str
    tables: tuple[str, ...]


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def _mask_literals(sql: str) -> str:
    """Replace quoted string literals so keywords inside them are ignored."""
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _clean_identifier(raw: str) -> str:
    name = raw.strip()
    if "." in name:
        # Schema-qualified names (main.employees, sys.tables) could step around
        # the role's restricted views, so they are rejected outright.
        raise SqlValidationError("schema-qualified table names are not allowed")
    return name.strip('[]"`')


def extract_tables(masked_sql: str) -> tuple[set[str], set[str]]:
    """Return (referenced_tables, cte_names) found after FROM / JOIN."""
    ctes = {m.group(1).casefold() for m in re.finditer(r"([A-Za-z_][\w]*)\s+as\s*\(", masked_sql, flags=re.I)}
    tables: set[str] = set()
    for match in re.finditer(
        r"\bfrom\b\s+(?!\()(.*?)(?=\bwhere\b|\bgroup\b|\border\b|\bhaving\b|\blimit\b|\bunion\b|\bintersect\b|\bexcept\b|\bjoin\b|\bon\b|\)|$)",
        masked_sql,
        flags=re.I | re.S,
    ):
        for part in match.group(1).split(","):
            token = part.strip().split()
            if token:
                tables.add(_clean_identifier(token[0]))
    for match in re.finditer(r"\bjoin\b\s+(?!\()([^\s,()]+)", masked_sql, flags=re.I):
        tables.add(_clean_identifier(match.group(1)))
    tables = {t for t in tables if t and t.casefold() not in ctes}
    return tables, ctes


def validate_select(sql: str, allowed_tables: set[str] | frozenset[str]) -> ValidatedSql:
    """Accept exactly one read-only SELECT over allowlisted tables, or raise."""
    if not isinstance(sql, str) or not sql.strip():
        raise SqlValidationError("empty statement")
    cleaned = _strip_comments(sql).strip()
    while cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    masked = _mask_literals(cleaned)
    if ";" in masked:
        raise SqlValidationError("multiple statements are not allowed")
    if not re.match(r"^\s*\(*\s*(select|with)\b", masked, flags=re.I):
        raise SqlValidationError("only SELECT statements are allowed")
    for keyword in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{keyword}\b", masked, flags=re.I):
            raise SqlValidationError(f"keyword not allowed: {keyword.upper()}")
    if re.search(r"\b(sqlite_\w+|sys\.\w+|information_schema|pg_\w+)\b", masked, flags=re.I):
        raise SqlValidationError("system tables are not allowed")

    allowed = {t.casefold() for t in allowed_tables}
    tables, _ = extract_tables(masked)
    if not tables and re.search(r"\bfrom\b", masked, flags=re.I):
        raise SqlValidationError("could not determine the tables used")
    blocked = sorted(t for t in tables if t.casefold() not in allowed)
    if blocked:
        raise SqlValidationError(f"table not allowed: {', '.join(blocked)}")
    return ValidatedSql(sql=cleaned, tables=tuple(sorted(tables)))


def apply_row_limit_sqlite(sql: str, max_rows: int) -> str:
    return f"SELECT * FROM ({sql}) LIMIT {int(max_rows)}"

import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.rbac import MSSQL_ROLES, Role
from app.sql_guard import DEFAULT_MAX_ROWS, apply_row_limit_sqlite

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass

DEFAULT_DATABASE_PATH = Path("data/company_demo.db")
DEFAULT_SCHEMA_CACHE_TTL = 600.0


def is_mssql_configured() -> bool:
    db_type = os.getenv("DB_TYPE", "").lower()
    return db_type == "mssql" or bool(os.getenv("SQL_SERVER"))


def configured_database_path() -> Path:
    raw_path = os.getenv("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))
    return Path(raw_path).expanduser()


def initialize_database(database_path: str | Path) -> None:
    path = Path(database_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                title TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                owner_department TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                project_id INTEGER REFERENCES projects(id),
                assigned_to INTEGER REFERENCES employees(id)
            );
            """
        )
        employee_count = connection.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
        if employee_count == 0:
            connection.executemany(
                "INSERT INTO employees (id, name, department, title) VALUES (?, ?, ?, ?)",
                [
                    (1, "Nour Hassan", "Engineering", "Backend Engineer"),
                    (2, "Omar Adel", "Engineering", "Data Engineer"),
                    (3, "Mariam Fathy", "Operations", "Operations Lead"),
                    (4, "Salma Nabil", "Sales", "Account Manager"),
                    (5, "Karim Samir", "Finance", "Financial Analyst"),
                    (6, "Youssef Tarek", "Engineering", "Platform Engineer"),
                ],
            )
            connection.executemany(
                "INSERT INTO projects (id, name, status, owner_department) VALUES (?, ?, ?, ?)",
                [
                    (1, "Customer Portal", "in_progress", "Engineering"),
                    (2, "Data Quality Upgrade", "planned", "Engineering"),
                    (3, "Quarterly Reporting", "completed", "Finance"),
                ],
            )
            connection.executemany(
                "INSERT INTO tasks (id, title, status, project_id, assigned_to) VALUES (?, ?, ?, ?, ?)",
                [
                    (1, "Review API access controls", "open", 1, 1),
                    (2, "Validate migration checklist", "in_progress", 2, 2),
                    (3, "Publish monthly report", "completed", 3, 5),
                    (4, "Confirm customer feedback", "open", 1, 4),
                ],
            )
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS payroll (
                id INTEGER PRIMARY KEY,
                employee_id INTEGER NOT NULL REFERENCES employees(id),
                month TEXT NOT NULL,
                base_salary REAL NOT NULL,
                bonus REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY,
                department TEXT NOT NULL,
                category TEXT NOT NULL,
                amount REAL NOT NULL,
                expense_date TEXT NOT NULL
            );
            """
        )
        if connection.execute("SELECT COUNT(*) FROM payroll").fetchone()[0] == 0:
            connection.executemany(
                "INSERT INTO payroll (employee_id, month, base_salary, bonus) VALUES (?, ?, ?, ?)",
                [
                    (1, "2026-10", 32000, 2000), (2, "2026-10", 30000, 0),
                    (3, "2026-10", 28000, 1500), (4, "2026-10", 22000, 3000),
                    (5, "2026-10", 26000, 0), (6, "2026-10", 31000, 1000),
                ],
            )
            connection.executemany(
                "INSERT INTO expenses (department, category, amount, expense_date) VALUES (?, ?, ?, ?)",
                [
                    ("Engineering", "Cloud hosting", 12500.0, "2026-10-05"),
                    ("Engineering", "Software licenses", 4200.0, "2026-10-12"),
                    ("Sales", "Travel", 6800.0, "2026-10-18"),
                    ("Finance", "Audit fees", 9000.0, "2026-10-25"),
                    ("Operations", "Office supplies", 1750.0, "2026-11-02"),
                ],
            )


def connect_read_only(database_path: str | Path) -> sqlite3.Connection:
    path = Path(database_path).expanduser().resolve()
    uri = f"file:{quote(str(path), safe='/')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def get_mssql_connection_string() -> str:
    server = os.getenv("SQL_SERVER", "")
    port = os.getenv("SQL_PORT", "").strip()
    if port and "," not in server:
        server = f"{server},{port}"  # SQL Server ODBC syntax: host,port
    database = os.getenv("SQL_DATABASE", "")
    user = os.getenv("SQL_USER", "")
    password = os.getenv("SQL_PASSWORD", "")
    driver = os.getenv("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
    return (
        f"DRIVER={{{driver}}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        f"TrustServerCertificate=yes;"
        f"Encrypt=no;"
        f"ConnectRetryCount=3;"
        f"ConnectRetryInterval=2;"
    )


def _is_mssql_transient_error(exc: Exception) -> bool:
    if not type(exc).__module__.startswith("pyodbc"):
        return False
    msg = str(exc)
    return any(code in msg for code in ("08001", "08S01", "HYT00"))


def connect_mssql_read_only(timeout: int = 15, retries: int = 2):
    import pyodbc

    conn_str = get_mssql_connection_string()
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return pyodbc.connect(conn_str, timeout=timeout)
        except pyodbc.OperationalError as exc:
            last_exc = exc
            if attempt >= retries:
                raise
            time.sleep(0.8)
    raise last_exc  # pragma: no cover


class DatabaseBackend:
    """Unified read-only database client for SQLite and MS SQL Server."""

    def __init__(self, backend_type: str = "sqlite", database_path: str | Path | None = None):
        self.backend_type = backend_type
        self.database_path = Path(database_path) if database_path else None
        self._schema_cache: dict[tuple[str, ...], tuple[float, dict[str, list[str]]]] = {}
        self._schema_cache_ttl = float(
            os.getenv("SCHEMA_CACHE_TTL_SECONDS", str(DEFAULT_SCHEMA_CACHE_TTL))
        )

    def _execute_mssql(
        self,
        sql: str,
        params: tuple | list | None = None,
        max_rows: int | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        for attempt in range(2):
            conn = connect_mssql_read_only()
            try:
                cursor = conn.cursor()
                cursor.execute(sql, params) if params else cursor.execute(sql)
                if not cursor.description:
                    return [], False
                cols = [c[0] for c in cursor.description]
                if max_rows is not None:
                    fetched = cursor.fetchmany(max_rows + 1)
                    return [dict(zip(cols, row)) for row in fetched[:max_rows]], len(fetched) > max_rows
                rows = cursor.fetchall()
                return [dict(zip(cols, row)) for row in rows], False
            except Exception as exc:
                if attempt == 0 and _is_mssql_transient_error(exc):
                    time.sleep(0.8)
                    continue
                raise
            finally:
                conn.close()
        return [], False  # pragma: no cover

    def execute_query(self, sql: str, params: tuple | list | None = None) -> list[dict[str, Any]]:
        if self.backend_type == "mssql":
            rows, _ = self._execute_mssql(sql, params)
            return rows
        else:
            path = self.database_path or configured_database_path()
            with connect_read_only(path) as connection:
                if params:
                    rows = connection.execute(sql, params).fetchall()
                else:
                    rows = connection.execute(sql).fetchall()
                return [dict(row) for row in rows]


    def allowed_tables(self) -> list[str]:
        """Tables the text-to-SQL agent may read. SQL_ALLOWED_TABLES overrides discovery."""
        configured = [t.strip() for t in os.getenv("SQL_ALLOWED_TABLES", "").split(",") if t.strip()]
        if configured:
            return configured
        if self.backend_type == "mssql":
            from app.agents.data_agent import QUERY_CATALOG_MSSQL

            tables: set[str] = {"Department"}
            for spec in QUERY_CATALOG_MSSQL.values():
                for part in spec.table.split(","):
                    cleaned = part.strip()
                    if cleaned:
                        tables.add(cleaned)
            for role in MSSQL_ROLES.values():
                for tbl in role.tables:
                    tables.add(tbl)
            return sorted(tables)
        path = self.database_path or configured_database_path()
        with connect_read_only(path) as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [row["name"] for row in rows]

    def describe_schema(self, tables: list[str]) -> dict[str, list[str]]:
        """Return {table: ["column TYPE", ...]} for the allowlisted tables."""
        if not tables:
            return {}
        if self.backend_type == "mssql":
            cache_key = tuple(sorted(tables))
            cached = self._schema_cache.get(cache_key)
            if cached is not None:
                ts, cached_schema = cached
                if (time.monotonic() - ts) < self._schema_cache_ttl:
                    return {k: list(v) for k, v in cached_schema.items()}

            placeholders = ", ".join("?" for _ in tables)
            sql = (
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                f"WHERE TABLE_NAME IN ({placeholders}) "
                "ORDER BY TABLE_NAME, ORDINAL_POSITION"
            )
            rows, _ = self._execute_mssql(sql, tuple(tables))
            canonical_map = {t.casefold(): t for t in tables}
            schema: dict[str, list[str]] = {t: [] for t in tables}
            for row in rows:
                tbl_key = canonical_map.get(str(row["TABLE_NAME"]).casefold())
                if tbl_key is not None:
                    schema[tbl_key].append(f"{row['COLUMN_NAME']} {row['DATA_TYPE']}")
            if any(schema.values()):
                self._schema_cache[cache_key] = (
                    time.monotonic(),
                    {k: list(v) for k, v in schema.items()},
                )
            return schema
        schema = {}
        path = self.database_path or configured_database_path()
        with connect_read_only(path) as connection:
            for table in tables:
                if not table.replace("_", "").isalnum():
                    continue
                info = connection.execute(f"PRAGMA table_info({table})").fetchall()
                schema[table] = [f"{col['name']} {col['type']}" for col in info]
        return schema

    def execute_scoped(
        self,
        sql: str,
        role: "Role",
        params: tuple | list | None = None,
        max_rows: int = DEFAULT_MAX_ROWS,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Run a SELECT with the role's data-level restrictions. Returns (rows, truncated).

        SQLite: the query runs on a read-only connection where every table the role
        may read is shadowed by a TEMP VIEW exposing only the permitted columns and
        rows, tables outside the role do not exist for it, and an authorizer denies
        everything except SELECT. The role's limits therefore hold even for
        `SELECT *` or a model that ignores instructions.
        SQL Server: table allowlist from the validator, read-only DB account, rows
        capped client-side. Use per-role DB accounts or views for column and row
        limits there.
        """
        if self.backend_type == "mssql":
            return self._execute_mssql(sql, params, max_rows=max_rows)

        path = (self.database_path or configured_database_path())
        connection = connect_read_only(path)
        try:
            underlying = {
                row["name"] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if role.all_access:
                visible = {t.casefold() for t in underlying}
            else:
                # Shadow views are created while the connection can still write to TEMP.
                connection.execute("PRAGMA query_only = OFF")
                visible = set()
                for table, policy in role.tables.items():
                    real = next((u for u in underlying if u.casefold() == table.casefold()), None)
                    if real is None:
                        continue
                    if policy.columns is None:
                        cols = "*"
                    else:
                        cols = ", ".join(f'"{c}"' for c in policy.columns)
                    where = f" WHERE {policy.row_filter}" if policy.row_filter else ""
                    connection.execute(
                        f'CREATE TEMP VIEW "{real}" AS SELECT {cols} FROM main."{real}"{where}'
                    )
                    visible.add(real.casefold())
                connection.execute("PRAGMA query_only = ON")

            def authorizer(action, arg1, arg2, db_name, source):
                if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
                    return sqlite3.SQLITE_OK
                if action == sqlite3.SQLITE_READ and arg1 and arg1.casefold() in visible:
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY

            connection.set_authorizer(authorizer)
            limited = apply_row_limit_sqlite(sql, max_rows + 1)
            fetched = connection.execute(limited, params or ()).fetchall()
            return [dict(row) for row in fetched[:max_rows]], len(fetched) > max_rows
        finally:
            connection.close()

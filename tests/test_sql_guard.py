import pytest

from app.sql_guard import SqlValidationError, validate_select

ALLOWED = {"employees", "projects", "tasks"}


def ok(sql):
    return validate_select(sql, ALLOWED)


def test_plain_select_passes_and_reports_tables():
    result = ok("SELECT name FROM employees WHERE department = 'Engineering' LIMIT 10")
    assert result.tables == ("employees",)


def test_join_and_cte_are_allowed():
    result = ok(
        "WITH eng AS (SELECT id FROM employees WHERE department='Engineering') "
        "SELECT t.title FROM tasks t JOIN eng ON t.assigned_to = eng.id"
    )
    assert set(result.tables) == {"employees", "tasks"}


def test_trailing_semicolon_is_stripped():
    assert not ok("SELECT 1 AS one;").sql.endswith(";")


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM employees",
        "UPDATE employees SET title = 'x'",
        "INSERT INTO employees VALUES (1)",
        "DROP TABLE employees",
        "PRAGMA table_info(employees)",
        "ATTACH DATABASE 'x.db' AS x",
        "SELECT * FROM employees; DROP TABLE employees",
        "SELECT * FROM employees INTO OUTFILE 'x'",
        "SELECT load_extension('x')",
        "",
        "   ",
    ],
)
def test_write_and_dangerous_statements_are_rejected(sql):
    with pytest.raises(SqlValidationError):
        ok(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM payroll",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM employees, payroll",
        "SELECT * FROM employees JOIN payroll ON 1=1",
        "SELECT * FROM main.employees",
        "SELECT * FROM temp.employees",
        "SELECT * FROM information_schema.tables",
    ],
)
def test_tables_outside_the_allowlist_are_rejected(sql):
    with pytest.raises(SqlValidationError):
        ok(sql)


def test_keywords_inside_string_literals_are_ignored():
    assert ok("SELECT name FROM employees WHERE title = 'delete drop update'").tables == ("employees",)


def test_comment_cannot_hide_a_second_statement():
    with pytest.raises(SqlValidationError):
        ok("SELECT 1 /* x */ ; DELETE FROM employees")

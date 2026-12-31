"""The support views compile for SQL Server and PostgreSQL (and run on PostgreSQL when the suite runs there)."""
from sqlalchemy import text
from sqlalchemy.dialects.mssql.pyodbc import MSDialect_pyodbc
from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg

from app import support_views
from app.db import engine


def test_views_compile_for_sql_server():
    stmts = support_views.statements(MSDialect_pyodbc())
    assert stmts[0].startswith("IF SCHEMA_ID('support') IS NULL")
    views = [s for s in stmts if s.startswith("CREATE OR ALTER VIEW")]
    assert len(views) == len(support_views.VIEWS)
    inv = next(s for s in views if "support.inventory " in s)
    assert "warehouses_1.code AS warehouse" in inv and "ORDER BY" not in inv
    # tables schema-qualified, so support.items etc. never resolve to the views themselves
    assert "FROM dbo.inventory_balances JOIN dbo.locations AS locations_1" in inv and " JOIN dbo.items ON" in inv
    assert " items " not in inv.replace("dbo.items", "")
    denies = [s for s in stmts if "DENY SELECT" in s]
    assert {t for t in support_views.PRIVATE_TABLES if any(f"dbo.{t} TO wms_support" in d for d in denies)} == \
        set(support_views.PRIVATE_TABLES)


def test_views_compile_for_postgres():
    stmts = support_views.statements(PGDialect_psycopg())
    assert sum(s.startswith("CREATE VIEW support.") for s in stmts) == len(support_views.VIEWS)


def test_views_return_rows_on_postgres(client, admin):
    if engine.dialect.name not in ("postgresql", "mssql"):
        return  # SQLite has no schemas; the views are only created on server databases
    support_views.install(engine, raise_errors=True)  # shows the database's own error if a view cannot be created
    with engine.connect() as c:
        for v in support_views.VIEWS:
            c.execute(text(f"SELECT * FROM support.{v}")).fetchmany(5)
        assert c.execute(text("SELECT count(*) FROM support.inventory")).scalar() > 0
        row = c.execute(text("SELECT order_number, lines, units_ordered FROM support.orders")).first()
        assert row and row.lines > 0

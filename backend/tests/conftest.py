import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.setdefault("WMS_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["WMS_SEED_DEMO_DATA"] = "true"
os.environ["WMS_DISPATCHER_ENABLED"] = "false"  # tests drive delivery explicitly
os.environ["WMS_SHOPIFY_SYNC_ENABLED"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

if os.environ.get("WMS_TEST_RESET_DB") == "1":  # e.g. a reusable SQL Server test database: start from empty
    from app import support_views
    from app.db import Base, engine
    support_views.drop(engine)
    Base.metadata.drop_all(engine)

# --- SQL Server guard -------------------------------------------------------------------------------------
# The suite usually runs on SQLite. Every statement it runs is also compiled for SQL Server, so code that SQL Server
# would reject (functions it does not have, paging without ORDER BY, ...) fails here instead of on a server.
import re  # noqa: E402

from sqlalchemy import event  # noqa: E402
from sqlalchemy.dialects.mssql.pyodbc import MSDialect_pyodbc  # noqa: E402
from sqlalchemy.sql.elements import TextClause  # noqa: E402

from app.db import engine as _engine  # noqa: E402

_MSSQL = MSDialect_pyodbc()
_NOT_IN_SQL_SERVER = re.compile(r"\b(date|strftime|julianday|ifnull|group_concat|string_agg|ilike|date_trunc)\s*\(|"
                                r"\bNULLS (FIRST|LAST)\b|\bLIMIT \d|\bILIKE\b", re.I)
SQL_SERVER_PROBLEMS: list[str] = []


@event.listens_for(_engine, "before_execute")
def _compile_for_sql_server(conn, clause, multiparams, params, execution_options):
    if isinstance(clause, TextClause) or conn.dialect.name != "sqlite" or not hasattr(clause, "compile"):
        return
    try:
        sql = str(clause.compile(dialect=_MSSQL))
    except Exception as e:  # noqa: BLE001
        SQL_SERVER_PROBLEMS.append(f"{type(e).__name__}: {e}")
        raise AssertionError(f"SQL Server cannot run this statement: {e}") from e
    m = _NOT_IN_SQL_SERVER.search(sql)
    if m:
        SQL_SERVER_PROBLEMS.append(f"{m.group(0)!r} in: {sql[:300]}")
        raise AssertionError(f"SQL Server has no {m.group(0)!r}: {sql[:300]}")


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="session")
def admin(client):
    return _login(client, "admin", "admin")


@pytest.fixture(scope="session")
def operator(client):
    return _login(client, "operator", "operator")

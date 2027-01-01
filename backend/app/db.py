"""Database engine/session. The WMS is database-agnostic via SQLAlchemy."""
from collections.abc import Iterator

from sqlalchemy import Date, cast, create_engine, event, func, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    is_sqlite = url.startswith("sqlite")
    eng = create_engine(
        url,
        pool_pre_ping=not is_sqlite,
        connect_args={"check_same_thread": False} if is_sqlite else {},
    )
    if is_sqlite:
        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - driver hook
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()
    return eng


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """One session per request, committed at the end. Routes use Depends(get_db, scope="function") so the commit
    happens BEFORE the response is sent: with FastAPI's default ("request" scope) it ran after, and a client that
    read straight back (create an order, then open it) could get 404 for a row not committed yet."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def add_missing_columns(eng: Engine) -> list[str]:
    """Lightweight auto-migration: add new *nullable* columns to tables that already exist,
    so upgrading the app doesn't require recreating the database. (Use Alembic for anything bigger.)"""
    insp = inspect(eng)
    prep = eng.dialect.identifier_preparer
    added: list[str] = []
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing or not col.nullable:
                    continue
                ddl_type = col.type.compile(dialect=eng.dialect)
                add = "ADD" if eng.dialect.name == "mssql" else "ADD COLUMN"  # SQL Server has no COLUMN keyword
                conn.execute(text(f"ALTER TABLE {prep.format_table(table)} {add} {prep.format_column(col)} {ddl_type}"))
                added.append(f"{table.name}.{col.name}")
    return added



class day(ColumnElement):
    """The date part of a date-time column, written for each database: SQLite has date(); SQL Server has no
    date() function, so CAST(... AS DATE) there and on PostgreSQL / MySQL (SQLite's CAST would give a number)."""
    inherit_cache = True
    type = Date()

    def __init__(self, col):
        self.col = col


@compiles(day)
def _day_default(element, compiler, **kw):
    return compiler.process(cast(element.col, Date), **kw)


@compiles(day, "sqlite")
def _day_sqlite(element, compiler, **kw):
    return compiler.process(func.date(element.col), **kw)

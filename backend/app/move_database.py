"""Copy every Dockyard table from one database to another, keeping all ids (e.g. PostgreSQL -> SQL Server).

    python -m app.move_database --from postgresql+psycopg://wms:wms@db:5432/wms --to "mssql+pyodbc://..."

Everything comes across: users and passwords, API keys, integration endpoints, items, stock, orders, history.
The target must be empty (a new database); --replace empties it first. The copy is one transaction: if anything
fails, the target is left as it was. The source is only read. Stop the WMS first, so nothing changes during the
copy, and point it at the new database afterwards.
"""
from __future__ import annotations

import argparse
import sys
import time

from sqlalchemy import func, inspect, select
from sqlalchemy.engine import Engine

from . import models  # noqa: F401 - registers the tables
from . import support_views
from .db import Base, make_engine

BATCH = 1000


def _rows(eng: Engine) -> dict[str, int]:
    insp = inspect(eng)
    with eng.connect() as c:
        return {t.name: c.scalar(select(func.count()).select_from(t)) or 0
                for t in Base.metadata.sorted_tables if insp.has_table(t.name)}


def move(src: Engine, dst: Engine, replace: bool = False, out=print) -> dict[str, int]:
    src_insp = inspect(src)
    missing = [t.name for t in Base.metadata.sorted_tables if not src_insp.has_table(t.name)]
    if len(missing) == len(Base.metadata.sorted_tables):
        raise SystemExit(f"No Dockyard tables in the source database {src.url.render_as_string(hide_password=True)}")

    Base.metadata.create_all(dst)
    existing = {k: v for k, v in _rows(dst).items() if v}
    if existing:
        if not replace:
            raise SystemExit(f"The target database already has data ({', '.join(f'{k}: {v}' for k, v in existing.items())})."
                             " Use a new, empty database, or --replace to delete what is there.")
        out("Emptying the target database ...")
        support_views.drop(dst)
        Base.metadata.drop_all(dst)
        Base.metadata.create_all(dst)

    copied: dict[str, int] = {}
    prep = dst.dialect.identifier_preparer
    with src.connect() as s, dst.begin() as d:
        for table in Base.metadata.sorted_tables:
            if table.name in missing:
                out(f"  {table.name:<24} not in the source - left empty")
                continue
            have = {c["name"] for c in src_insp.get_columns(table.name)}
            cols = [c for c in table.columns if c.name in have]
            # ids are copied as they are; on SQL Server, SQLAlchemy switches IDENTITY_INSERT on and off around
            # each insert that gives an identity value, and SQL Server then continues numbering after the highest id
            n = 0
            result = s.execute(select(*cols).order_by(*table.primary_key.columns))
            while batch := result.fetchmany(BATCH):
                d.execute(table.insert(), [dict(r._mapping) for r in batch])
                n += len(batch)
            if dst.dialect.name == "postgresql" and table.autoincrement_column is not None and n:
                col = table.autoincrement_column.name
                d.exec_driver_sql(f"SELECT setval(pg_get_serial_sequence('{table.name}', '{col}'), "
                                  f"(SELECT max({col}) FROM {prep.format_table(table)}))")
            copied[table.name] = n
            out(f"  {table.name:<24} {n:>8} rows")
    support_views.install(dst)

    after = _rows(dst)
    wrong = {t: (n, after.get(t)) for t, n in copied.items() if after.get(t) != n}
    if wrong:
        raise SystemExit(f"Row counts differ after the copy: {wrong}")
    return copied


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="src", required=True, help="SQLAlchemy URL of the database to copy from")
    p.add_argument("--to", dest="dst", required=True, help="SQLAlchemy URL of the (empty) database to copy to")
    p.add_argument("--replace", action="store_true", help="delete everything in the target first")
    a = p.parse_args(argv)
    src, dst = make_engine(a.src), make_engine(a.dst)
    print(f"From: {src.url.render_as_string(hide_password=True)}\nTo:   {dst.url.render_as_string(hide_password=True)}")
    t0 = time.time()
    copied = move(src, dst, a.replace)
    print(f"Done: {sum(copied.values())} rows in {len(copied)} tables, {time.time() - t0:.1f} s. Row counts checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

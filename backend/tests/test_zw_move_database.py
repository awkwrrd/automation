"""Moving all data to another database keeps every row and id (here SQLite -> SQLite; PostgreSQL / SQL Server on
the server, see docs/SQL_SERVER.md)."""
import tempfile

import pytest
from sqlalchemy import select

from app.db import engine, make_engine
from app.models import ApiKey, Item, OutboundOrder, User
from app.move_database import move


def test_move_keeps_rows_and_ids(client, admin):
    r = client.post("/api/automation/api-keys", headers=admin, json={"name": "move test", "user_id": 1})  # a row with a key hash
    assert r.status_code == 201, r.text
    dst = make_engine(f"sqlite:///{tempfile.mkdtemp()}/moved.db")
    copied = move(engine, dst, out=lambda *_: None)
    assert copied["items"] > 0 and copied["users"] >= 3
    with engine.connect() as a, dst.connect() as b:
        for model in (Item, OutboundOrder, User, ApiKey):
            cols = list(model.__table__.columns)
            assert a.execute(select(*cols).order_by(model.id)).all() == b.execute(select(*cols).order_by(model.id)).all()
    # a second run refuses to overwrite, --replace starts over
    with pytest.raises(SystemExit, match="already has data"):
        move(engine, dst, out=lambda *_: None)
    assert move(engine, dst, replace=True, out=lambda *_: None) == copied

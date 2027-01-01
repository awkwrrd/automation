"""Every route must commit BEFORE its response is sent: Depends(get_db, scope="function"). With FastAPI's default
("request" scope) the commit ran after the response, and a client reading straight back (create an order, open it)
got 404 on a slower database (seen on SQL Server: "Order not found" right after Create order)."""
import pathlib
import re


def test_every_get_db_dependency_commits_before_the_response():
    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    bad = []
    for f in app_dir.rglob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"Depends\(get_db([^)]*)\)", line):
                if 'scope="function"' not in m.group(1):
                    bad.append(f"{f.relative_to(app_dir)}:{n}")
    assert not bad, "use Depends(get_db, scope=\"function\") in: " + ", ".join(bad)

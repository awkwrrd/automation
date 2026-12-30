"""Data export / import. Named test_zx_ so it runs after the flow tests (it adds data and bumps number sequences)."""
import csv
import io
import json
import zipfile

ITEMS = """sku,name,uom,lot_tracked,unit_cost,supplier,default_location
EXP-001,Export test widget,EA,false,1.50,,
EXP-002,Export test lot item,EA,true,2,,
"""

LOCATIONS = """code,zone,location_type,pickable
EXP-A-01,,BIN,true
EXP-A-02,,SHELF,yes
"""


def _rows(content: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


def _import(client, headers, name, text, dry_run=False, dataset=None):
    data = {"dry_run": "true" if dry_run else "false"}
    if dataset:
        data["dataset"] = dataset
    r = client.post("/api/data/import", headers=headers, data=data,
                    files={"file": (name, text.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def _wh(client, admin):
    return client.get("/api/warehouses", headers=admin).json()[0]["code"]


def test_export_requires_supervisor(client, operator):
    assert client.get("/api/data/export/items.csv", headers=operator).status_code == 403
    assert client.get("/api/data/export/items.csv").status_code == 401


def test_datasets_list(client, admin):
    ds = {d["name"]: d for d in client.get("/api/data/datasets", headers=admin).json()}
    assert list(ds)[:5] == ["warehouses", "zones", "locations", "suppliers", "items"]
    assert ds["items"]["rows"] > 0 and ds["items"]["importable"]
    assert not ds["transactions"]["importable"]
    assert {"name": "sku", "required": True} .items() <= ds["items"]["columns"][0].items()


def test_csv_export_uses_codes_not_ids(client, admin):
    r = client.get("/api/data/export/inventory.csv", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = _rows(r.content)
    assert rows and set(rows[0]) >= {"warehouse", "location", "sku", "qty_on_hand"}
    assert not any(k.endswith("_id") for k in rows[0])
    assert client.get("/api/data/export/nonsense.csv", headers=admin).status_code == 404


def test_zip_export_has_csv_json_and_readme(client, admin):
    r = client.get("/api/data/export/all.zip?scope=all", headers=admin)
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"items.csv", "orders.csv", "receipts.csv", "inventory.csv", "data.json", "README.txt"} <= names
    data = json.loads(z.read("data.json"))
    assert data["manifest"]["scope"] == "all"
    assert len(data["items"]) == len(_rows(z.read("items.csv")))
    assert data["manifest"]["row_counts"]["orders"] == len(data["orders"])


def test_reimporting_an_export_changes_nothing(client, admin):
    r = client.get("/api/data/export/all.zip", headers=admin)
    before = client.get("/api/data/datasets", headers=admin).json()
    res = client.post("/api/data/import", headers=admin,
                      files={"file": ("export.zip", r.content, "application/zip")}).json()
    assert res["errors"] == 0, res
    by = {x["dataset"]: x for x in res["results"]}
    for name in ("warehouses", "zones", "locations", "suppliers", "items", "inventory"):
        assert by[name]["created"] == 0 and by[name]["updated"] == 0, by[name]
    assert by["orders"]["created"] == 0 and by["receipts"]["created"] == 0
    after = client.get("/api/data/datasets", headers=admin).json()
    assert [d["rows"] for d in before if d["name"] != "transactions"] == \
           [d["rows"] for d in after if d["name"] != "transactions"]


def test_dry_run_saves_nothing(client, admin):
    res = _import(client, admin, "items.csv", ITEMS, dry_run=True)
    assert res["dry_run"] and res["results"][0]["created"] == 2
    assert client.get("/api/items/lookup?code=EXP-001", headers=admin).status_code == 404


def test_import_master_data_inventory_orders_receipts(client, admin):
    wh = _wh(client, admin)
    assert _import(client, admin, "locations.csv", LOCATIONS)["results"][0]["created"] == 2
    res = _import(client, admin, "items.csv", ITEMS)["results"][0]
    assert (res["created"], res["errors"]) == (2, [])
    item = client.get("/api/items/lookup?code=EXP-001", headers=admin).json()
    assert item["unit_cost"] in ("1.5000", "1.5", 1.5) and item["name"] == "Export test widget"

    # update by SKU; empty cells leave values alone
    res = _import(client, admin, "items.csv", "sku,name,unit_cost\nEXP-001,Renamed widget,\n")["results"][0]
    assert res["updated"] == 1
    item = client.get("/api/items/lookup?code=EXP-001", headers=admin).json()
    assert item["name"] == "Renamed widget" and float(item["unit_cost"]) == 1.5

    # inventory sets on-hand, posting ADJUST transactions with reason IMPORT
    inv = (f"warehouse,location,sku,lot_number,qty_on_hand\n{wh},EXP-A-01,EXP-001,,25\n"
           f"{wh},EXP-A-02,EXP-002,LOT-1,7\n{wh},EXP-A-02,EXP-002,,3\n")
    res = _import(client, admin, "inventory.csv", inv)["results"][0]
    assert res["created"] == 2 and len(res["errors"]) == 1 and "lot" in res["errors"][0], res
    res = _import(client, admin, "inventory.csv", f"location,sku,qty_on_hand\nEXP-A-01,EXP-001,20\n")["results"][0]
    assert res["updated"] == 1, res
    rows = [r for r in _rows(client.get("/api/data/export/inventory.csv", headers=admin).content) if r["sku"] == "EXP-001"]
    assert [(r["location"], r["qty_on_hand"]) for r in rows] == [("EXP-A-01", "20")]
    txns = [r for r in _rows(client.get("/api/data/export/transactions.csv", headers=admin).content)
            if r["sku"] == "EXP-001"]
    assert [(t["txn_type"], t["qty"], t["reason_code"]) for t in txns] == [("ADJUST", "25", "IMPORT"), ("ADJUST", "-5", "IMPORT")]

    # orders: one row per line, header repeated; created as NEW with the file's number
    orders = ("order_number,warehouse,customer_name,priority,line_no,sku,qty_ordered\n"
              f"ORD900001,{wh},Imported Customer,3,1,EXP-001,4\n"
              f"ORD900001,{wh},Imported Customer,3,2,EXP-002,1\n"
              f"ORD900002,{wh},Bad,3,1,NOPE,1\n")
    res = _import(client, admin, "orders.csv", orders)["results"][0]
    assert res["created"] == 1 and len(res["errors"]) == 1 and "NOPE" in res["errors"][0], res
    found = client.get("/api/orders?q=ORD900001", headers=admin).json()["items"]
    assert found[0]["status"] == "NEW" and found[0]["priority"] == 3
    # Dockyard's own numbering continues after the imported number
    new = client.post("/api/orders", headers=admin, json={
        "warehouse_id": client.get("/api/warehouses", headers=admin).json()[0]["id"],
        "lines": [{"item_id": item["id"], "qty_ordered": 1}]}).json()
    assert new["number"] == "ORD900002"
    # importing again skips the existing order
    res = _import(client, admin, "orders.csv", orders.split("ORD900002")[0])["results"][0]
    assert res["created"] == 0 and res["skipped"] == 1

    receipts = ("receipt_number,order_type,warehouse,line_no,sku,qty_expected,qty_received\n"
                f"RCV900001,ASN,{wh},1,EXP-001,10,4\n")
    res = _import(client, admin, "receipts.csv", receipts)["results"][0]
    assert res["created"] == 1, res
    rows = [r for r in _rows(client.get("/api/data/export/receipts.csv", headers=admin).content)
            if r["receipt_number"] == "RCV900001"]
    assert rows[0]["status"] == "RECEIVING" and rows[0]["qty_received"] == "4"


def test_bad_files_are_reported(client, admin):
    res = _import(client, admin, "items.csv", "name\nNo sku column\n")
    assert res["errors"] == 1 and "missing column(s) sku" in res["results"][0]["errors"][0]
    res = _import(client, admin, "locations.csv", "code,pickable,max_units\nEXP-X,maybe,1.5\n")
    assert "pickable 'maybe' is not true or false" in res["results"][0]["errors"][0]
    r = client.post("/api/data/import", headers=admin, files={"file": ("stuff.csv", b"a,b\n1,2\n", "text/csv")})
    assert r.status_code == 422 and "Cannot tell which data" in r.json()["detail"]
    # a file named differently can still be loaded by choosing the dataset
    res = _import(client, admin, "suppliers export.csv", "code,name\nEXP-SUP,Export supplier\n", dataset="suppliers")
    assert res["results"][0]["created"] == 1
    res = _import(client, admin, "transactions.csv", "created_at\n2026-01-01\n")
    assert "export only" in res["results"][0]["notes"][0]

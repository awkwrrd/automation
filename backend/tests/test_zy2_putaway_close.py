"""Automation closes put-away tasks with whatever it put away (confirmation close=true): less, nothing or more."""


def _received(client, admin, qty):
    item = client.get("/api/items", headers=admin).json()["items"][0]
    rcv = client.post("/api/inbound", headers=admin, json={
        "order_type": "PO", "warehouse_id": 1, "lines": [{"item_id": item["id"], "qty_expected": qty}]}).json()
    task = client.post(f"/api/inbound/{rcv['id']}/receive", headers=admin,
                       json={"line_id": rcv["lines"][0]["id"], "qty": qty}).json()
    return rcv, task, item


def _on_hand(client, admin, item_id, location_id):
    rows = client.get(f"/api/inventory/balances?item_id={item_id}&location_id={location_id}&limit=500", headers=admin).json()["items"]
    return sum(r["qty_on_hand"] for r in rows)


def _confirm(client, admin, task_id, qty, close=True):
    return client.post("/api/automation/confirmations", headers=admin,
                       json={"confirmations": [{"task_id": task_id, "qty": qty, "close": close}]}).json()[0]


def test_short_putaway_closes_task_and_flags_receipt(client, admin):
    rcv, task, item = _received(client, admin, 5)
    dock, dest = task["from_location"]["id"], task["to_location"]["id"]
    dock_before, dest_before = _on_hand(client, admin, item["id"], dock), _on_hand(client, admin, item["id"], dest)
    r = _confirm(client, admin, task["id"], 3)
    assert r["ok"] and r["status"] == "COMPLETE" and r["qty_done"] == 3, r
    assert _on_hand(client, admin, item["id"], dest) == dest_before + 3
    assert _on_hand(client, admin, item["id"], dock) == dock_before - 3   # 2 stay at the dock
    got = client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()
    assert got["putaway_issue"] == f"Put away 3 of 5 {item['sku']} (task {task['id']}): 2 left at {task['from_location']['code']}"
    assert got["putaway_issue_at"]
    listed = [x for x in client.get("/api/inbound", headers=admin).json()["items"] if x["id"] == rcv["id"]][0]
    assert listed["putaway_issue"]
    # a re-send of the same update is refused as already complete (the SOFTBOT treats that as safe)
    again = _confirm(client, admin, task["id"], 3)
    assert not again["ok"] and again["status"] == "COMPLETE"
    cleared = client.post(f"/api/inbound/{rcv['id']}/clear-putaway-issue", headers=admin).json()
    assert cleared["putaway_issue"] is None and cleared["putaway_issue_at"] is None


def test_nothing_put_away_cancels_task(client, admin):
    rcv, task, item = _received(client, admin, 4)
    dock = task["from_location"]["id"]
    before = _on_hand(client, admin, item["id"], dock)
    r = _confirm(client, admin, task["id"], 0)
    assert r["ok"] and r["status"] == "CANCELLED" and r["qty_done"] == 0, r
    assert _on_hand(client, admin, item["id"], dock) == before
    assert "Put away 0 of 4" in client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()["putaway_issue"]


def test_over_putaway_adds_extra_to_stock(client, admin):
    rcv, task, item = _received(client, admin, 3)
    dock, dest = task["from_location"]["id"], task["to_location"]["id"]
    dock_before, dest_before = _on_hand(client, admin, item["id"], dock), _on_hand(client, admin, item["id"], dest)
    r = _confirm(client, admin, task["id"], 5)
    assert r["ok"] and r["status"] == "COMPLETE" and r["qty_done"] == 3, r
    assert _on_hand(client, admin, item["id"], dest) == dest_before + 5
    assert _on_hand(client, admin, item["id"], dock) == dock_before - 3
    issue = client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()["putaway_issue"]
    assert issue == f"Put away 2 more {item['sku']} than sent (task {task['id']}): added to stock at {task['to_location']['code']}"
    txns = client.get(f"/api/inventory/transactions?item_id={item['id']}&limit=50", headers=admin).json()["items"]
    assert any(t.get("reason_code") == "PUTAWAY_OVER" and t["qty"] == 2 and t["to_location"]["id"] == dest for t in txns), txns


def test_full_putaway_and_without_close_unchanged(client, admin):
    rcv, task, _ = _received(client, admin, 2)
    r = _confirm(client, admin, task["id"], 2)
    assert r["ok"] and r["status"] == "COMPLETE"
    assert client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()["putaway_issue"] is None
    # without close, a short confirmation still leaves the task in progress (as before)
    rcv2, task2, _ = _received(client, admin, 4)
    r2 = _confirm(client, admin, task2["id"], 1, close=False)
    assert r2["ok"] and r2["status"] == "IN_PROGRESS"
    assert not _confirm(client, admin, task2["id"], 0, close=False)["ok"]   # 0 without close is still refused

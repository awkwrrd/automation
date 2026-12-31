"""KFX (via its SOFTBOT) reports that it did not take an order or receipt; Dockyard marks it until re-sent,
confirmed or cleared."""


def _order(client, admin):
    orders = client.get("/api/orders?status=RELEASED", headers=admin).json()["items"]
    return orders[0] if orders else client.get("/api/orders", headers=admin).json()["items"][0]


def test_rejection_marks_order_and_clears(client, admin, operator):
    o = _order(client, admin)
    body = {"rejections": [{"reference": o["number"], "task_type": "PICK",
                            "reason": "error 3012 - Order Number already exists"}]}
    r = client.post("/api/automation/rejections", headers=operator, json=body)
    assert r.status_code == 200 and r.json() == [{"reference": o["number"], "ok": True, "kind": "order",
                                                   "number": o["number"], "error": None}]
    got = client.get(f"/api/orders/{o['id']}", headers=admin).json()
    assert got["exception"] == "KFX did not take it: error 3012 - Order Number already exists" and got["exception_at"]
    listed = [x for x in client.get("/api/orders", headers=admin).json()["items"] if x["id"] == o["id"]][0]
    assert listed["exception"].startswith("KFX did not take it")
    # status and tasks untouched
    assert got["status"] == o["status"]

    assert client.post(f"/api/orders/{o['id']}/clear-exception", headers=operator).status_code == 403
    cleared = client.post(f"/api/orders/{o['id']}/clear-exception", headers=admin).json()
    assert cleared["exception"] is None and cleared["exception_at"] is None


def test_unknown_reference_and_receipt_with_task_suffix(client, admin):
    r = client.post("/api/automation/rejections", headers=admin,
                    json={"rejections": [{"reference": "NOPE-1", "reason": "x"}]}).json()
    assert r[0]["ok"] is False and r[0]["error"] == "Order or receipt not found"
    rec = client.get("/api/inbound", headers=admin).json()["items"][0]
    r = client.post("/api/automation/rejections", headers=admin, json={"rejections": [
        {"reference": f"{rec['number']}-81", "task_type": "PUTAWAY", "reason": "503 - ServiceUnavailable"}]}).json()
    assert r[0] == {"reference": f"{rec['number']}-81", "ok": True, "kind": "receipt", "number": rec["number"], "error": None}
    got = client.get(f"/api/inbound/{rec['id']}", headers=admin).json()
    assert got["exception"] == "KFX did not take it: 503 - ServiceUnavailable"
    assert client.post(f"/api/inbound/{rec['id']}/clear-exception", headers=admin).json()["exception"] is None
    assert client.post("/api/automation/rejections", headers=admin, json={"rejections": []}).json() == []


def test_confirmation_clears_the_exception(client, admin):
    item = client.get("/api/items", headers=admin).json()["items"][0]
    rcv = client.post("/api/inbound", headers=admin, json={
        "order_type": "PO", "warehouse_id": 1, "lines": [{"item_id": item["id"], "qty_expected": 3}]}).json()
    task = client.post(f"/api/inbound/{rcv['id']}/receive", headers=admin,
                       json={"line_id": rcv["lines"][0]["id"], "qty": 3}).json()
    client.post("/api/automation/rejections", headers=admin, json={"rejections": [
        {"reference": f"{rcv['number']}-{task['id']}", "task_type": "PUTAWAY", "reason": "down"}]})
    assert client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()["exception"]
    res = client.post("/api/automation/confirmations", headers=admin,
                      json={"confirmations": [{"task_id": task["id"], "qty": 3}]}).json()
    assert res[0]["ok"], res
    assert client.get(f"/api/inbound/{rcv['id']}", headers=admin).json()["exception"] is None


def test_resend_from_message_log_clears_the_exception(client, admin):
    from app.db import SessionLocal
    from app.models import IntegrationEndpoint, MessageStatus, OutboundMessage
    o = _order(client, admin)
    client.post("/api/automation/rejections", headers=admin, json={"rejections": [{"reference": o["number"], "reason": "x"}]})
    with SessionLocal() as db:
        ep = IntegrationEndpoint(name="rejection test", url="http://127.0.0.1:9/x", events="order.released", active=False)
        db.add(ep)
        db.flush()
        m = OutboundMessage(endpoint_id=ep.id, event="order.released", reference=o["number"], payload="{}",
                            status=MessageStatus.SENT)
        db.add(m)
        db.commit()
        mid = m.id
    assert client.post(f"/api/automation/messages/{mid}/retry", headers=admin).status_code == 200
    assert client.get(f"/api/orders/{o['id']}", headers=admin).json()["exception"] is None
    with SessionLocal() as db:  # don't leave a pending message for later tests
        db.get(OutboundMessage, mid).status = MessageStatus.CANCELLED
        db.commit()


def test_message_log_shows_not_taken_and_filters_it(client, admin):
    from app.db import SessionLocal
    from app.models import IntegrationEndpoint, MessageStatus, OutboundMessage
    o = _order(client, admin)
    with SessionLocal() as db:
        ep = IntegrationEndpoint(name="not taken test", url="http://127.0.0.1:9/x", events="order.released", active=False)
        db.add(ep)
        db.flush()
        handover = OutboundMessage(endpoint_id=ep.id, event="order.released", reference=o["number"], payload="{}",
                                   status=MessageStatus.SENT)
        other = OutboundMessage(endpoint_id=ep.id, event="task.cancelled", reference=o["number"], payload="{}",
                                status=MessageStatus.SENT)
        db.add_all([handover, other])
        db.commit()
        hid, oid = handover.id, other.id
    client.post("/api/automation/rejections", headers=admin, json={"rejections": [
        {"reference": o["number"], "reason": "error 3012 - Order Number already exists"}]})

    items = {m["id"]: m for m in client.get("/api/automation/messages", headers=admin).json()["items"]}
    assert items[hid]["not_taken"] == "KFX did not take it: error 3012 - Order Number already exists"
    assert items[oid]["not_taken"] is None  # only the hand-over is the one to re-send
    only = client.get("/api/automation/messages?status=NOT_TAKEN", headers=admin).json()
    assert [m["id"] for m in only["items"]] == [hid] and only["total"] == 1
    assert client.get(f"/api/automation/messages/{hid}", headers=admin).json()["not_taken"]

    r = client.post(f"/api/automation/messages/{hid}/retry", headers=admin).json()
    assert r["not_taken"] is None
    assert client.get("/api/automation/messages?status=NOT_TAKEN", headers=admin).json()["total"] == 0
    with SessionLocal() as db:
        for mid in (hid, oid):
            db.get(OutboundMessage, mid).status = MessageStatus.CANCELLED
        db.commit()

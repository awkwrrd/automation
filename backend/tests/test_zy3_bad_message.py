"""Demo tools: one order's hand-over message goes out with a mistake; the corrected message is sent on request."""
import json
import time

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import IntegrationEndpoint, MessageStatus, OutboundMessage


@pytest.fixture()
def order_endpoint(monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", True)
    with SessionLocal() as db:
        ep = IntegrationEndpoint(name=f"bad message test {time.time()}", url="http://127.0.0.1:9/x", active=True,
                                 events="order.released", payload_format="ORDER")
        db.add(ep)
        db.commit()
        ep_id = ep.id
    yield ep_id
    with SessionLocal() as db:   # don't leave pending messages for later tests
        for m in db.query(OutboundMessage).filter(OutboundMessage.endpoint_id == ep_id):
            m.status = MessageStatus.CANCELLED
        ep = db.get(IntegrationEndpoint, ep_id)
        ep.events, ep.active = "", False
        db.commit()


def _order(client, admin):
    item = [i for i in client.get("/api/items?active=true&limit=1000", headers=admin).json()["items"] if i["available"] >= 2][0]
    o = client.post("/api/orders", headers=admin, json={"warehouse_id": 1, "lines": [{"item_id": item["id"], "qty_ordered": 1}]}).json()
    return o, item


def _messages(ep_id, number):
    with SessionLocal() as db:
        return [(m.id, json.loads(m.payload), m.status) for m in
                db.query(OutboundMessage).filter(OutboundMessage.endpoint_id == ep_id, OutboundMessage.reference == number)]


def test_bad_message_and_fix(client, admin, order_endpoint):
    o, item = _order(client, admin)
    assert client.post("/api/demo/bad-message", headers=admin, json={"order": o["number"]}).json()["armed"] == o["number"]
    client.post(f"/api/orders/{o['id']}/release", headers=admin)
    (mid, sent, _), = _messages(order_endpoint, o["number"])
    assert sent["OrderNumber"] == o["number"] and "Sku" not in sent["Lines"][0]
    got = client.get(f"/api/demo/bad-message/{o['number']}", headers=admin).json()
    assert got["message_id"] == mid and got["problem"].startswith("Line 1 was sent without its SKU (" + item["sku"])
    assert "Sku" not in got["bad"]["Lines"][0] and got["corrected"]["Lines"][0]["Sku"] == item["sku"]
    with SessionLocal() as db:   # as if the SBP had refused it
        m = db.get(OutboundMessage, mid)
        m.status, m.response_code, m.response_body, m.attempts = MessageStatus.FAILED, 400, '{"errors": ["Sku is required"]}', 1
        db.commit()
    fixed = client.post(f"/api/demo/bad-message/{o['number']}/fix", headers=admin).json()
    assert fixed["status"] == "PENDING"
    (mid2, resent, status), = _messages(order_endpoint, o["number"])
    assert mid2 == mid and resent["Lines"][0]["Sku"] == item["sku"] and status == "PENDING"


def test_only_armed_orders_and_unknown(client, admin, order_endpoint):
    o, _ = _order(client, admin)
    client.post(f"/api/orders/{o['id']}/release", headers=admin)
    (_, sent, _), = _messages(order_endpoint, o["number"])
    assert "Sku" in sent["Lines"][0]
    assert client.get(f"/api/demo/bad-message/{o['number']}", headers=admin).status_code == 404
    assert client.post("/api/demo/bad-message/NOPE/fix", headers=admin).status_code == 404


def test_wms_down_refuses_confirmations(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", True)
    assert client.post("/api/demo/wms-down", headers=admin, json={"on": True}).json() == {"wms_down": True}
    assert client.get("/api/demo/status", headers=admin).json()["wms_down"] is True
    r = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": []})
    assert r.status_code == 503 and "not taking updates" in r.json()["detail"]
    assert client.post("/api/demo/wms-down", headers=admin, json={"on": False}).json() == {"wms_down": False}
    assert client.post("/api/automation/confirmations", headers=admin, json={"confirmations": []}).status_code == 200


def test_restock_tops_up_pickable_stock(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", True)
    r = client.post("/api/demo/restock", headers=admin, json={"warehouse_id": 1, "minimum": 500, "top_up_to": 600}).json()
    assert r["items"] > 0 and all(x["qty"] > 0 for x in r["restocked"])
    # every item now has at least 500 pickable: a big order releases
    item = client.get("/api/items?active=true&limit=1000", headers=admin).json()["items"][0]
    o = client.post("/api/orders", headers=admin, json={"warehouse_id": 1, "lines": [{"item_id": item["id"], "qty_ordered": 450}]}).json()
    rel = client.post(f"/api/orders/{o['id']}/release", headers=admin)
    assert rel.status_code == 200 and rel.json()["status"] == "RELEASED", rel.text
    again = client.post("/api/demo/restock", headers=admin, json={"warehouse_id": 1, "minimum": 10, "top_up_to": 40}).json()
    assert all(x["sku"] != item["sku"] for x in again["restocked"])   # still well above the minimum
    txns = client.get(f"/api/inventory/transactions?item_id={item['id']}&limit=20", headers=admin).json()["items"]
    assert any(t.get("reason_code") == "DEMO_RESTOCK" for t in txns)
    client.post(f"/api/orders/{o['id']}/cancel", headers=admin)


def test_off_without_demo_tools(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", False)
    assert client.post("/api/demo/bad-message", headers=admin, json={"order": "X"}).status_code == 404


@pytest.mark.parametrize("fault,check", [
    ("missing_quantity", lambda bad, good: "Quantity" not in bad["Lines"][0]["Tasks"][0] and good["Lines"][0]["Tasks"][0]["Quantity"] == 1),
    ("quantity_as_text", lambda bad, good: bad["Lines"][0]["Tasks"][0]["Quantity"] == "1 each" and good["Lines"][0]["Tasks"][0]["Quantity"] == 1),
    ("task_id_as_text", lambda bad, good: bad["Lines"][0]["Tasks"][0]["TaskId"] == "T-%d" % good["Lines"][0]["Tasks"][0]["TaskId"]),
    ("bad_date", lambda bad, good: bad["OccurredAt"] == "12/31/2026 7:00 PM" and good["OccurredAt"].startswith("20")),
])
def test_bad_message_variants(client, admin, order_endpoint, fault, check):
    o, _ = _order(client, admin)
    assert client.post("/api/demo/bad-message", headers=admin, json={"order": o["number"], "fault": fault}).status_code == 200
    client.post(f"/api/orders/{o['id']}/release", headers=admin)
    got = client.get(f"/api/demo/bad-message/{o['number']}", headers=admin).json()
    assert got["fault"] == fault and got["mark"]["bad"] and got["problem"], got
    assert check(got["bad"], got["corrected"]), got
    (_, sent, _), = _messages(order_endpoint, o["number"])
    assert sent == got["bad"]

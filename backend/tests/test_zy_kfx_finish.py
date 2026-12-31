"""Demo tools: the mock KFX finishes the orders and receipts Dockyard handed over, by sending KFX's "order updated"
notifications to the SOFTBOT Platform (here a fake one that records them)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import IntegrationEndpoint, Task
from app.services import kfx_sim


@pytest.fixture()
def sbp(monkeypatch):
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append({"path": self.path, "key": self.headers.get("X-API-Key"), "body": json.loads(body)})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "demo_tools", True)
    monkeypatch.setattr(settings, "mock_kfx_sbp_url", "")
    with SessionLocal() as db:
        ep = IntegrationEndpoint(name=f"fake SBP {time.time()}", active=False, auth_type="HEADER", auth_header="X-API-Key",
                                 auth_value="sbp-key", events="order.released",
                                 url=f"http://127.0.0.1:{srv.server_address[1]}/api/poc/generic-wms/events")
        db.add(ep)
        db.commit()
        ep_id = ep.id
    kfx_sim.STATE.jobs.clear()
    yield got, ep_id
    srv.shutdown()
    kfx_sim.STATE.jobs.clear()


def _hand_over(task_ids, ep_id):
    with SessionLocal() as db:
        for tid in task_ids:
            db.get(Task, tid).dispatch_endpoint_id = ep_id
        db.commit()


def _released_order(client, admin, qty=2):
    item = [i for i in client.get("/api/items?active=true&limit=1000", headers=admin).json()["items"] if i["available"] >= qty][0]
    o = client.post("/api/orders", headers=admin, json={"warehouse_id": 1, "channel": "MANUAL",
                                                        "lines": [{"item_id": item["id"], "qty_ordered": qty}]}).json()
    rel = client.post(f"/api/orders/{o['id']}/release", headers=admin).json()
    tasks = [t["id"] for t in client.get(f"/api/tasks?order_id={o['id']}", headers=admin).json()["items"]]
    if not tasks:  # older task listing without the order filter
        with SessionLocal() as db:
            tasks = [t.id for t in db.query(Task).filter(Task.order_id == o["id"]).all()]
    return rel["number"], o["id"], tasks, item


def _received_task(client, admin):
    item = client.get("/api/items", headers=admin).json()["items"][0]
    rcv = client.post("/api/inbound", headers=admin, json={
        "order_type": "PO", "warehouse_id": 1, "lines": [{"item_id": item["id"], "qty_expected": 4}]}).json()
    task = client.post(f"/api/inbound/{rcv['id']}/receive", headers=admin,
                       json={"line_id": rcv["lines"][0]["id"], "qty": 4}).json()
    return rcv["number"], task["id"], item


def test_finish_now_sends_kfx_updates_for_order_and_receipt(client, admin, sbp):
    got, ep_id = sbp
    number, _, picks, item = _released_order(client, admin)
    rcv, put, rcv_item = _received_task(client, admin)
    _hand_over(picks + [put], ep_id)

    st = client.get("/api/demo/status", headers=admin).json()["kfx_finish"]
    assert st["held_orders"] >= 1 and st["held_receipts"] >= 1

    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number], "receipts": [rcv]}).json()
    assert r["scheduled"] == 2 and r["sent"] == 2 and r["failed"] == 0, r
    out = [g for g in got if g["path"] == "/kfx/goods-out-order"][0]
    assert out["key"] == "sbp-key"
    b = out["body"]
    assert b["OrderNumber"] == number and b["Status"] == 5 and b["TransactionId"]
    assert sorted(int(line["Id"]) for line in b["Lines"]) == sorted(picks)
    assert all(line["Status"] == 5 and line["ActualQuantity"] == line["Quantity"] and line["Sku"] == item["sku"]
               and line["UnitType"] for line in b["Lines"])
    gin = [g for g in got if g["path"] == "/kfx/goods-in-order"][0]["body"]
    assert gin["OrderNumber"] == f"{rcv}-{put}" and gin["Status"] == 6 and gin["ContainerBarcode"]
    assert gin["Lines"] == [{"Id": str(put), "Sku": rcv_item["sku"], "UnitType": gin["Lines"][0]["UnitType"],
                             "Quantity": 4, "ActualQuantity": 4}]

    # asking again straight away sends nothing twice
    again = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number], "receipts": [rcv]}).json()
    assert again["scheduled"] == 0 and len(got) == 2


def test_delayed_finish_and_shorts(client, admin, sbp):
    got, ep_id = sbp
    number, _, picks, _ = _released_order(client, admin, qty=3)
    _hand_over(picks, ep_id)
    r = client.post("/api/demo/kfx-finish", headers=admin,
                    json={"orders": [number], "receipts": [], "delay_min": 0.05, "delay_max": 0.1, "short_percent": 100}).json()
    assert r["scheduled"] == 1 and r["sent"] == 0 and not got
    assert client.get("/api/demo/status", headers=admin).json()["kfx_finish"]["pending"] == 1
    time.sleep(0.2)
    with httpx.Client(timeout=5) as c:
        assert kfx_sim.run_due(c) == 1
    b = got[0]["body"]
    assert all(line["Status"] == 9 and line["ActualQuantity"] < line["Quantity"] for line in b["Lines"])
    assert client.get("/api/demo/status", headers=admin).json()["kfx_finish"]["pending"] == 0


def test_not_taken_orders_are_not_finished_and_cancel(client, admin, sbp):
    got, ep_id = sbp
    number, oid, picks, _ = _released_order(client, admin)
    _hand_over(picks, ep_id)
    client.post("/api/automation/rejections", headers=admin, json={"rejections": [{"reference": number, "reason": "x"}]})
    assert number not in kfx_sim.held(SessionLocal())["orders"]
    assert client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number]}).json()["scheduled"] == 0
    client.post(f"/api/orders/{oid}/clear-exception", headers=admin)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number], "delay_min": 60, "delay_max": 60}).json()
    assert r["scheduled"] == 1
    assert client.post("/api/demo/kfx-finish/cancel", headers=admin).json()["cancelled"] == 1
    assert not got


def test_cancelled_order(client, admin, sbp):
    got, ep_id = sbp
    keep, _, picks1, _ = _released_order(client, admin)
    gone, _, picks2, _ = _released_order(client, admin)
    _hand_over(picks1 + picks2, ep_id)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [keep, gone], "cancel": [gone]}).json()
    assert r["sent"] == 2 and r["cancelled"] == [gone], r
    by = {g["body"]["OrderNumber"]: g["body"] for g in got}
    assert by[gone]["Status"] == 8 and all(line["Status"] == 8 and line["ActualQuantity"] == 0 for line in by[gone]["Lines"])
    assert by[keep]["Status"] == 5 and all(line["Status"] == 5 for line in by[keep]["Lines"])


def test_finish_now_is_not_sent_twice_by_the_worker(client, admin, sbp, monkeypatch):
    """The request sends due-now jobs itself; the background worker running at the same moment must not send them too."""
    got, ep_id = sbp
    number, _, picks, _ = _released_order(client, admin)
    _hand_over(picks, ep_id)
    real_send = kfx_sim.send

    def send_and_race(job, db, c):
        with httpx.Client(timeout=5) as other:   # the worker wakes up while this request is still sending
            assert kfx_sim.run_due(other) == 0
        real_send(job, db, c)

    monkeypatch.setattr(kfx_sim, "send", send_and_race)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number]}).json()
    assert r["sent"] == 1 and len(got) == 1


def test_receipt_outcomes(client, admin, sbp, monkeypatch):
    got, ep_id = sbp
    items = client.get("/api/items", headers=admin).json()["items"][:4]
    rcv = client.post("/api/inbound", headers=admin, json={"order_type": "PO", "warehouse_id": 1, "lines": [
        {"item_id": it["id"], "qty_expected": 6} for it in items]}).json()
    tasks = [client.post(f"/api/inbound/{rcv['id']}/receive", headers=admin,
                         json={"line_id": ln["id"], "qty": 6}).json()["id"] for ln in rcv["lines"]]
    _hand_over(tasks, ep_id)
    refs = [f"{rcv['number']}-{t}" for t in tasks]
    outcomes = dict(zip(refs, ["short", "cancel", "over", "steps"]))
    monkeypatch.setattr(kfx_sim, "STEP_SECONDS", 0.05)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"receipts": [rcv["number"]], "outcomes": outcomes}).json()
    assert r["scheduled"] == 4 and r["sent"] == 4 and r["outcomes"] == outcomes and r["cancelled"] == [refs[1]], r
    final = {g["body"]["OrderNumber"]: g["body"] for g in got if g["path"] == "/kfx/goods-in-order"}
    short, cancel, over = final[refs[0]]["Lines"][0], final[refs[1]], final[refs[2]]["Lines"][0]
    assert short["ActualQuantity"] == 4 and final[refs[0]]["Status"] == 6
    assert cancel["Status"] == 9 and cancel["Lines"][0]["ActualQuantity"] == 0
    assert over["ActualQuantity"] == 8 and over["AllowableOverQuantity"] == 2 and over["TopOff"] is True
    # steps: the partial update now, the final one later from the worker
    partial = [g["body"] for g in got if g["path"] == "/kfx/goods-in-line/partial"]
    assert len(partial) == 1 and partial[0]["OrderNumber"] == refs[3] and partial[0]["Id"] == str(tasks[3]) and partial[0]["ActualQuantity"] == 3
    assert refs[3] not in final
    time.sleep(0.1)
    with httpx.Client(timeout=5) as c:
        assert kfx_sim.run_due(c) == 1
    last = [g["body"] for g in got if g["path"] == "/kfx/goods-in-order" and g["body"]["OrderNumber"] == refs[3]]
    assert len(last) == 1 and last[0]["Lines"][0]["ActualQuantity"] == 6 and last[0]["Status"] == 6


def test_include_not_taken_finishes_orders_resent_from_the_sbp(client, admin, sbp):
    got, ep_id = sbp
    number, oid, picks, _ = _released_order(client, admin)
    _hand_over(picks, ep_id)
    client.post("/api/automation/rejections", headers=admin, json={"rejections": [{"reference": number, "reason": "503"}]})
    assert client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number]}).json()["scheduled"] == 0
    # everything-held never includes not-taken orders, even with the flag
    assert number not in client.post("/api/demo/kfx-finish", headers=admin, json={"include_not_taken": True, "delay_min": 60,
                                                                                   "delay_max": 60}).json()["orders"]
    client.post("/api/demo/kfx-finish/cancel", headers=admin)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number], "include_not_taken": True}).json()
    assert r["sent"] == 1 and got[-1]["body"]["OrderNumber"] == number, r


def test_off_without_demo_tools(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", False)
    assert client.post("/api/demo/kfx-finish", headers=admin, json={}).status_code == 404


def test_repeat_sends_the_same_update_twice_even_after_the_task_closed(client, admin, sbp):
    """Duplicate-update demo: KFX did not hear the 200 and sends the same update again, after Dockyard closed the task."""
    got, ep_id = sbp
    number, _, picks, _ = _released_order(client, admin)
    rcv, put, _ = _received_task(client, admin)
    _hand_over(picks + [put], ep_id)
    r = client.post("/api/demo/kfx-finish", headers=admin, json={"orders": [number], "receipts": [rcv], "repeat": [number, rcv]}).json()
    assert r["sent"] == 2 and sorted(r["repeated"]) == sorted([number, f"{rcv}-{put}"]), r
    assert len(got) == 2
    # the SOFTBOT confirmed them: Dockyard closed the tasks
    confs = [{"task_id": t, "qty": 2} for t in picks] + [{"task_id": put, "qty": 4, "close": True}]
    res = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": confs}).json()
    assert all(x["ok"] for x in res), res
    for j in kfx_sim.STATE.jobs.values():
        j.due = 0
    with httpx.Client(timeout=5) as c:
        assert kfx_sim.run_due(c) == 2
    assert len(got) == 4
    assert got[2]["body"] == got[0]["body"] and got[3]["body"] == got[1]["body"]   # byte for byte, same TransactionId
    assert all(j.state == "sent" for j in kfx_sim.STATE.jobs.values())
    with httpx.Client(timeout=5) as c:
        assert kfx_sim.run_due(c) == 0   # only twice
    # a repeated confirmation is a safe no-op for Dockyard
    again = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": confs}).json()
    assert all(not x["ok"] and x["status"] == "COMPLETE" and x["duplicate"] is True for x in again), again


def test_repeated_cancel_is_a_duplicate_but_a_quantity_for_a_cancelled_task_is_not(client, admin, sbp):
    """A cancelled put-away (KFX: qty 0, close) ends CANCELLED; the same cancel again is a duplicate, a real qty is not.
    (A cancelled pick ends COMPLETE with 0 picked, so its repeat is already a plain COMPLETE duplicate.)"""
    _rcv, put, _ = _received_task(client, admin)
    cancel = [{"task_id": put, "qty": 0, "close": True}]
    first = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": cancel}).json()
    assert first[0]["ok"] and first[0]["status"] == "CANCELLED", first
    again = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": cancel}).json()
    assert not again[0]["ok"] and again[0]["status"] == "CANCELLED" and again[0]["duplicate"] is True, again
    real = client.post("/api/automation/confirmations", headers=admin, json={"confirmations": [{"task_id": put, "qty": 4, "close": True}]}).json()
    assert not real[0]["ok"] and not real[0].get("duplicate"), real

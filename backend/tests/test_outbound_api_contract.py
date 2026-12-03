"""Contract test: every message the WMS sends must match docs/wms-outbound-api/openapi.yaml.
If this fails, fix the WMS change, or update tools/build_outbound_openapi.py (+ examples) and regenerate."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from app.services.dispatcher import dispatch_once

API = yaml.safe_load((Path(__file__).resolve().parents[2] / "docs" / "wms-outbound-api" / "openapi.yaml").read_text())
REGISTRY = Registry().with_resource("urn:api", Resource.from_contents(
    {"$schema": "https://json-schema.org/draft/2020-12/schema", **API}))
SCHEMA_FOR = {  # (format, event) -> component schema
    **{("ORDER", e): "PerOrderOrderMessage" for e in ("wave.released", "order.released", "test")},
    ("ORDER", "task.cancelled"): "PerOrderTaskCancelledMessage", ("ORDER", "putaway.created"): "PerOrderPutawayMessage",
    ("STANDARD", "wave.released"): "StdWaveReleased", ("STANDARD", "order.released"): "StdOrderReleased",
    ("STANDARD", "task.cancelled"): "StdTaskCancelled", ("STANDARD", "putaway.created"): "StdPutawayCreated",
    ("STANDARD", "test"): "StdTest",
}


def errors(schema_name, body):
    v = Draft202012Validator({"$ref": f"urn:api#/components/schemas/{schema_name}"}, registry=REGISTRY,
                             format_checker=Draft202012Validator.FORMAT_CHECKER)
    return [f"{'/'.join(map(str, e.path))}: {e.message}" for e in v.iter_errors(body)]


class Capture(BaseHTTPRequestHandler):
    got: list = []

    def do_POST(self):
        Capture.got.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def run_scenario(client, admin, fmt: str) -> list:
    """Create an endpoint in the given format, trigger every event, return what it received."""
    srv = HTTPServer(("127.0.0.1", 0), Capture)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Capture.got = []
    ep = ok(client.post("/api/automation/endpoints", headers=admin, json={
        "name": f"CONTRACT-{fmt}", "url": f"http://127.0.0.1:{srv.server_port}/in", "warehouse_id": 1,
        "events": ["wave.released", "order.released", "putaway.created", "task.cancelled", "test"],
        "payload_format": fmt, "signing_secret": "whsec_contract"}), 201)
    try:
        item = ok(client.post("/api/items", headers=admin, json={"sku": f"CONTRACT-{fmt}", "name": "Contract item",
                                                                 "unit_type": "LINEAR", "weight": "1.5"}), 201)
        loc = client.get("/api/locations/lookup", params={"code": "B-04-01"}, headers=admin).json()
        ok(client.post("/api/inventory/adjust", headers=admin, json={"item_id": item["id"], "location_id": loc["id"],
                                                                    "qty": 20, "reason_code": "FOUND"}))
        mk = lambda q: ok(client.post("/api/orders", headers=admin, json={
            "warehouse_id": 1, "category": "CONSOLIDATION", "lines": [{"item_id": item["id"], "qty_ordered": q}]}), 201)
        o1, o2, o3 = mk(2), mk(1), mk(3)
        w = ok(client.post("/api/waves", headers=admin, json={"warehouse_id": 1, "order_ids": [o1["id"], o2["id"]]}), 201)
        ok(client.post(f"/api/waves/{w['id']}/release", headers=admin))
        ok(client.post(f"/api/orders/{o3['id']}/release", headers=admin))
        ok(client.post(f"/api/orders/{o3['id']}/cancel", headers=admin))
        rc = ok(client.post("/api/inbound", headers=admin, json={"warehouse_id": 1,
                                                                "lines": [{"item_id": item["id"], "qty_expected": 4}]}), 201)
        ok(client.post(f"/api/inbound/{rc['id']}/receive", headers=admin, json={"line_id": rc["lines"][0]["id"], "qty": 4}))
        with httpx.Client() as http:
            while dispatch_once(http):
                pass
        ok(client.post(f"/api/automation/endpoints/{ep['id']}/test", headers=admin))
    finally:
        body = {**ep, "active": False}
        for k in ("id", "auth_value_hint", "has_signing_secret", "created_at", "pending", "failed", "last_sent_at"):
            body.pop(k, None)
        ok(client.put(f"/api/automation/endpoints/{ep['id']}", headers=admin, json=body))
        srv.shutdown()
    return Capture.got


def check(fmt, got):
    events = sorted({b.get("Event") or b.get("event") for _, b in got})
    assert events == ["order.released", "putaway.created", "task.cancelled", "test", "wave.released"], events
    documented_headers = {p["name"].lower() for p in API["webhooks"]["perOrder.test"]["post"]["parameters"]}
    for headers, body in got:
        ev = body.get("Event") or body.get("event")
        assert errors(SCHEMA_FOR[(fmt, ev)], body) == [], (fmt, ev, errors(SCHEMA_FOR[(fmt, ev)], body)[:5])
        sent = {k.lower() for k in headers} - {"host", "content-length", "accept", "accept-encoding", "connection"}
        assert sent <= documented_headers, sent - documented_headers
        assert headers["X-WMS-Event"] == ev


def test_per_order_format_matches_openapi(client, admin):
    got = run_scenario(client, admin, "ORDER")
    check("ORDER", got)
    assert sum(1 for _, b in got if b["Event"] == "wave.released") == 2   # one message per order in the wave


def test_standard_format_matches_openapi(client, admin):
    got = run_scenario(client, admin, "STANDARD")
    check("STANDARD", got)
    assert sum(1 for _, b in got if b["event"] == "wave.released") == 1   # one message per wave

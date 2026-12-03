"""Contract test: what the WMS actually sends (per-order format) must match docs/softbot/schemas.
If this fails, either fix the WMS change or update the schemas/examples/doc in docs/softbot together."""
import json
import re
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

from app.services.dispatcher import dispatch_once

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "docs" / "softbot" / "schemas"


# ---------------------------------------------------------------- minimal JSON Type Definition (RFC 8927) validator
def jtd_errors(schema, value, defs=None, path="$"):
    defs = schema.get("definitions", defs or {}) if path == "$" else defs
    if schema.get("nullable") and value is None:
        return []
    if "ref" in schema:
        return jtd_errors(defs[schema["ref"]], value, defs, path)
    if "type" in schema:
        t = schema["type"]
        ok = {"string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
              "int32": lambda v: (isinstance(v, int) and not isinstance(v, bool) and -2**31 <= v < 2**31)
              or (isinstance(v, float) and v.is_integer()),
              "float64": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
              "timestamp": lambda v: isinstance(v, str) and _is_ts(v)}[t](value)
        return [] if ok else [f"{path}: expected {t}, got {value!r}"]
    if "elements" in schema:
        if not isinstance(value, list):
            return [f"{path}: expected array"]
        return [e for i, v in enumerate(value) for e in jtd_errors(schema["elements"], v, defs, f"{path}[{i}]")]
    if "values" in schema:
        if not isinstance(value, dict):
            return [f"{path}: expected object"]
        return [e for k, v in value.items() for e in jtd_errors(schema["values"], v, defs, f"{path}.{k}")]
    if "discriminator" in schema:
        tag = schema["discriminator"]
        if not isinstance(value, dict) or value.get(tag) not in schema["mapping"]:
            return [f"{path}.{tag}: unknown or missing tag {value.get(tag) if isinstance(value, dict) else value!r}"]
        return jtd_errors(schema["mapping"][value[tag]], {k: v for k, v in value.items() if k != tag}, defs, path)
    if "properties" in schema or "optionalProperties" in schema:
        if not isinstance(value, dict):
            return [f"{path}: expected object"]
        errs = []
        for k, s in schema.get("properties", {}).items():
            errs += [f"{path}.{k}: missing"] if k not in value else jtd_errors(s, value[k], defs, f"{path}.{k}")
        for k, s in schema.get("optionalProperties", {}).items():
            if k in value:
                errs += jtd_errors(s, value[k], defs, f"{path}.{k}")
        if not schema.get("additionalProperties"):
            known = set(schema.get("properties", {})) | set(schema.get("optionalProperties", {}))
            errs += [f"{path}.{k}: not allowed" for k in value if k not in known]
        return errs
    return []  # empty schema accepts anything


def _is_ts(v: str) -> bool:
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        return bool(re.match(r"^\d{4}-\d{2}-\d{2}T", v))
    except ValueError:
        return False


def test_validator_sanity():
    s = {"properties": {"a": {"type": "int32"}, "b": {"type": "string", "nullable": True}}}
    assert jtd_errors(s, {"a": 1, "b": None}) == []
    assert jtd_errors(s, {"a": "x", "b": None}) and jtd_errors(s, {"a": 1}) and jtd_errors(s, {"a": 1, "b": "x", "c": 1})


# ---------------------------------------------------------------- live payloads vs. schema
class Capture(BaseHTTPRequestHandler):
    bodies: list = []

    def do_POST(self):
        Capture.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def test_order_format_messages_match_published_schema(client, admin):
    srv = HTTPServer(("127.0.0.1", 0), Capture)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Capture.bodies.clear()
    ep = ok(client.post("/api/automation/endpoints", headers=admin, json={
        "name": "CONTRACT", "url": f"http://127.0.0.1:{srv.server_port}/in", "warehouse_id": 1,
        "events": ["wave.released", "order.released", "putaway.created", "task.cancelled", "test"],
        "payload_format": "ORDER", "static_fields": {"SendToPaccurate": True}}), 201)
    try:
        item = ok(client.post("/api/items", headers=admin, json={"sku": "CONTRACT-1", "name": "Contract item",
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

    events = sorted({b["Event"] for b in Capture.bodies})
    assert events == ["order.released", "putaway.created", "task.cancelled", "test", "wave.released"], events
    combined = json.loads((SCHEMA_DIR / "wms-order-format.any.jtd.json").read_text())
    per_type = {"wave.released": "wms-order-released", "order.released": "wms-order-released", "test": "wms-order-released",
                "putaway.created": "wms-putaway-created", "task.cancelled": "wms-task-cancelled"}
    for b in Capture.bodies:
        assert jtd_errors(combined, b) == [], (b["Event"], jtd_errors(combined, b)[:5])
        single = json.loads((SCHEMA_DIR / f"{per_type[b['Event']]}.jtd.json").read_text())
        body = {k: v for k, v in b.items() if k != "Event"}
        assert jtd_errors(single, body) == [], (b["Event"], jtd_errors(single, body)[:5])
        assert b["SendToPaccurate"] is True  # static fields ride along (schemas allow extra properties)

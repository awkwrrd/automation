"""Generate docs/wms-outbound-api/openapi.yaml: every message the WMS can send to an integration endpoint.

    python tools/build_outbound_openapi.py

Schemas are defined below (JSON Schema 2020-12, as used by OpenAPI 3.1); examples are the real captured
messages in docs/wms-outbound-api/examples/. backend/tests/test_outbound_api_contract.py checks live WMS output
against the generated file, so update this script when the WMS message format changes.
"""
import json
from pathlib import Path

import yaml

DOC = Path(__file__).resolve().parents[1] / "docs" / "wms-outbound-api"
EX = DOC / "examples"


# ------------------------------------------------------------------ schema helpers
def t(typ, desc=None, nullable=False, fmt=None, enum=None, example=None):
    s = {"type": [typ, "null"] if nullable else typ}
    if fmt:
        s["format"] = fmt
    if desc:
        s["description"] = desc
    if enum:
        s["enum"] = enum + ([None] if nullable else [])
    if example is not None:
        s["examples"] = [example]
    return s


S = lambda d=None, n=False, **k: t("string", d, n, **k)
I = lambda d=None, n=False, **k: t("integer", d, n, fmt="int32", **k)
N = lambda d=None, n=False, **k: t("number", d, n, **k)
B = lambda d=None, n=False, **k: t("boolean", d, n, **k)
TS = lambda d=None, n=False: t("string", d, n, fmt="date-time")
ref = lambda name, nullable=False, desc=None: (
    {"oneOf": [{"$ref": f"#/components/schemas/{name}"}, {"type": "null"}], **({"description": desc} if desc else {})}
    if nullable else {"$ref": f"#/components/schemas/{name}", **({"description": desc} if desc else {})})
arr = lambda items, desc=None: {"type": "array", "items": items, **({"description": desc} if desc else {})}


def obj(props, desc=None, nullable=False, title=None):
    s = {"type": ["object", "null"] if nullable else "object", "properties": props, "required": list(props),
         "additionalProperties": True}
    if title:
        s["title"] = title
    if desc:
        s["description"] = desc
    return s


EVENTS = ["wave.released", "order.released", "putaway.created", "task.cancelled", "test"]
UNIT_TYPES = ["EACH", "LINEAR", "AREA", "VOLUME", "WEIGHT", "CASE", "PALLET"]
LOC_TYPES = ["BIN", "SHELF", "PALLET", "FLOOR", "DOCK", "STAGING"]

C = {}  # components.schemas

# ------------------------------------------------------------------ per-order format (PascalCase)
C["PerOrderLocation"] = obj({
    "Code": S("Location code", example="A-01-01"), "Zone": S("Zone code", True), "Type": S("Location type", enum=LOC_TYPES),
    "Aisle": S(None, True), "Bay": S(None, True), "Level": S(None, True), "Position": S(None, True),
    "Sequence": I("Walk-path / pick sequence (ascending)")}, title="Location")
C["PerOrderTask"] = obj({
    "TaskId": I("WMS task id; confirm work back with it. 0 in test messages"),
    "TaskType": S("PICK (order messages) or PUTAWAY (putaway messages)", enum=["PICK", "PUTAWAY"]),
    "Quantity": I("Quantity still to do"), "LotNumber": S("Lot to pick/put away", True),
    "FromLocation": ref("PerOrderLocation", True, "Pick-from location (dock for putaway)"),
    "ToLocation": ref("PerOrderLocation", True, "Drop location (outbound staging for picks; suggested bin for putaway)"),
    "Priority": I("1 = highest")}, title="Task")
ITEM = {
    "Sku": S("Item SKU"), "Description": S("Item name"), "Barcode": S("UPC/EAN", True),
    "UnitOfMeasure": S("e.g. EA"), "UnitType": S("How the item is measured/handled", enum=UNIT_TYPES),
    "Weight": N("Per unit", True), "WeightUnit": S("lb, kg, g, oz"), "Length": N("Per unit", True),
    "Width": N("Per unit", True), "Height": N("Per unit", True), "DimensionUnit": S("in, cm, ..."),
    "LotTracked": B()}
HEADER_P = {
    "DeliveryId": I("Unique message id; the same id is re-sent on retries (use it to de-duplicate)"),
    "SchemaVersion": S(example="1.0"), "IsTest": B("true only for the 'Send test' message"),
    "OccurredAt": TS("When the message was created (UTC)"), "Warehouse": S("WMS warehouse code", True)}
CALLBACKS_P = obj({"ConfirmTasks": S("URL of the WMS task-confirmation API")}, title="Callbacks")

C["PerOrderLine"] = obj({
    "LineNumber": I("1-based"), "ExternalLineId": S("Sales-channel line id (e.g. Shopify line item)", True), **ITEM,
    "Quantity": I("Quantity ordered"), "QuantityToPick": I("Quantity routed to this endpoint (sum of Tasks); 0 if picked elsewhere"),
    "Tasks": arr(ref("PerOrderTask"), "Tasks for this line sent to this endpoint; may be empty")}, title="Order line")
C["PerOrderOrderMessage"] = obj({
    "Event": S("Message type", enum=["wave.released", "order.released", "test"]), **HEADER_P,
    "WaveNumber": S("Wave, if released as part of one", True), "OrderId": I("WMS internal order id"),
    "OrderNumber": S("WMS order number", example="ORD000031"),
    "ExternalOrderId": S("Sales-channel order number, e.g. Shopify #1042", True),
    "Channel": S("SHOPIFY, MANUAL, ..."), "Category": S("STANDARD, CONSOLIDATION, EXPEDITED, ..."),
    "Priority": I("1 (highest) to 9"), "ShipMethod": S(None, True), "RequestedShipDate": S("YYYY-MM-DD", True),
    "Customer": obj({"Name": S(None, True), "Email": S(None, True), "Phone": S(None, True)}, title="Customer"),
    "ShipTo": obj({k: S(None, True) for k in ("Name", "Address1", "Address2", "City", "State", "PostalCode", "Country")},
                  title="Ship-to address"),
    "Notes": S(None, True), "Lines": arr(ref("PerOrderLine"), "Every line of the order"), "Callbacks": CALLBACKS_P},
    "One order: released (alone or as part of a wave) or the Send-test sample (OrderNumber TEST-0001, IsTest true).",
    title="Per-order: order message")
C["PerOrderCancelLine"] = obj({
    "LineNumber": I(), **ITEM, "Quantity": I("Task quantity"), "QuantityDone": I("Already done before cancelling"),
    "Tasks": arr(obj({"TaskId": I(), "TaskType": S()}, title="Cancelled task"))}, title="Cancelled line")
C["PerOrderTaskCancelledMessage"] = obj({
    "Event": S(enum=["task.cancelled"]), **HEADER_P, "OrderNumber": S(None, True), "ExternalOrderId": S(None, True),
    "Category": S("Order category, or PUTAWAY"), "Reason": S("Human-readable reason"),
    "Lines": arr(ref("PerOrderCancelLine"))},
    "Tasks previously sent to this endpoint were cancelled. One message per order.", title="Per-order: tasks cancelled")
C["PerOrderPutawayLine"] = obj({
    "LineNumber": I(), **ITEM, "Quantity": I("Quantity to put away"), "QuantityToPick": I("Same as Quantity"),
    "Tasks": arr(ref("PerOrderTask"), "One PUTAWAY task")}, title="Putaway line")
C["PerOrderPutawayMessage"] = obj({
    "Event": S(enum=["putaway.created"]), **HEADER_P, "ReceiptNumber": S("WMS receipt number", example="RCV000003"),
    "Reference": S("External reference, e.g. PO number", True), "OrderNumber": S("Always null", True),
    "Category": S("Always PUTAWAY"), "Lines": arr(ref("PerOrderPutawayLine")), "Callbacks": CALLBACKS_P},
    "Receiving created putaway work (dock -> storage).", title="Per-order: putaway created")

# ------------------------------------------------------------------ standard format (snake_case envelope)
C["StdLocation"] = obj({"id": I(), "code": S(), "zone": S(None, True), "type": S(enum=LOC_TYPES),
                        "aisle": S(None, True), "bay": S(None, True), "level": S(None, True), "position": S(None, True),
                        "sequence": I("Walk-path order")}, title="Location")
C["StdTask"] = obj({
    "task_id": I(), "task_type": S(enum=["PICK", "PUTAWAY"]), "priority": I(),
    "item": obj({"id": I(), "sku": S(), "name": S(), "barcode": S(None, True), "uom": S(), "weight": N(None, True),
                 "weight_unit": S(), "lot_tracked": B()}, title="Item"),
    "lot_number": S(None, True), "qty": I("Quantity still to do"), "from_location": ref("StdLocation", True),
    "to_location": ref("StdLocation", True), "order_id": I(None, True), "order_number": S(None, True),
    "reference": S("Order, receipt or wave number", True)}, title="Task")
C["StdOrder"] = obj({
    "id": I(), "number": S(), "external_id": S(None, True), "channel": S(), "priority": I(),
    "customer_name": S(None, True), "ship_method": S(None, True), "requested_ship_date": S("YYYY-MM-DD", True),
    "ship_to": obj({k: S(None, True) for k in ("name", "address1", "address2", "city", "state", "postal_code", "country")},
                   title="Ship-to address"),
    "lines": arr(obj({"line_no": I(), "sku": S(), "qty_ordered": I()}, title="Order line"))}, title="Order")


def std(event, data, desc, title):
    return obj({
        "event": S(enum=[event]), "delivery_id": I("Unique message id; re-sent unchanged on retries"),
        "schema_version": S(example="1.0"), "occurred_at": TS("When the message was created (UTC)"),
        "warehouse": obj({"id": I(), "code": S()}, nullable=True, title="Warehouse"), "data": data,
        "callbacks": obj({"confirm_tasks": S("URL of the WMS task-confirmation API")}, title="Callbacks")},
        desc, title=title)


C["StdWaveReleased"] = std("wave.released", obj({
    "wave": obj({"id": I(), "number": S(), "description": S(None, True), "released_at": TS(None, True)}, title="Wave"),
    "orders": arr(ref("StdOrder"), "Orders that have tasks in this message"),
    "tasks": arr(ref("StdTask"), "All pick tasks of the wave routed to this endpoint")}),
    "A wave was released (one message for the whole wave).", "Standard: wave released")
C["StdOrderReleased"] = std("order.released", obj({"order": ref("StdOrder"), "tasks": arr(ref("StdTask"))}),
                            "A single order was released.", "Standard: order released")
C["StdPutawayCreated"] = std("putaway.created", obj({
    "receipt": obj({"id": I(), "number": S(), "reference": S(None, True)}, title="Receipt"), "tasks": arr(ref("StdTask"))}),
    "Receiving created a putaway task.", "Standard: putaway created")
C["StdTaskCancelled"] = std("task.cancelled", obj({
    "reason": S(), "tasks": arr(obj({"task_id": I(), "task_type": S(), "order_id": I(None, True),
                                     "reference": S(None, True), "sku": S(), "qty": I(), "qty_done": I()},
                                    title="Cancelled task"))}),
    "Tasks previously sent to this endpoint were cancelled.", "Standard: tasks cancelled")
C["StdTest"] = std("test", obj({"message": S(), "endpoint": S()}), "Connectivity test ('Send test').", "Standard: test")

# ------------------------------------------------------------------ webhooks (one per message)
HEADERS = [
    {"name": "Content-Type", "in": "header", "required": True, "schema": {"type": "string", "const": "application/json"}},
    {"name": "User-Agent", "in": "header", "required": True, "schema": {"type": "string"}, "example": "DockyardWMS/1.0"},
    {"name": "X-WMS-Event", "in": "header", "required": True, "schema": {"type": "string", "enum": EVENTS},
     "description": "Message type (same as the body's event field)"},
    {"name": "X-WMS-Delivery", "in": "header", "required": True, "schema": {"type": "string"}, "example": "42",
     "description": "Message id (same as the body's delivery id); unchanged on retries"},
    {"name": "X-WMS-Timestamp", "in": "header", "required": True, "schema": {"type": "string"}, "example": "1796329703",
     "description": "Unix seconds when this attempt was sent"},
    {"name": "X-WMS-Signature", "in": "header", "required": False, "schema": {"type": "string"},
     "example": "sha256=3ee6ae6b27d9191e406dbbb894f0a5a7cd1dfbc893ea9736f8cb17cdbb13516a",
     "description": "Only when the endpoint has a signing secret: sha256= + hex(HMAC-SHA256(secret, timestamp + '.' + raw body))"},
]
RESPONSES = {
    "2XX": {"description": "Delivered. The response body is ignored."},
    "408": {"description": "Retried"}, "429": {"description": "Retried"},
    "4XX": {"description": "Any other 4xx: not retried; the message is marked FAILED in the WMS message log"},
    "5XX": {"description": "Retried with backoff (10 s, 20 s, 40 s ... max 15 min) up to the endpoint's max attempts"},
}
SECURITY = [{"apiKeyHeader": []}, {"basicAuth": []}, {"bearerAuth": []}, {}]
MESSAGES = [  # (webhook key, tag, schema, example file, summary)
    ("perOrder.waveReleased", "Per-order format", "PerOrderOrderMessage", "per-order.wave.released", "wave.released (one message per order)"),
    ("perOrder.orderReleased", "Per-order format", "PerOrderOrderMessage", "per-order.order.released", "order.released"),
    ("perOrder.taskCancelled", "Per-order format", "PerOrderTaskCancelledMessage", "per-order.task.cancelled", "task.cancelled (one message per order)"),
    ("perOrder.putawayCreated", "Per-order format", "PerOrderPutawayMessage", "per-order.putaway.created", "putaway.created"),
    ("perOrder.test", "Per-order format", "PerOrderOrderMessage", "per-order.test", "test (sample order, IsTest = true)"),
    ("standard.waveReleased", "Standard format", "StdWaveReleased", "standard.wave.released", "wave.released (one message per wave)"),
    ("standard.orderReleased", "Standard format", "StdOrderReleased", "standard.order.released", "order.released"),
    ("standard.taskCancelled", "Standard format", "StdTaskCancelled", "standard.task.cancelled", "task.cancelled"),
    ("standard.putawayCreated", "Standard format", "StdPutawayCreated", "standard.putaway.created", "putaway.created"),
    ("standard.test", "Standard format", "StdTest", "standard.test", "test"),
]
webhooks = {}
for key, tag, schema, ex, summary in MESSAGES:
    webhooks[key] = {"post": {
        "tags": [tag], "operationId": key, "summary": summary, "description": C[schema].get("description", ""),
        "parameters": HEADERS, "security": SECURITY,
        "requestBody": {"required": True, "content": {"application/json": {
            "schema": {"$ref": f"#/components/schemas/{schema}"},
            "example": json.loads((EX / f"{ex}.json").read_text())}}},
        "responses": RESPONSES}}

api = {
    "openapi": "3.1.0",
    "info": {"title": "Generic WMS: outbound integration messages", "version": "1.0.0", "description": (
        "Every HTTP request the Generic WMS (Dockyard WMS) sends to an integration endpoint. The WMS is the client: "
        "each endpoint configured under *Configuration -> Integrations* receives `POST` requests with a JSON body.\n\n"
        "Each endpoint uses one of two **message formats** (set per endpoint):\n"
        "- **Per-order format**: one flat PascalCase message per order (a wave of 3 orders = 3 requests).\n"
        "- **Standard format**: one snake_case message per event, with the details under `data`.\n\n"
        "Protocol, delivery rules and a field reference: `README.md` next to this file.")},
    "tags": [{"name": "Per-order format", "description": "Payload format 'Per order (PascalCase)'"},
             {"name": "Standard format", "description": "Payload format 'Standard event (snake_case)'"}],
    "webhooks": webhooks,
    "components": {"schemas": C, "securitySchemes": {
        "apiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-Api-Key",
                         "description": "Authentication 'API key header'. Header name and value are configured per endpoint."},
        "basicAuth": {"type": "http", "scheme": "basic", "description": "Authentication 'Basic' (user:password)."},
        "bearerAuth": {"type": "http", "scheme": "bearer", "description": "Authentication 'Bearer token' (a fixed token)."}}},
}
(DOC / "openapi.yaml").write_text(
    "# Generated by tools/build_outbound_openapi.py from its schema definitions and examples/. Do not edit by hand.\n"
    + yaml.safe_dump(api, sort_keys=False, width=120, allow_unicode=True))
print(f"wrote {DOC / 'openapi.yaml'}: {len(webhooks)} messages, {len(C)} schemas")

# Generic WMS → SOFTBOT: outbound API (HTTP-to-signal connector)

This is the contract for building an **HTTP-to-signal SOFTBOT** that receives events from the Generic WMS
(Dockyard WMS) and publishes them as internal domain-model signals.

```
Generic WMS ──POST JSON──► HTTP-to-signal SOFTBOT ──signal──► signal-to-HTTP SOFTBOT ──► picking system (KFX, AutoStore…)
 (pushes on wave/order       validate (JTD) → map (JSONata)
  release, cancel, putaway)  → publish domain signal → 200
```

| Folder | Use it for |
|---|---|
| `schemas/` | **JTD request-validation schemas**, one per message type, plus `wms-order-format.any.jtd.json` (all types, switched on `Event`) |
| `examples/` | **Real messages captured from the WMS** (`order.*` = per-order format, `standard.*` = standard format, `headers.order.json`) |
| `builder/` | Drop-in files for the SOFTBOT toolkit: `workflow.spec.json` (with `multi_message_type_config` on `Event`), `schemas/`, starter `transformations/*.jsonata`, and `features/mapping.feature` (real input → expected signal) |
| `openapi.yaml` | The same contract as OpenAPI 3.1, for tools that read OpenAPI |

The schemas are checked against live WMS output by `backend/tests/test_softbot_contract.py`, so they stay in
step with the code.

---

## 1. Summary

| | |
|---|---|
| Direction | WMS **calls** the SOFTBOT (push). The SOFTBOT exposes the endpoint. |
| Method / path | `POST` to the endpoint URL configured in the WMS, e.g. `https://<platform>/api/poc/wms/goods-out` |
| Body | `application/json`, UTF-8. **Per-order format:** one message per order (a 3-order wave = 3 requests, in order) |
| Message type | Field `Event` (also header `X-WMS-Event`): `wave.released`, `order.released`, `task.cancelled`, `putaway.created`, `test` |
| Correlation id | `OrderNumber` (order messages, cancellations); `ReceiptNumber` (putaway) |
| De-duplication | `DeliveryId` (also header `X-WMS-Delivery`). Retries resend the **same** id. |
| Auth | One of: custom header (recommended), Basic, fixed Bearer token. Optional HMAC signature header. |
| Success | Any **2xx**. Reply quickly and publish the signal; don't wait on downstream systems. |
| Failure | 408/429/5xx/timeouts → retried with backoff. Other 4xx → not retried (message marked FAILED). |
| Order | Strictly in order **per endpoint**: a retrying message holds back later ones, so `task.cancelled` never overtakes its release. |

## 2. WMS endpoint settings for this connector

*Configuration → Integrations → endpoint* (Admin):

| Setting | Value |
|---|---|
| URL | The SOFTBOT's HTTP-in endpoint, e.g. `https://kardex-montgomery-oh-suitegdemolab.svtrobotics.app/api/poc/wms/goods-out` |
| Events | `wave.released`, `order.released`, `task.cancelled`, `test` (+ `putaway.created` if automation does putaway) |
| Warehouse / Zones | The warehouse and the zones the automation serves. Only tasks in those zones are sent; lines picked elsewhere appear with `Tasks: []`. |
| Message format | **Per order (PascalCase)**. The schemas here describe this format. |
| Rename fields | **Leave empty.** Renames change field names and break these schemas. Map names in JSONata instead. |
| Always include | Optional fixed fields, e.g. `{"SendToPaccurate": false}`. Schemas allow extra fields. |
| Authentication | See section 3. |
| Signing secret | Optional; see section 5. |

Use **Preview message** and **Send test** to see exactly what will arrive.

## 3. Authentication: WMS setting ↔ SOFTBOT auth policy

| SOFTBOT inbound policy | SOFTBOT secrets | WMS endpoint "Authentication" |
|---|---|---|
| **CustomHeader** (recommended) | `SoftbotAuthCustomHeaderName` = `x-softbot-key`, `SoftbotAuthCustomHeaderValue` = `<random key>` | *API key header*: header name `x-softbot-key`, key `<same value>` |
| **Basic** | `EnableAuthPolicy` = `true`, `SoftbotAuthPolicy` = `Basic`, `SoftbotBasicAuthCredential` = `user:<SHA-256 of password>` | *Basic*: `user:password` (plain password; the WMS sends it base64-encoded) |
| **OAuth2** (SBP-issued bearer tokens) | `EnableAuthPolicy` = `true` | *Bearer token* sends a **fixed** token only. The WMS can't fetch or refresh platform tokens, so use this only with a long-lived token. |
| none | `EnableAuthPolicy` empty, no custom header | *None*. Only for a closed network. |

Secrets are stored masked in the WMS and never shown again after saving.

## 4. Request headers

| Header | Example | Meaning |
|---|---|---|
| `Content-Type` | `application/json` | Always JSON |
| `User-Agent` | `DockyardWMS/1.0` | |
| `X-WMS-Event` | `wave.released` | Same as body `Event` |
| `X-WMS-Delivery` | `42` | Same as body `DeliveryId`; unique per message, reused on retries |
| `X-WMS-Timestamp` | `1796329703` | Unix seconds of this attempt |
| `X-WMS-Signature` | `sha256=3ee6…` | Only when the endpoint has a signing secret (section 5) |
| your auth header | `x-softbot-key: …` / `Authorization: …` | Section 3 |

Real captured headers: `examples/headers.order.json`.

## 5. Optional: verifying the signature

`X-WMS-Signature = "sha256=" + hex(HMAC_SHA256(secret, X-WMS-Timestamp + "." + raw_body))`. Use the **raw** body
bytes before JSON parsing, compare in constant time, and reject timestamps older than ~5 minutes.
Platform auth (section 3) is usually enough; add this if the endpoint is publicly reachable and the platform
gives the workflow access to the raw body and an HMAC function.

## 6. Responses and delivery

- Return **2xx** once the request is accepted (the toolkit's default: validate, map, publish, then `200`).
  The response body is ignored.
- Validation failures should return **400**. A 400 is final: the message shows as FAILED in the WMS
  *Message Log* and can be re-sent from there after fixing. If your pattern answers `200` with an error body
  instead, note that the WMS counts every 2xx as delivered and won't flag it.
- `408`, `429`, `5xx`, timeouts (default 10 s) and connection errors are retried: 10 s, 20 s, 40 s … up to 15 min,
  for up to 8 attempts (configurable per endpoint).
- At-least-once: duplicates are possible after a timeout. De-duplicate on `DeliveryId`.
- Messages for one endpoint arrive in order.

## 7. Message types

| `Event` | When | Shape | Correlation | Request schema | Starter mapping |
|---|---|---|---|---|---|
| `wave.released` | A wave is released. **One message per order** in the wave. | Order | `OrderNumber` | `wms-order-released.jtd.json` | `mapping_order.jsonata` |
| `order.released` | A single order is released to pick | Order | `OrderNumber` | `wms-order-released.jtd.json` | `mapping_order.jsonata` |
| `test` | *Send test* button. Fake order `TEST-0001`, `IsTest: true`, `TaskId: 0` | Order | `OrderNumber` | `wms-order-released.jtd.json` | `mapping_order.jsonata` |
| `task.cancelled` | Tasks previously sent are cancelled (order cancelled / unallocated, task cancelled). One message per order. | Cancellation | `OrderNumber` | `wms-task-cancelled.jtd.json` | `mapping_cancel.jsonata` |
| `putaway.created` | Receiving created a putaway task (routed by destination zone) | Putaway | `ReceiptNumber` | `wms-putaway-created.jtd.json` | `mapping_putaway.jsonata` |

Treat `IsTest: true` as a connectivity check: publish it, or short-circuit with a 200, but never fulfil it.

## 8. Field reference

Types: `string`, `int` (32-bit integer), `number` (decimal), `bool`, `timestamp` (RFC 3339, UTC, `Z`).
**N** = can be `null`. Extra fields may appear (e.g. from *Always include*); ignore unknown fields.

### Header fields (all message types)

| Field | Type | | Description |
|---|---|---|---|
| `Event` | string | | Message type (section 7) |
| `DeliveryId` | int | | Unique message id; reused on retries |
| `SchemaVersion` | string | | `"1.0"` |
| `IsTest` | bool | | `true` only for *Send test* |
| `OccurredAt` | timestamp | | When the message was created |
| `Warehouse` | string | N | WMS warehouse code, e.g. `DC1` |

### Order message (`wave.released`, `order.released`, `test`)

| Field | Type | | Description |
|---|---|---|---|
| `WaveNumber` | string | N | e.g. `WAV000007`; null when released outside a wave |
| `OrderId` | int | | WMS internal id |
| `OrderNumber` | string | | WMS order number, e.g. `ORD000031`. **Correlation id** |
| `ExternalOrderId` | string | N | Channel order number, e.g. Shopify `#1042` |
| `Channel` | string | | `SHOPIFY`, `MANUAL`, … |
| `Category` | string | | `STANDARD`, `CONSOLIDATION`, `EXPEDITED`, … (from Shopify order tags or set in the WMS) |
| `Priority` | int | | 1 (highest) to 9 |
| `ShipMethod` | string | N | e.g. `UPS Ground` |
| `RequestedShipDate` | string | N | `YYYY-MM-DD` |
| `Customer` | object | | `Name`, `Email`, `Phone`: all string, N |
| `ShipTo` | object | | `Name`, `Address1`, `Address2`, `City`, `State`, `PostalCode`, `Country`: all string, N |
| `Notes` | string | N | Order notes |
| `Lines` | Line[] | | **Every** line of the order |
| `Callbacks.ConfirmTasks` | string | | URL for confirming tasks back to the WMS (`POST`, API key) |

**Line**

| Field | Type | | Description |
|---|---|---|---|
| `LineNumber` | int | | 1-based |
| `ExternalLineId` | string | N | Channel line id (e.g. Shopify line item gid) |
| `Sku` | string | | Item SKU |
| `Description` | string | | Item name |
| `Barcode` | string | N | UPC/EAN |
| `UnitOfMeasure` | string | | e.g. `EA` |
| `UnitType` | string | | `EACH`, `LINEAR`, `AREA`, `VOLUME`, `WEIGHT`, `CASE`, `PALLET` |
| `Weight` | number | N | Per unit |
| `WeightUnit` | string | | `lb`, `kg`, `g`, `oz` |
| `Length`, `Width`, `Height` | number | N | Per unit |
| `DimensionUnit` | string | | `in`, `cm`, … |
| `LotTracked` | bool | | |
| `Quantity` | int | | Ordered quantity |
| `QuantityToPick` | int | | Quantity to pick **by this endpoint** (sum of `Tasks[].Quantity`); 0 if picked elsewhere |
| `Tasks` | Task[] | | Tasks routed to this endpoint for the line; may be empty |

**Task**

| Field | Type | | Description |
|---|---|---|---|
| `TaskId` | int | | WMS task id. Use it to confirm the work back. `0` in test messages |
| `TaskType` | string | | `PICK` (order messages), `PUTAWAY` (putaway messages) |
| `Quantity` | int | | Quantity still to do |
| `LotNumber` | string | N | Lot to pick, if lot-tracked |
| `FromLocation` | Location | N | Pick-from location |
| `ToLocation` | Location | N | Drop location (staging lane for picks) |
| `Priority` | int | | Task priority |

**Location**: `Code` (string), `Zone`, `Aisle`, `Bay`, `Level`, `Position` (string, N), `Type` (string: `BIN`,
`SHELF`, `PALLET`, `FLOOR`, `DOCK`, `STAGING`), `Sequence` (int, walk-path order).

### Cancellation message (`task.cancelled`)

Header fields plus `OrderNumber` (N), `ExternalOrderId` (N), `Category`, `Reason` (string, human-readable) and
`Lines[]`. Each line has the item fields above, plus `Quantity` (task quantity), `QuantityDone` (already done
before cancelling) and `Tasks[]` with only `TaskId` and `TaskType`. Stop any work on those task ids.

### Putaway message (`putaway.created`)

Header fields plus `ReceiptNumber` (correlation id), `Reference` (N, e.g. PO number), `OrderNumber` (null),
`Category` (`"PUTAWAY"`), `Lines[]` (one per task: item fields, `Quantity`, `QuantityToPick`, `Tasks[]` with one
`PUTAWAY` task from the dock to the suggested location) and `Callbacks.ConfirmTasks`.

## 9. Building the connector

1. Start from your **http_to_signal** template and copy in `builder/`:
   - `workflow.spec.json`: names, endpoint `/api/poc/wms/goods-out`, correlation expressions, and
     `multi_message_type_config` switching on **`Event`**. Rename `workflow_technical_name`,
     `DefaultOutboundSignalName` and the endpoint to your conventions.
   - `schemas/*.jtd.json`: request schemas. `GenericWmsGoodsOutSignal.jtd.json` is a minimal output schema;
     replace it with your domain signal's schema.
   - `transformations/*.jsonata`: **starter mappings**. The target names are examples (`MessageMetadata`,
     `Order`, `Lines`, `Tasks`, …). Rename them to your internal domain model; the source side is this document.
   - `features/mapping.feature`: one scenario per message type, with a real WMS request as input and the
     starter mapping's output as the expected signal. Regenerate the expected output after you change a mapping.
2. Deploy, then point a WMS endpoint at it (section 2) and use **Send test**: it should publish a signal with
   `MessageMetadata.IsTest: true`.
3. Release an order in the WMS and check the signal on the platform. *Message Log* in the WMS shows each delivery,
   its HTTP status and the response body.

## 10. Notes and pitfalls

- **One order per message.** A wave of N orders is N requests with different `DeliveryId`s and `OrderNumber`s.
- **Field renames** on the WMS endpoint break these schemas. Keep naming changes in JSONata.
- `Quantity` is what the customer ordered; `QuantityToPick` is what this automation should pick.
- Lines whose items are picked in manual zones are still listed (with `Tasks: []`), so the order stays complete.
- Numbers are JSON numbers; `Length: 12.0` may arrive as `12`. Nulls are explicit (`null`), not omitted.
- Confirming work back: `POST {Callbacks.ConfirmTasks}` with header `X-API-Key: wms_…` and
  `{"confirmations":[{"task_id": 17, "qty": 2}]}`. See `docs/SOFTBOT_INTEGRATION.md`, section 5.
- The WMS also has a **standard** (snake_case, one message per event) format. It isn't used by this connector;
  examples are in `examples/standard.*.json` and the envelope schema is `schemas/wms-standard-envelope.jtd.json`.

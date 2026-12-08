# generic-wms-inbound (HTTP-to-signal connector on the SBP)

Ingests **order messages** from the Generic WMS (per-order format, `Event` = `wave.released`, `order.released`,
`test`) and publishes them as **`GenericWmsGoodsOutOrder`** signals. The WMS message format is documented in
`docs/wms-outbound-api/`.

| | |
|---|---|
| Workflow technical name | `GenericWmsInbound` |
| HTTP-in endpoint | `POST /api/poc/generic-wms/events` |
| Request schema | `schemas/GenericWmsOrderMessage.jtd.json` |
| Mapping | `mapping.jsonata`: wrapped in `$string( … )` because the SBP expects the mapping to return a JSON string; no comments, backticks or `${` |
| Output signal / schema | `GenericWmsGoodsOutOrder` / `schemas/GenericWmsGoodsOutOrder.jtd.json` (the internal domain model's task JTD) |
| Correlation | `OrderNumber` (`received_http_request_body.OrderNumber`) |

## Samples

| File | Use |
|---|---|
| `samples/minimum.input.json` → `samples/minimum.output.json` | **Minimum required fields**: only the fields the request schema requires |
| `samples/complete.input.json` → `samples/complete.output.json` | **Complete mapping example**: every field the WMS sends, all populated |
| `mapping.feature` | Both as test scenarios in the toolkit's format |

Outputs were produced by running `mapping.jsonata` on the inputs, and every file validates against its schema.
If you change the mapping, regenerate the outputs.

## Required vs optional (request)

Required: `Event`, `OccurredAt`, `OrderNumber`, `Lines[].Sku`, `Lines[].Tasks[].TaskId` and
`Lines[].Tasks[].Quantity`: the minimum for an order to be routed, picked and confirmed back to the WMS, plus
`OccurredAt` because the domain model requires a `DueDate`. Everything else is optional and may be `null`.
Unknown extra fields are allowed.

## Mapping to the internal domain model

One WMS order becomes one domain **Task**; every WMS pick task (`Lines[].Tasks[]`) becomes one **WorkItem**.

| Domain field | From the WMS message |
|---|---|
| `MessageMetadata.CorrelationId` | `OrderNumber` |
| `MessageMetadata.MessageTimestamp` | `OccurredAt` |
| `Task.ExternalId` | `OrderNumber` |
| `Task.TaskType` | `"PICK"` (constant) |
| `Task.Characteristics.ContainerType` | `"DEFAULT"` (constant: the WMS has no container type; replace as needed) |
| `Task.Characteristics.DueDate` | `RequestedShipDate` at `T00:00:00Z`, otherwise `OccurredAt` |
| `Task.Characteristics.OrderCategory` | `Category`, default `"STANDARD"` |
| `Task.Characteristics.Priority` | `Priority` as text, default `"5"` |
| `Task.Characteristics.Instructions` | `Notes` |
| `Task.WorkItems[].ExternalId` | `Lines[].Tasks[].TaskId` as text: quote it when confirming picks back to the WMS |
| `Task.WorkItems[].WorkType` | `Lines[].Tasks[].TaskType` (default `"PICK"`) |
| `…WorkItems[].Characteristics.Sku` | `Lines[].Sku` |
| `…WorkItems[].Characteristics.Quantity` | `Lines[].Tasks[].Quantity` as text |
| `…WorkItems[].Characteristics.Lot` | `Lines[].Tasks[].LotNumber` |
| `…WorkItems[].Characteristics.UnitType` | `Lines[].UnitType`, default `"EACH"` when null or missing |
| `…WorkItems[].Characteristics.SequenceNumber` | `Lines[].LineNumber` as text |

Lines whose items are picked elsewhere (no tasks for this endpoint) produce no work items.

Everything else in the WMS message is carried over as **extra fields** (the domain JTD allows additional
properties at every level), keeping WMS names and types:

| Extra fields | Placed in |
|---|---|
| `SourceSystem` (`"GenericWMS"`), `SourceEvent` (`Event`), `SourceMessageId` (`DeliveryId` as text), `SchemaVersion`, `IsTest`, `ConfirmTasksUrl` (`Callbacks.ConfirmTasks`) | `MessageMetadata` |
| `OrderId`, `ExternalOrderId`, `WaveNumber`, `Warehouse`, `Channel`, `ShipMethod`, `RequestedShipDate`, `Customer`, `ShipTo` | `Task.Characteristics` |
| `LineNumber`, `ExternalLineId`, `Description`, `Barcode`, `UnitOfMeasure`, `Weight`, `WeightUnit`, `Length`, `Width`, `Height`, `DimensionUnit`, `LotTracked`, `QuantityOrdered` (line `Quantity`), `QuantityToPick`, `TaskPriority` (task `Priority`), `FromLocation`, `ToLocation` | `Task.WorkItems[].Characteristics` |

## Platform notes

- **Whole numbers are rounded before they become text** (`$string($round(x))`): task id, quantity, priority,
  line number, delivery id. Some JSONata engines (e.g. on the SBP) parse JSON numbers as decimals and would
  otherwise produce `"33.0"`, which breaks lookups such as confirming task `33` back to the WMS.
- **Code-like fields never come out null**: `OrderCategory` (`STANDARD`), `Priority` (`"5"`), `UnitType`
  (`EACH`) and `WorkType` (`PICK`) get defaults, so downstream enum/code lookups can't fault on null.

# generic-wms-inbound (HTTP-to-signal connector on the SBP)

Ingests **order messages** from the Generic WMS (per-order format, `Event` = `wave.released`, `order.released`,
`test`) and publishes them as **`GenericWmsGoodsOutOrder`** signals. The WMS message format is documented in
`docs/wms-outbound-api/`.

| | |
|---|---|
| Workflow technical name | `GenericWmsInbound` |
| HTTP-in endpoint | `POST /api/poc/generic-wms/events` |
| Request schema | `schemas/GenericWmsOrderMessage.jtd.json` |
| Mapping | `mapping.jsonata` (plain JSONata: no comments, backticks or `${`, so it also works pasted inside a JavaScript template string) |
| Output signal / schema | `GenericWmsGoodsOutOrder` / `schemas/GenericWmsGoodsOutOrder.jtd.json` |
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

Required: the **minimum for an order to succeed end to end** (routed, picked, confirmed back to the WMS):
`Event`, `OrderNumber`, `Lines[].Sku`, `Lines[].Tasks[].TaskId` and `Lines[].Tasks[].Quantity`.
Everything else is optional and may be `null`. The WMS always sends every field, so optional fields simply pass
through when present (missing ones are left out of the output). Unknown extra fields are allowed.

## Output shape

- `correlation_id` and `MessageMetadata.CorrelationId` = the WMS `OrderNumber`. Outbound `signal_to_http`
  connectors read `MessageMetadata.CorrelationId`.
- `MessageMetadata`: `MessageType` (`GenericWmsGoodsOutOrder`), `SourceSystem` (`GenericWMS`), `SourceEvent`
  (the WMS `Event`), `SourceMessageId` (the WMS `DeliveryId`, for de-duplication), `IsTest` (false unless the WMS
  sent `IsTest: true`), `Timestamp` (the WMS `OccurredAt`).
- `Order`: the WMS order fields under the same names. `Lines[].Quantity` becomes `QuantityOrdered`.
  `Tasks[].TaskId` is what a return path uses to confirm picks back to the WMS.
- `Callbacks.ConfirmTasksUrl`: the WMS confirmation URL, when the WMS sent one.

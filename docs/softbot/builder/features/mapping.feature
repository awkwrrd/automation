@xunit:collection(SoftbotTestCollection)
@SOFTBOT:GenericWmsToSignal
Feature: GenericWmsToSignal SOFTBOT - Mapping
Receives per-order event messages from the Generic WMS on /api/poc/wms/goods-out and publishes "GenericWmsGoodsOutSignal" signals.
Inputs are real messages captured from the WMS; outputs come from the starter JSONata mappings in transformations/.
Regenerate the expected outputs if you change the mappings.

    Background:
        Given the SOFTBOT has secret configurations:
        """
        {
            "EnableAuthPolicy": "",
            "SoftbotAuthCustomHeaderName": "",
            "SoftbotAuthCustomHeaderValue": "",
            "WorkflowMetadataBase": "{\"Environment\":\"TEST\",\"SoftbotType\":\"NOT SET\",\"WorkflowType\":\"NOT SET\"}"
        }
        """
        Given the "GenericWmsToSignal" SOFTBOT's configuration has the fields:
        """
        {
            "EnableAuthPolicySecretName": "EnableAuthPolicy"
        }
        """
        Given the "GenericWmsToSignal" SOFTBOT is deployed on the SBP

    @jtd
    Scenario: wave.released - A wave release becomes one signal per order
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/wms/goods-out" with a body matching the "wms-order-released" schema and the fields:
        """
        {
            "Event": "wave.released",
            "DeliveryId": 1,
            "SchemaVersion": "1.0",
            "IsTest": false,
            "OccurredAt": "2026-12-03T20:28:23.821946Z",
            "Warehouse": "DC1",
            "WaveNumber": "WAV000001",
            "OrderId": 6,
            "OrderNumber": "ORD000006",
            "ExternalOrderId": "#1042",
            "Channel": "SHOPIFY",
            "Category": "CONSOLIDATION",
            "Priority": 5,
            "ShipMethod": "UPS Ground",
            "RequestedShipDate": null,
            "Customer": {
                "Name": "Riley Buyer",
                "Email": "riley@example.com",
                "Phone": null
            },
            "ShipTo": {
                "Name": "Riley Buyer",
                "Address1": "5 Elm St",
                "Address2": null,
                "City": "Dayton",
                "State": "OH",
                "PostalCode": "45402",
                "Country": "US"
            },
            "Notes": null,
            "Lines": [
                {
                    "LineNumber": 1,
                    "ExternalLineId": null,
                    "Sku": "TS-BLK-S",
                    "Description": "Classic Tee - Black / S",
                    "Barcode": "001077351355",
                    "UnitOfMeasure": "EA",
                    "UnitType": "LINEAR",
                    "Weight": 0.4,
                    "WeightUnit": "lb",
                    "Length": 12.0,
                    "Width": 1.0,
                    "Height": 0.2,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 2,
                    "QuantityToPick": 2,
                    "Tasks": [
                        {
                            "TaskId": 17,
                            "TaskType": "PICK",
                            "Quantity": 2,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "A-01-01",
                                "Zone": "FWD",
                                "Type": "BIN",
                                "Aisle": "A",
                                "Bay": "01",
                                "Level": "01",
                                "Position": null,
                                "Sequence": 30
                            },
                            "ToLocation": {
                                "Code": "STAGE-01",
                                "Zone": "SHP",
                                "Type": "STAGING",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 550
                            },
                            "Priority": 5
                        }
                    ]
                },
                {
                    "LineNumber": 2,
                    "ExternalLineId": null,
                    "Sku": "MUG-12OZ",
                    "Description": "Ceramic Mug 12oz",
                    "Barcode": "000511466046",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.9,
                    "WeightUnit": "lb",
                    "Length": null,
                    "Width": null,
                    "Height": null,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 1,
                    "QuantityToPick": 1,
                    "Tasks": [
                        {
                            "TaskId": 18,
                            "TaskType": "PICK",
                            "Quantity": 1,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "A-03-03",
                                "Zone": "FWD",
                                "Type": "BIN",
                                "Aisle": "A",
                                "Bay": "03",
                                "Level": "03",
                                "Position": null,
                                "Sequence": 110
                            },
                            "ToLocation": {
                                "Code": "STAGE-01",
                                "Zone": "SHP",
                                "Type": "STAGING",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 550
                            },
                            "Priority": 5
                        }
                    ]
                }
            ],
            "Callbacks": {
                "ConfirmTasks": "https://wms.example.com/api/automation/confirmations"
            },
            "SendToPaccurate": false
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutSignal" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutSignal" schema and the fields:
        """
        {
            "correlation_id": "ORD000006",
            "MessageMetadata": {
                "MessageType": "GOODS_OUT_ORDER_RELEASED",
                "CorrelationId": "ORD000006",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "wave.released",
                "SourceMessageId": "1",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:28:23.821946Z"
            },
            "Order": {
                "OrderNumber": "ORD000006",
                "ExternalOrderId": "#1042",
                "WaveNumber": "WAV000001",
                "Warehouse": "DC1",
                "Channel": "SHOPIFY",
                "Category": "CONSOLIDATION",
                "Priority": 5,
                "ShipMethod": "UPS Ground",
                "RequestedShipDate": null,
                "Customer": {
                    "Name": "Riley Buyer",
                    "Email": "riley@example.com",
                    "Phone": null
                },
                "ShipTo": {
                    "Name": "Riley Buyer",
                    "Address1": "5 Elm St",
                    "Address2": null,
                    "City": "Dayton",
                    "State": "OH",
                    "PostalCode": "45402",
                    "Country": "US"
                },
                "Notes": null,
                "Lines": [
                    {
                        "LineNumber": 1,
                        "Sku": "TS-BLK-S",
                        "Description": "Classic Tee - Black / S",
                        "Barcode": "001077351355",
                        "UnitType": "LINEAR",
                        "UnitOfMeasure": "EA",
                        "QuantityOrdered": 2,
                        "QuantityToPick": 2,
                        "Weight": {
                            "Value": 0.4,
                            "Unit": "lb"
                        },
                        "Dimensions": {
                            "Length": 12,
                            "Width": 1,
                            "Height": 0.2,
                            "Unit": "in"
                        },
                        "Tasks": [
                            {
                                "TaskId": 17,
                                "Quantity": 2,
                                "LotNumber": null,
                                "FromLocation": "A-01-01",
                                "ToLocation": "STAGE-01",
                                "PickSequence": 30
                            }
                        ]
                    },
                    {
                        "LineNumber": 2,
                        "Sku": "MUG-12OZ",
                        "Description": "Ceramic Mug 12oz",
                        "Barcode": "000511466046",
                        "UnitType": "EACH",
                        "UnitOfMeasure": "EA",
                        "QuantityOrdered": 1,
                        "QuantityToPick": 1,
                        "Weight": {
                            "Value": 0.9,
                            "Unit": "lb"
                        },
                        "Dimensions": {
                            "Length": null,
                            "Width": null,
                            "Height": null,
                            "Unit": "in"
                        },
                        "Tasks": [
                            {
                                "TaskId": 18,
                                "Quantity": 1,
                                "LotNumber": null,
                                "FromLocation": "A-03-03",
                                "ToLocation": "STAGE-01",
                                "PickSequence": 110
                            }
                        ]
                    }
                ]
            },
            "Callbacks": {
                "ConfirmTasksUrl": "https://wms.example.com/api/automation/confirmations"
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsToSignal" SOFTBOT's correlationId is "ORD000006"

    @jtd
    Scenario: order.released - A single order released outside a wave
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/wms/goods-out" with a body matching the "wms-order-released" schema and the fields:
        """
        {
            "Event": "order.released",
            "DeliveryId": 3,
            "SchemaVersion": "1.0",
            "IsTest": false,
            "OccurredAt": "2026-12-03T20:28:23.842135Z",
            "Warehouse": "DC1",
            "WaveNumber": null,
            "OrderId": 8,
            "OrderNumber": "ORD000008",
            "ExternalOrderId": "#1044",
            "Channel": "SHOPIFY",
            "Category": "STANDARD",
            "Priority": 5,
            "ShipMethod": "UPS Ground",
            "RequestedShipDate": null,
            "Customer": {
                "Name": "Riley Buyer",
                "Email": "riley@example.com",
                "Phone": null
            },
            "ShipTo": {
                "Name": "Riley Buyer",
                "Address1": "5 Elm St",
                "Address2": null,
                "City": "Dayton",
                "State": "OH",
                "PostalCode": "45402",
                "Country": "US"
            },
            "Notes": null,
            "Lines": [
                {
                    "LineNumber": 1,
                    "ExternalLineId": null,
                    "Sku": "MUG-12OZ",
                    "Description": "Ceramic Mug 12oz",
                    "Barcode": "000511466046",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.9,
                    "WeightUnit": "lb",
                    "Length": null,
                    "Width": null,
                    "Height": null,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 2,
                    "QuantityToPick": 2,
                    "Tasks": [
                        {
                            "TaskId": 20,
                            "TaskType": "PICK",
                            "Quantity": 2,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "A-03-03",
                                "Zone": "FWD",
                                "Type": "BIN",
                                "Aisle": "A",
                                "Bay": "03",
                                "Level": "03",
                                "Position": null,
                                "Sequence": 110
                            },
                            "ToLocation": {
                                "Code": "STAGE-01",
                                "Zone": "SHP",
                                "Type": "STAGING",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 550
                            },
                            "Priority": 5
                        }
                    ]
                }
            ],
            "Callbacks": {
                "ConfirmTasks": "https://wms.example.com/api/automation/confirmations"
            },
            "SendToPaccurate": false
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutSignal" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutSignal" schema and the fields:
        """
        {
            "correlation_id": "ORD000008",
            "MessageMetadata": {
                "MessageType": "GOODS_OUT_ORDER_RELEASED",
                "CorrelationId": "ORD000008",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "order.released",
                "SourceMessageId": "3",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:28:23.842135Z"
            },
            "Order": {
                "OrderNumber": "ORD000008",
                "ExternalOrderId": "#1044",
                "WaveNumber": null,
                "Warehouse": "DC1",
                "Channel": "SHOPIFY",
                "Category": "STANDARD",
                "Priority": 5,
                "ShipMethod": "UPS Ground",
                "RequestedShipDate": null,
                "Customer": {
                    "Name": "Riley Buyer",
                    "Email": "riley@example.com",
                    "Phone": null
                },
                "ShipTo": {
                    "Name": "Riley Buyer",
                    "Address1": "5 Elm St",
                    "Address2": null,
                    "City": "Dayton",
                    "State": "OH",
                    "PostalCode": "45402",
                    "Country": "US"
                },
                "Notes": null,
                "Lines": [
                    {
                        "LineNumber": 1,
                        "Sku": "MUG-12OZ",
                        "Description": "Ceramic Mug 12oz",
                        "Barcode": "000511466046",
                        "UnitType": "EACH",
                        "UnitOfMeasure": "EA",
                        "QuantityOrdered": 2,
                        "QuantityToPick": 2,
                        "Weight": {
                            "Value": 0.9,
                            "Unit": "lb"
                        },
                        "Dimensions": {
                            "Length": null,
                            "Width": null,
                            "Height": null,
                            "Unit": "in"
                        },
                        "Tasks": [
                            {
                                "TaskId": 20,
                                "Quantity": 2,
                                "LotNumber": null,
                                "FromLocation": "A-03-03",
                                "ToLocation": "STAGE-01",
                                "PickSequence": 110
                            }
                        ]
                    }
                ]
            },
            "Callbacks": {
                "ConfirmTasksUrl": "https://wms.example.com/api/automation/confirmations"
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsToSignal" SOFTBOT's correlationId is "ORD000008"

    @jtd
    Scenario: test - The WMS 'Send test' message (IsTest = true)
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/wms/goods-out" with a body matching the "wms-order-released" schema and the fields:
        """
        {
            "Event": "test",
            "DeliveryId": 6,
            "SchemaVersion": "1.0",
            "IsTest": true,
            "OccurredAt": "2026-12-03T20:28:23.914956Z",
            "Warehouse": "DC1",
            "WaveNumber": null,
            "OrderId": 0,
            "OrderNumber": "TEST-0001",
            "ExternalOrderId": null,
            "Channel": "TEST",
            "Category": "STANDARD",
            "Priority": 5,
            "ShipMethod": "Ground",
            "RequestedShipDate": null,
            "Customer": {
                "Name": "Test Customer",
                "Email": null,
                "Phone": null
            },
            "ShipTo": {
                "Name": "Test Customer",
                "Address1": "1 Test St",
                "Address2": null,
                "City": "Testville",
                "State": "OH",
                "PostalCode": "00000",
                "Country": "US"
            },
            "Notes": "Test message - do not fulfil",
            "Lines": [
                {
                    "LineNumber": 1,
                    "ExternalLineId": null,
                    "Sku": "TS-BLK-S",
                    "Description": "Classic Tee - Black / S",
                    "Barcode": "001077351355",
                    "UnitOfMeasure": "EA",
                    "UnitType": "LINEAR",
                    "Weight": 0.4,
                    "WeightUnit": "lb",
                    "Length": 12.0,
                    "Width": 1.0,
                    "Height": 0.2,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 1,
                    "QuantityToPick": 1,
                    "Tasks": [
                        {
                            "TaskId": 0,
                            "TaskType": "PICK",
                            "Quantity": 1,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "TEST-LOC",
                                "Zone": null,
                                "Type": "BIN",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 0
                            },
                            "ToLocation": null,
                            "Priority": 5
                        }
                    ]
                },
                {
                    "LineNumber": 2,
                    "ExternalLineId": null,
                    "Sku": "TS-BLK-M",
                    "Description": "Classic Tee - Black / M",
                    "Barcode": "003124244184",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.4,
                    "WeightUnit": "lb",
                    "Length": null,
                    "Width": null,
                    "Height": null,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 2,
                    "QuantityToPick": 2,
                    "Tasks": [
                        {
                            "TaskId": 0,
                            "TaskType": "PICK",
                            "Quantity": 2,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "TEST-LOC",
                                "Zone": null,
                                "Type": "BIN",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 0
                            },
                            "ToLocation": null,
                            "Priority": 5
                        }
                    ]
                }
            ],
            "Callbacks": {
                "ConfirmTasks": "https://wms.example.com/api/automation/confirmations"
            },
            "SendToPaccurate": false
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutSignal" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutSignal" schema and the fields:
        """
        {
            "correlation_id": "TEST-0001",
            "MessageMetadata": {
                "MessageType": "GOODS_OUT_ORDER_RELEASED",
                "CorrelationId": "TEST-0001",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "test",
                "SourceMessageId": "6",
                "IsTest": true,
                "Timestamp": "2026-12-03T20:28:23.914956Z"
            },
            "Order": {
                "OrderNumber": "TEST-0001",
                "ExternalOrderId": null,
                "WaveNumber": null,
                "Warehouse": "DC1",
                "Channel": "TEST",
                "Category": "STANDARD",
                "Priority": 5,
                "ShipMethod": "Ground",
                "RequestedShipDate": null,
                "Customer": {
                    "Name": "Test Customer",
                    "Email": null,
                    "Phone": null
                },
                "ShipTo": {
                    "Name": "Test Customer",
                    "Address1": "1 Test St",
                    "Address2": null,
                    "City": "Testville",
                    "State": "OH",
                    "PostalCode": "00000",
                    "Country": "US"
                },
                "Notes": "Test message - do not fulfil",
                "Lines": [
                    {
                        "LineNumber": 1,
                        "Sku": "TS-BLK-S",
                        "Description": "Classic Tee - Black / S",
                        "Barcode": "001077351355",
                        "UnitType": "LINEAR",
                        "UnitOfMeasure": "EA",
                        "QuantityOrdered": 1,
                        "QuantityToPick": 1,
                        "Weight": {
                            "Value": 0.4,
                            "Unit": "lb"
                        },
                        "Dimensions": {
                            "Length": 12,
                            "Width": 1,
                            "Height": 0.2,
                            "Unit": "in"
                        },
                        "Tasks": [
                            {
                                "TaskId": 0,
                                "Quantity": 1,
                                "LotNumber": null,
                                "FromLocation": "TEST-LOC",
                                "PickSequence": 0
                            }
                        ]
                    },
                    {
                        "LineNumber": 2,
                        "Sku": "TS-BLK-M",
                        "Description": "Classic Tee - Black / M",
                        "Barcode": "003124244184",
                        "UnitType": "EACH",
                        "UnitOfMeasure": "EA",
                        "QuantityOrdered": 2,
                        "QuantityToPick": 2,
                        "Weight": {
                            "Value": 0.4,
                            "Unit": "lb"
                        },
                        "Dimensions": {
                            "Length": null,
                            "Width": null,
                            "Height": null,
                            "Unit": "in"
                        },
                        "Tasks": [
                            {
                                "TaskId": 0,
                                "Quantity": 2,
                                "LotNumber": null,
                                "FromLocation": "TEST-LOC",
                                "PickSequence": 0
                            }
                        ]
                    }
                ]
            },
            "Callbacks": {
                "ConfirmTasksUrl": "https://wms.example.com/api/automation/confirmations"
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsToSignal" SOFTBOT's correlationId is "TEST-0001"

    @jtd
    Scenario: task.cancelled - Picks cancelled in the WMS (order cancelled or unallocated)
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/wms/goods-out" with a body matching the "wms-task-cancelled" schema and the fields:
        """
        {
            "Event": "task.cancelled",
            "DeliveryId": 4,
            "SchemaVersion": "1.0",
            "IsTest": false,
            "OccurredAt": "2026-12-03T20:28:23.853430Z",
            "Warehouse": "DC1",
            "OrderNumber": "ORD000008",
            "ExternalOrderId": "#1044",
            "Category": "STANDARD",
            "Reason": "Order ORD000008 unallocated or cancelled",
            "Lines": [
                {
                    "LineNumber": 1,
                    "Sku": "MUG-12OZ",
                    "Description": "Ceramic Mug 12oz",
                    "Barcode": "000511466046",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.9,
                    "WeightUnit": "lb",
                    "Length": null,
                    "Width": null,
                    "Height": null,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 2,
                    "QuantityDone": 0,
                    "Tasks": [
                        {
                            "TaskId": 20,
                            "TaskType": "PICK"
                        }
                    ]
                }
            ],
            "SendToPaccurate": false
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutSignal" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutSignal" schema and the fields:
        """
        {
            "correlation_id": "ORD000008",
            "MessageMetadata": {
                "MessageType": "GOODS_OUT_ORDER_CANCELLED",
                "CorrelationId": "ORD000008",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "task.cancelled",
                "SourceMessageId": "4",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:28:23.853430Z"
            },
            "Cancellation": {
                "OrderNumber": "ORD000008",
                "ExternalOrderId": "#1044",
                "Warehouse": "DC1",
                "Category": "STANDARD",
                "Reason": "Order ORD000008 unallocated or cancelled",
                "Lines": [
                    {
                        "Sku": "MUG-12OZ",
                        "UnitType": "EACH",
                        "QuantityCancelled": 2,
                        "TaskIds": [
                            20
                        ]
                    }
                ]
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsToSignal" SOFTBOT's correlationId is "ORD000008"

    @jtd
    Scenario: putaway.created - Putaway task created by receiving
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/wms/goods-out" with a body matching the "wms-putaway-created" schema and the fields:
        """
        {
            "Event": "putaway.created",
            "DeliveryId": 5,
            "SchemaVersion": "1.0",
            "IsTest": false,
            "OccurredAt": "2026-12-03T20:28:23.883097Z",
            "Warehouse": "DC1",
            "ReceiptNumber": "RCV000003",
            "Reference": "PO-20001",
            "OrderNumber": null,
            "Category": "PUTAWAY",
            "Lines": [
                {
                    "LineNumber": 1,
                    "Sku": "MUG-12OZ",
                    "Description": "Ceramic Mug 12oz",
                    "Barcode": "000511466046",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.9,
                    "WeightUnit": "lb",
                    "Length": null,
                    "Width": null,
                    "Height": null,
                    "DimensionUnit": "in",
                    "LotTracked": false,
                    "Quantity": 12,
                    "QuantityToPick": 12,
                    "Tasks": [
                        {
                            "TaskId": 21,
                            "TaskType": "PUTAWAY",
                            "Quantity": 12,
                            "LotNumber": null,
                            "FromLocation": {
                                "Code": "DOCK-01",
                                "Zone": "RCV",
                                "Type": "DOCK",
                                "Aisle": null,
                                "Bay": null,
                                "Level": null,
                                "Position": null,
                                "Sequence": 10
                            },
                            "ToLocation": {
                                "Code": "A-03-03",
                                "Zone": "FWD",
                                "Type": "BIN",
                                "Aisle": "A",
                                "Bay": "03",
                                "Level": "03",
                                "Position": null,
                                "Sequence": 110
                            },
                            "Priority": 5
                        }
                    ]
                }
            ],
            "Callbacks": {
                "ConfirmTasks": "https://wms.example.com/api/automation/confirmations"
            },
            "SendToPaccurate": false
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutSignal" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutSignal" schema and the fields:
        """
        {
            "correlation_id": "RCV000003",
            "MessageMetadata": {
                "MessageType": "PUTAWAY_TASK_CREATED",
                "CorrelationId": "RCV000003",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "putaway.created",
                "SourceMessageId": "5",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:28:23.883097Z"
            },
            "Putaway": {
                "ReceiptNumber": "RCV000003",
                "Reference": "PO-20001",
                "Warehouse": "DC1",
                "Lines": [
                    {
                        "Sku": "MUG-12OZ",
                        "Description": "Ceramic Mug 12oz",
                        "UnitType": "EACH",
                        "Quantity": 12,
                        "Tasks": [
                            {
                                "TaskId": 21,
                                "Quantity": 12,
                                "LotNumber": null,
                                "FromLocation": "DOCK-01",
                                "ToLocation": "A-03-03"
                            }
                        ]
                    }
                ]
            },
            "Callbacks": {
                "ConfirmTasksUrl": "https://wms.example.com/api/automation/confirmations"
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsToSignal" SOFTBOT's correlationId is "RCV000003"

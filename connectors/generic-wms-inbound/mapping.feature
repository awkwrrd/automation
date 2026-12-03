@xunit:collection(SoftbotTestCollection)
@SOFTBOT:GenericWmsInbound
Feature: GenericWmsInbound SOFTBOT - Mapping
Ingests order messages from the Generic WMS (Event wave.released, order.released, test) on /api/poc/generic-wms/events
and publishes them as "GenericWmsGoodsOutOrder" signals.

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
        Given the "GenericWmsInbound" SOFTBOT's configuration has the fields:
        """
        {
            "EnableAuthPolicySecretName": "EnableAuthPolicy"
        }
        """
        Given the "GenericWmsInbound" SOFTBOT is deployed on the SBP

    @jtd
    Scenario: Minimum required fields
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/generic-wms/events" with a body matching the "GenericWmsOrderMessage" schema and the fields:
        """
        {
            "Event": "order.released",
            "DeliveryId": 57,
            "OccurredAt": "2026-12-03T20:28:23Z",
            "OrderNumber": "ORD000031",
            "Lines": [
                {
                    "Sku": "TS-BLK-S",
                    "Quantity": 2,
                    "Tasks": [
                        {
                            "TaskId": 118,
                            "Quantity": 2
                        }
                    ]
                }
            ]
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutOrder" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutOrder" schema and the fields:
        """
        {
            "correlation_id": "ORD000031",
            "MessageMetadata": {
                "MessageType": "GenericWmsGoodsOutOrder",
                "CorrelationId": "ORD000031",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "order.released",
                "SourceMessageId": "57",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:28:23Z"
            },
            "Order": {
                "OrderNumber": "ORD000031",
                "Lines": [
                    {
                        "Sku": "TS-BLK-S",
                        "QuantityOrdered": 2,
                        "Tasks": [
                            {
                                "TaskId": 118,
                                "Quantity": 2
                            }
                        ]
                    }
                ]
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsInbound" SOFTBOT's correlationId is "ORD000031"

    @jtd
    Scenario: Complete mapping example
        When the SOFTBOT receives a "POST" request on the endpoint "/api/poc/generic-wms/events" with a body matching the "GenericWmsOrderMessage" schema and the fields:
        """
        {
            "Event": "wave.released",
            "DeliveryId": 1,
            "SchemaVersion": "1.0",
            "IsTest": false,
            "OccurredAt": "2026-12-03T20:36:12.245595Z",
            "Warehouse": "DC1",
            "WaveNumber": "WAV000001",
            "OrderId": 6,
            "OrderNumber": "ORD000006",
            "ExternalOrderId": "#1042",
            "Channel": "SHOPIFY",
            "Category": "CONSOLIDATION",
            "Priority": 5,
            "ShipMethod": "UPS Ground",
            "RequestedShipDate": "2026-12-05",
            "Customer": {
                "Name": "Riley Buyer",
                "Email": "riley@example.com",
                "Phone": "+1-937-555-0100"
            },
            "ShipTo": {
                "Name": "Riley Buyer",
                "Address1": "5 Elm St",
                "Address2": "Suite 200",
                "City": "Dayton",
                "State": "OH",
                "PostalCode": "45402",
                "Country": "US"
            },
            "Notes": "Leave at the side door",
            "Lines": [
                {
                    "LineNumber": 1,
                    "ExternalLineId": "gid://shopify/LineItem/10421",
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
                    "ExternalLineId": "gid://shopify/LineItem/10422",
                    "Sku": "MUG-12OZ",
                    "Description": "Ceramic Mug 12oz",
                    "Barcode": "000511466046",
                    "UnitOfMeasure": "EA",
                    "UnitType": "EACH",
                    "Weight": 0.9,
                    "WeightUnit": "lb",
                    "Length": 5.0,
                    "Width": 4.0,
                    "Height": 4.5,
                    "DimensionUnit": "in",
                    "LotTracked": true,
                    "Quantity": 1,
                    "QuantityToPick": 1,
                    "Tasks": [
                        {
                            "TaskId": 18,
                            "TaskType": "PICK",
                            "Quantity": 1,
                            "LotNumber": "LOT-2611",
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
            }
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutOrder" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutOrder" schema and the fields:
        """
        {
            "correlation_id": "ORD000006",
            "MessageMetadata": {
                "MessageType": "GenericWmsGoodsOutOrder",
                "CorrelationId": "ORD000006",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "wave.released",
                "SourceMessageId": "1",
                "IsTest": false,
                "Timestamp": "2026-12-03T20:36:12.245595Z"
            },
            "Order": {
                "OrderNumber": "ORD000006",
                "OrderId": 6,
                "ExternalOrderId": "#1042",
                "WaveNumber": "WAV000001",
                "Warehouse": "DC1",
                "Channel": "SHOPIFY",
                "Category": "CONSOLIDATION",
                "Priority": 5,
                "ShipMethod": "UPS Ground",
                "RequestedShipDate": "2026-12-05",
                "Customer": {
                    "Name": "Riley Buyer",
                    "Email": "riley@example.com",
                    "Phone": "+1-937-555-0100"
                },
                "ShipTo": {
                    "Name": "Riley Buyer",
                    "Address1": "5 Elm St",
                    "Address2": "Suite 200",
                    "City": "Dayton",
                    "State": "OH",
                    "PostalCode": "45402",
                    "Country": "US"
                },
                "Notes": "Leave at the side door",
                "Lines": [
                    {
                        "LineNumber": 1,
                        "ExternalLineId": "gid://shopify/LineItem/10421",
                        "Sku": "TS-BLK-S",
                        "Description": "Classic Tee - Black / S",
                        "Barcode": "001077351355",
                        "UnitOfMeasure": "EA",
                        "UnitType": "LINEAR",
                        "LotTracked": false,
                        "Weight": 0.4,
                        "WeightUnit": "lb",
                        "Length": 12,
                        "Width": 1,
                        "Height": 0.2,
                        "DimensionUnit": "in",
                        "QuantityOrdered": 2,
                        "QuantityToPick": 2,
                        "Tasks": [
                            {
                                "TaskId": 17,
                                "TaskType": "PICK",
                                "Quantity": 2,
                                "LotNumber": null,
                                "Priority": 5,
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
                                }
                            }
                        ]
                    },
                    {
                        "LineNumber": 2,
                        "ExternalLineId": "gid://shopify/LineItem/10422",
                        "Sku": "MUG-12OZ",
                        "Description": "Ceramic Mug 12oz",
                        "Barcode": "000511466046",
                        "UnitOfMeasure": "EA",
                        "UnitType": "EACH",
                        "LotTracked": true,
                        "Weight": 0.9,
                        "WeightUnit": "lb",
                        "Length": 5,
                        "Width": 4,
                        "Height": 4.5,
                        "DimensionUnit": "in",
                        "QuantityOrdered": 1,
                        "QuantityToPick": 1,
                        "Tasks": [
                            {
                                "TaskId": 18,
                                "TaskType": "PICK",
                                "Quantity": 1,
                                "LotNumber": "LOT-2611",
                                "Priority": 5,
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
                                }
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
        And the "GenericWmsInbound" SOFTBOT's correlationId is "ORD000006"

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
            "Event": "wave.released",
            "OccurredAt": "2026-12-03T20:59:06Z",
            "OrderNumber": "ORD000003",
            "Lines": [
                {
                    "Sku": "KDX-PORSCHE-BLU-001",
                    "Tasks": [
                        {
                            "TaskId": 33,
                            "Quantity": 1
                        }
                    ]
                }
            ]
        }
        """
        Then the SOFTBOT publishes a "GenericWmsGoodsOutOrder" event on the SOFTBOT Platform with a body matching the "GenericWmsGoodsOutOrder" schema and the fields:
        """
        {
            "MessageMetadata": {
                "CorrelationId": "ORD000003",
                "MessageTimestamp": "2026-12-03T20:59:06Z",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "wave.released",
                "IsTest": false
            },
            "Task": {
                "ExternalId": "ORD000003",
                "TaskType": "PICK",
                "Characteristics": {
                    "ContainerType": "DEFAULT",
                    "DueDate": "2026-12-03T20:59:06Z",
                    "OrderCategory": "STANDARD",
                    "Priority": "5"
                },
                "WorkItems": [
                    {
                        "ExternalId": "33",
                        "WorkType": "PICK",
                        "Characteristics": {
                            "Sku": "KDX-PORSCHE-BLU-001",
                            "Quantity": "1",
                            "UnitType": "EACH"
                        }
                    }
                ]
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsInbound" SOFTBOT's correlationId is "ORD000003"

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
            "MessageMetadata": {
                "CorrelationId": "ORD000006",
                "MessageTimestamp": "2026-12-03T20:36:12.245595Z",
                "SourceSystem": "GenericWMS",
                "SourceEvent": "wave.released",
                "SourceMessageId": "1",
                "SchemaVersion": "1.0",
                "IsTest": false,
                "ConfirmTasksUrl": "https://wms.example.com/api/automation/confirmations"
            },
            "Task": {
                "ExternalId": "ORD000006",
                "TaskType": "PICK",
                "Characteristics": {
                    "ContainerType": "DEFAULT",
                    "DueDate": "2026-12-05T00:00:00Z",
                    "OrderCategory": "CONSOLIDATION",
                    "Priority": "5",
                    "Instructions": "Leave at the side door",
                    "OrderId": 6,
                    "ExternalOrderId": "#1042",
                    "WaveNumber": "WAV000001",
                    "Warehouse": "DC1",
                    "Channel": "SHOPIFY",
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
                    }
                },
                "WorkItems": [
                    {
                        "ExternalId": "17",
                        "WorkType": "PICK",
                        "Characteristics": {
                            "Sku": "TS-BLK-S",
                            "Quantity": "2",
                            "Lot": null,
                            "UnitType": "LINEAR",
                            "SequenceNumber": "1",
                            "LineNumber": 1,
                            "ExternalLineId": "gid://shopify/LineItem/10421",
                            "Description": "Classic Tee - Black / S",
                            "Barcode": "001077351355",
                            "UnitOfMeasure": "EA",
                            "Weight": 0.4,
                            "WeightUnit": "lb",
                            "Length": 12,
                            "Width": 1,
                            "Height": 0.2,
                            "DimensionUnit": "in",
                            "LotTracked": false,
                            "QuantityOrdered": 2,
                            "QuantityToPick": 2,
                            "TaskPriority": 5,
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
                    },
                    {
                        "ExternalId": "18",
                        "WorkType": "PICK",
                        "Characteristics": {
                            "Sku": "MUG-12OZ",
                            "Quantity": "1",
                            "Lot": "LOT-2611",
                            "UnitType": "EACH",
                            "SequenceNumber": "2",
                            "LineNumber": 2,
                            "ExternalLineId": "gid://shopify/LineItem/10422",
                            "Description": "Ceramic Mug 12oz",
                            "Barcode": "000511466046",
                            "UnitOfMeasure": "EA",
                            "Weight": 0.9,
                            "WeightUnit": "lb",
                            "Length": 5,
                            "Width": 4,
                            "Height": 4.5,
                            "DimensionUnit": "in",
                            "LotTracked": true,
                            "QuantityOrdered": 1,
                            "QuantityToPick": 1,
                            "TaskPriority": 5,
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
                    }
                ]
            }
        }
        """
        And the SOFTBOT responds with a "200" status code
        And the "GenericWmsInbound" SOFTBOT's correlationId is "ORD000006"

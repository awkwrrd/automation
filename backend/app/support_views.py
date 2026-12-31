"""Read-only views for support staff (SQL Server Management Studio, pgAdmin, Excel ...): schema `support`.

The tables use internal ids (location_id 17, item_id 4); these views show codes, SKUs and order numbers instead,
with the columns of the data export. They are (re)created at every start on SQL Server and PostgreSQL. On SQL Server
the read-only login `wms_support` (created by deploy/mssql/init.sql) may read everything except users, API keys,
integration endpoints and Shopify stores, which hold password hashes and credentials.
"""
from __future__ import annotations

import logging

from sqlalchemy import Select, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import aliased

from .models import (
    Allocation,
    InboundLine,
    InboundOrder,
    IntegrationEndpoint,
    InventoryBalance,
    InventoryTransaction,
    Item,
    Location,
    OutboundLine,
    OutboundMessage,
    OutboundOrder,
    Shipment,
    Supplier,
    Task,
    Warehouse,
    Wave,
    Zone,
)

log = logging.getLogger(__name__)
SCHEMA = "support"
SUPPORT_LOGIN = "wms_support"
# tables holding password hashes, API key hashes and third-party credentials
PRIVATE_TABLES = ["users", "api_keys", "integration_endpoints", "shopify_stores"]


def _inventory() -> Select:
    loc, wh, zone = aliased(Location), aliased(Warehouse), aliased(Zone)
    b = InventoryBalance
    return (select(wh.code.label("warehouse"), loc.code.label("location"), zone.code.label("zone"),
                   Item.sku, Item.name.label("item_name"), b.lot_number, b.expiration_date, b.status,
                   b.qty_on_hand, b.qty_allocated, (b.qty_on_hand - b.qty_allocated).label("qty_available"),
                   b.received_at, b.updated_at)
            .join(loc, loc.id == b.location_id).join(wh, wh.id == loc.warehouse_id)
            .outerjoin(zone, zone.id == loc.zone_id).join(Item, Item.id == b.item_id)
            .where(b.qty_on_hand != 0))


def _items() -> Select:
    stock = (select(InventoryBalance.item_id, func.sum(InventoryBalance.qty_on_hand).label("on_hand"),
                    func.sum(InventoryBalance.qty_allocated).label("allocated"))
             .group_by(InventoryBalance.item_id).subquery())
    home, home_wh = aliased(Location), aliased(Warehouse)
    return (select(Item.sku, Item.name, Item.description, Item.barcode, Item.category, Item.brand,
                   Supplier.code.label("supplier"), Item.uom, Item.unit_type, Item.unit_cost, Item.price,
                   Item.weight, Item.weight_unit, Item.length, Item.width, Item.height, Item.dim_unit,
                   Item.reorder_point, Item.reorder_qty, Item.lot_tracked,
                   home_wh.code.label("default_warehouse"), home.code.label("default_location"),
                   func.coalesce(stock.c.on_hand, 0).label("qty_on_hand"),
                   func.coalesce(stock.c.allocated, 0).label("qty_allocated"),
                   Item.active, Item.shopify_variant_id, Item.created_at, Item.updated_at)
            .outerjoin(Supplier, Supplier.id == Item.supplier_id)
            .outerjoin(home, home.id == Item.default_location_id).outerjoin(home_wh, home_wh.id == home.warehouse_id)
            .outerjoin(stock, stock.c.item_id == Item.id))


def _locations() -> Select:
    return (select(Warehouse.code.label("warehouse"), Location.code.label("location"), Zone.code.label("zone"),
                   Zone.zone_type, Location.aisle, Location.bay, Location.level, Location.position,
                   Location.location_type, Location.pickable, Location.pick_sequence, Location.max_units,
                   Location.active)
            .join(Warehouse, Warehouse.id == Location.warehouse_id).outerjoin(Zone, Zone.id == Location.zone_id))


def _orders() -> Select:
    lines = (select(OutboundLine.order_id, func.count().label("lines"),
                    func.sum(OutboundLine.qty_ordered).label("units_ordered"),
                    func.sum(OutboundLine.qty_allocated).label("units_allocated"),
                    func.sum(OutboundLine.qty_picked).label("units_picked"),
                    func.sum(OutboundLine.qty_shipped).label("units_shipped"))
             .group_by(OutboundLine.order_id).subquery())
    o = OutboundOrder
    return (select(o.number.label("order_number"), o.status, o.category, o.channel, o.priority,
                   Warehouse.code.label("warehouse"), Wave.number.label("wave"), o.customer_name, o.customer_email,
                   o.customer_phone, o.ship_name, o.ship_address1, o.ship_address2, o.ship_city, o.ship_state,
                   o.ship_postal_code, o.ship_country, o.ship_method, o.requested_ship_date, o.external_id,
                   o.shopify_order_id, o.notes, func.coalesce(lines.c.lines, 0).label("lines"),
                   func.coalesce(lines.c.units_ordered, 0).label("units_ordered"),
                   func.coalesce(lines.c.units_allocated, 0).label("units_allocated"),
                   func.coalesce(lines.c.units_picked, 0).label("units_picked"),
                   func.coalesce(lines.c.units_shipped, 0).label("units_shipped"), o.created_at, o.shipped_at)
            .join(Warehouse, Warehouse.id == o.warehouse_id).outerjoin(Wave, Wave.id == o.wave_id)
            .outerjoin(lines, lines.c.order_id == o.id))


def _order_lines() -> Select:
    o, ln = OutboundOrder, OutboundLine
    return (select(o.number.label("order_number"), o.status.label("order_status"), ln.line_no, Item.sku,
                   Item.name.label("item_name"), ln.qty_ordered, ln.qty_allocated, ln.qty_picked, ln.qty_shipped,
                   (ln.qty_ordered - ln.qty_shipped).label("qty_open"), ln.external_line_id)
            .join(o, o.id == ln.order_id).join(Item, Item.id == ln.item_id))


def _allocations() -> Select:
    loc, staged = aliased(Location), aliased(Location)
    a, ln = Allocation, OutboundLine
    return (select(OutboundOrder.number.label("order_number"), ln.line_no, Item.sku, loc.code.label("location"),
                   a.lot_number, a.qty, a.qty_picked, staged.code.label("staged_location"), a.status, a.created_at)
            .join(ln, ln.id == a.order_line_id).join(OutboundOrder, OutboundOrder.id == ln.order_id)
            .join(Item, Item.id == a.item_id).join(loc, loc.id == a.location_id)
            .outerjoin(staged, staged.id == a.staged_location_id))


def _receipts() -> Select:
    lines = (select(InboundLine.inbound_id, func.count().label("lines"),
                    func.sum(InboundLine.qty_expected).label("units_expected"),
                    func.sum(InboundLine.qty_received).label("units_received"))
             .group_by(InboundLine.inbound_id).subquery())
    r = InboundOrder
    return (select(r.number.label("receipt_number"), r.order_type, r.status, Warehouse.code.label("warehouse"),
                   Supplier.code.label("supplier"), r.reference, r.expected_date, r.notes,
                   func.coalesce(lines.c.lines, 0).label("lines"),
                   func.coalesce(lines.c.units_expected, 0).label("units_expected"),
                   func.coalesce(lines.c.units_received, 0).label("units_received"), r.created_at, r.closed_at)
            .join(Warehouse, Warehouse.id == r.warehouse_id).outerjoin(Supplier, Supplier.id == r.supplier_id)
            .outerjoin(lines, lines.c.inbound_id == r.id))


def _receipt_lines() -> Select:
    r, ln = InboundOrder, InboundLine
    return (select(r.number.label("receipt_number"), r.status.label("receipt_status"), ln.line_no, Item.sku,
                   Item.name.label("item_name"), ln.qty_expected, ln.qty_received,
                   (ln.qty_expected - ln.qty_received).label("qty_remaining"))
            .join(r, r.id == ln.inbound_id).join(Item, Item.id == ln.item_id))


def _tasks() -> Select:
    src, dst = aliased(Location), aliased(Location)
    t = Task
    return (select(t.id.label("task_id"), t.task_type, t.status, t.priority, Warehouse.code.label("warehouse"),
                   Item.sku, t.lot_number, t.qty, t.qty_done, src.code.label("from_location"),
                   dst.code.label("to_location"), OutboundOrder.number.label("order_number"),
                   InboundOrder.number.label("receipt_number"), Wave.number.label("wave"), t.reference_number,
                   t.assigned_to, t.created_at, t.completed_at, t.completed_by)
            .join(Warehouse, Warehouse.id == t.warehouse_id).join(Item, Item.id == t.item_id)
            .outerjoin(src, src.id == t.from_location_id).outerjoin(dst, dst.id == t.to_location_id)
            .outerjoin(OutboundOrder, OutboundOrder.id == t.order_id)
            .outerjoin(InboundLine, InboundLine.id == t.inbound_line_id)
            .outerjoin(InboundOrder, InboundOrder.id == InboundLine.inbound_id)
            .outerjoin(Wave, Wave.id == t.wave_id))


def _shipments() -> Select:
    s = Shipment
    return (select(s.number.label("shipment_number"), OutboundOrder.number.label("order_number"), s.status,
                   s.carrier, s.service, s.tracking_number, s.packages, s.weight, s.packed_by, s.packed_at,
                   s.shipped_at)
            .join(OutboundOrder, OutboundOrder.id == s.order_id))


def _transactions() -> Select:
    src, dst = aliased(Location), aliased(Location)
    t = InventoryTransaction
    return (select(t.id.label("transaction_id"), t.created_at, t.txn_type, Item.sku, Warehouse.code.label("warehouse"),
                   src.code.label("from_location"), dst.code.label("to_location"), t.lot_number, t.qty,
                   t.from_status, t.to_status, t.reason_code, t.reference_type, t.reference_number, t.username,
                   t.notes)
            .join(Item, Item.id == t.item_id).outerjoin(Warehouse, Warehouse.id == t.warehouse_id)
            .outerjoin(src, src.id == t.from_location_id).outerjoin(dst, dst.id == t.to_location_id))


def _messages() -> Select:
    m = OutboundMessage
    return (select(m.id.label("message_id"), IntegrationEndpoint.name.label("endpoint"), m.event, m.reference,
                   m.status, m.attempts, m.response_code, m.last_error, m.created_at, m.last_attempt_at, m.sent_at,
                   m.next_attempt_at, m.payload, m.response_body)
            .join(IntegrationEndpoint, IntegrationEndpoint.id == m.endpoint_id))


VIEWS: dict[str, Select] = {
    "inventory": _inventory(),
    "items": _items(),
    "locations": _locations(),
    "orders": _orders(),
    "order_lines": _order_lines(),
    "allocations": _allocations(),
    "receipts": _receipts(),
    "receipt_lines": _receipt_lines(),
    "tasks": _tasks(),
    "shipments": _shipments(),
    "transactions": _transactions(),
    "outbound_messages": _messages(),
}


def view_sql(name: str, dialect) -> str:
    # On SQL Server a view in schema support looks up an unqualified name in support first (support.items would be
    # the view itself), so the tables are written as dbo.<table> there.
    kw = {"schema_translate_map": {None: "dbo"}, "render_schema_translate": True} if dialect.name == "mssql" else {}
    return str(VIEWS[name].compile(dialect=dialect, compile_kwargs={"literal_binds": True}, **kw))


def statements(dialect) -> list[str]:
    """The DDL that (re)creates the schema and views on this database."""
    name = dialect.name
    out: list[str] = []
    if name == "mssql":
        out.append(f"IF SCHEMA_ID('{SCHEMA}') IS NULL EXEC('CREATE SCHEMA {SCHEMA}')")
        for v in VIEWS:
            out.append(f"CREATE OR ALTER VIEW {SCHEMA}.{v} AS\n{view_sql(v, dialect)}")
        for t in PRIVATE_TABLES:
            out.append(f"IF USER_ID('{SUPPORT_LOGIN}') IS NOT NULL AND OBJECT_ID('dbo.{t}') IS NOT NULL "
                       f"DENY SELECT ON dbo.{t} TO {SUPPORT_LOGIN}")
    elif name == "postgresql":
        out.append(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        for v in VIEWS:  # DROP + CREATE: CREATE OR REPLACE cannot change a view's columns
            out.append(f"DROP VIEW IF EXISTS {SCHEMA}.{v}")
            out.append(f"CREATE VIEW {SCHEMA}.{v} AS\n{view_sql(v, dialect)}")
        out.append(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{SUPPORT_LOGIN}') THEN "
                   f"GRANT USAGE ON SCHEMA {SCHEMA} TO {SUPPORT_LOGIN}; "
                   f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {SUPPORT_LOGIN}; END IF; END $$")
    return out


def install(engine: Engine, raise_errors: bool = False) -> None:
    """Create / refresh the support views. A failure is logged and does not stop the WMS (unless raise_errors)."""
    stmts = statements(engine.dialect)
    if not stmts:
        return
    try:
        with engine.begin() as conn:
            for s in stmts:
                conn.exec_driver_sql(s)
        log.info("support views ready: %s.%s", SCHEMA, f", {SCHEMA}.".join(VIEWS))
    except Exception:  # noqa: BLE001
        log.exception("could not create the support views")
        if raise_errors:
            raise



def drop(engine: Engine) -> None:
    """Remove the views (before tables are dropped: PostgreSQL will not drop a table a view reads)."""
    if engine.dialect.name not in ("mssql", "postgresql"):
        return
    with engine.begin() as conn:
        for v in VIEWS:
            conn.exec_driver_sql(f"DROP VIEW IF EXISTS {SCHEMA}.{v}")

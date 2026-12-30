"""Data export / import in plain, system-neutral files.

Every dataset is a flat table keyed by business codes (warehouse code, location code, SKU, order number), never by
Dockyard's internal ids, so the files can be loaded into another WMS (or back into Dockyard) without translation.
Orders and receipts have one row per line with the header fields repeated - the usual shape for WMS imports.

Export: one CSV per dataset, or a zip with every CSV, the same data as JSON, and a README describing the columns.
Import: the same CSVs (or that zip). Master data is created or updated by its code; inventory rows set the on-hand
quantity (posted as ADJUST transactions with reason IMPORT); orders and receipts are created if their number is new.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..errors import WMSError
from ..models import (
    InboundLine,
    InboundOrder,
    InboundStatus,
    InboundType,
    InventoryBalance,
    InventoryStatus,
    InventoryTransaction,
    Item,
    Location,
    LocationType,
    NumberSequence,
    OrderStatus,
    OutboundLine,
    OutboundOrder,
    Supplier,
    Warehouse,
    Zone,
    ZoneType,
    utcnow,
)
from . import inventory as inv
from .common import PREFIXES
from .inbound import _refresh_status as refresh_receipt_status

FORMAT_VERSION = 1


# ------------------------------------------------------------------ column definitions
@dataclass(frozen=True)
class Col:
    name: str
    kind: str = "str"          # str | int | dec | bool | date | datetime | enum
    required: bool = False     # required on import
    export_only: bool = False  # written on export, ignored on import
    enum: type[StrEnum] | None = None
    doc: str = ""


def C(name, kind="str", doc="", **kw) -> Col:
    return Col(name, kind, doc=doc, **kw)


@dataclass
class Dataset:
    name: str
    title: str
    doc: str
    columns: list[Col]
    rows: Callable[[Session, str], Iterable[dict]]
    load: Callable[[Session, list[tuple[int, dict]], "ImportResult", str], None] | None = None
    scoped: bool = False  # supports scope=open|all
    key: list[str] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return f"{self.name}.csv"


@dataclass
class ImportResult:
    dataset: str
    rows: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def error(self, row: int, msg: str) -> None:
        self.errors.append(f"{self.dataset}.csv row {row}: {msg}")

    def skip(self, row: int, msg: str) -> None:
        self.skipped += 1
        self.notes.append(f"{self.dataset}.csv row {row}: {msg}")


# ------------------------------------------------------------------ value conversion
def to_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        s = format(v.normalize(), "f")
        return s
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat() + ("" if v.tzinfo else "Z")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def to_json(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (datetime, date)):
        return to_text(v)
    return v


_TRUE = {"1", "true", "yes", "y", "t"}
_FALSE = {"0", "false", "no", "n", "f"}


def parse(col: Col, raw: str | None):
    """Text from a CSV cell -> Python value. Empty means 'not given' (None)."""
    s = (raw or "").strip()
    if s == "":
        return None
    try:
        if col.kind == "int":
            d = Decimal(s)
            if d != d.to_integral_value():
                raise ValueError
            return int(d)
        if col.kind == "dec":
            return Decimal(s)
        if col.kind == "bool":
            if s.lower() in _TRUE:
                return True
            if s.lower() in _FALSE:
                return False
            raise ValueError
        if col.kind == "date":
            return date.fromisoformat(s[:10])
        if col.kind == "datetime":
            return datetime.fromisoformat(s.replace("Z", ""))
        if col.kind == "enum":
            assert col.enum is not None
            v = s.upper().replace(" ", "_")
            if v not in col.enum.__members__.values():
                raise ValueError
            return v
    except (ValueError, InvalidOperation):
        allowed = f" (one of {', '.join(col.enum)})" if col.enum else ""
        expect = {"int": "a whole number", "dec": "a number", "bool": "true or false",
                  "date": "a date YYYY-MM-DD", "datetime": "a date-time"}.get(col.kind, "a valid value")
        raise WMSError(f"{col.name} '{s}' is not {expect}{allowed}") from None
    return s


# ------------------------------------------------------------------ lookups shared by the loaders
class Refs:
    """Resolves codes to rows, with caching for one import."""

    def __init__(self, db: Session):
        self.db = db
        self._wh: dict[str, Warehouse | None] = {}
        self._items: dict[str, Item | None] = {}
        self._locs: dict[tuple[int, str], Location | None] = {}
        self._zones: dict[tuple[int, str], Zone | None] = {}
        self._sup: dict[str, Supplier | None] = {}

    def forget(self) -> None:
        self.__init__(self.db)

    def warehouse(self, code: str | None) -> Warehouse:
        if not code:
            whs = self.db.scalars(select(Warehouse)).all()
            if len(whs) == 1:
                return whs[0]
            raise WMSError("warehouse is required (there is more than one warehouse)")
        if code not in self._wh:
            self._wh[code] = self.db.scalar(select(Warehouse).where(Warehouse.code == code))
        if self._wh[code] is None:
            raise WMSError(f"unknown warehouse '{code}'")
        return self._wh[code]  # type: ignore[return-value]

    def item(self, sku: str) -> Item:
        if sku not in self._items:
            self._items[sku] = self.db.scalar(select(Item).where(Item.sku == sku))
        if self._items[sku] is None:
            raise WMSError(f"unknown SKU '{sku}'")
        return self._items[sku]  # type: ignore[return-value]

    def location(self, wh: Warehouse, code: str) -> Location:
        k = (wh.id, code)
        if k not in self._locs:
            self._locs[k] = self.db.scalar(select(Location).where(Location.warehouse_id == wh.id, Location.code == code))
        if self._locs[k] is None:
            raise WMSError(f"unknown location '{code}' in warehouse {wh.code}")
        return self._locs[k]  # type: ignore[return-value]

    def zone(self, wh: Warehouse, code: str) -> Zone:
        k = (wh.id, code)
        if k not in self._zones:
            self._zones[k] = self.db.scalar(select(Zone).where(Zone.warehouse_id == wh.id, Zone.code == code))
        if self._zones[k] is None:
            raise WMSError(f"unknown zone '{code}' in warehouse {wh.code}")
        return self._zones[k]  # type: ignore[return-value]

    def supplier(self, code: str) -> Supplier:
        if code not in self._sup:
            self._sup[code] = self.db.scalar(select(Supplier).where(Supplier.code == code))
        if self._sup[code] is None:
            raise WMSError(f"unknown supplier '{code}'")
        return self._sup[code]  # type: ignore[return-value]


def _apply(obj, values: dict) -> bool:
    """Set the given (non-None) values; True if anything changed."""
    changed = False
    for k, v in values.items():
        if v is not None and getattr(obj, k) != v:
            setattr(obj, k, v)
            changed = True
    return changed


def _missing(cols: list[Col], row: dict) -> list[str]:
    return [c.name for c in cols if c.required and row.get(c.name) is None]


# ------------------------------------------------------------------ warehouses
WAREHOUSE_COLS = [
    C("code", required=True, doc="Warehouse code (unique)"), C("name", required=True),
    C("address1"), C("city"), C("state"), C("postal_code"), C("country"),
    C("active", "bool", "true / false"),
]


def _warehouse_rows(db: Session, _scope: str) -> Iterator[dict]:
    for w in db.scalars(select(Warehouse).order_by(Warehouse.code)):
        yield {c.name: getattr(w, c.name) for c in WAREHOUSE_COLS}


def _simple_upsert(model, key: str, cols: list[Col]):
    def load(db: Session, rows: list[tuple[int, dict]], res: ImportResult, _user: str) -> None:
        for n, row in rows:
            obj = db.scalar(select(model).where(getattr(model, key) == row[key]))
            values = {c.name: row.get(c.name) for c in cols}
            if obj is None:
                if row.get("name") is None:
                    res.error(n, f"name is required for a new {key} '{row[key]}'")
                    continue
                db.add(model(**{k: v for k, v in values.items() if v is not None}))
                db.flush()
                res.created += 1
            elif _apply(obj, values):
                res.updated += 1
            else:
                res.unchanged += 1
    return load


# ------------------------------------------------------------------ zones
ZONE_COLS = [
    C("warehouse", doc="Warehouse code (may be left empty if there is only one warehouse)"),
    C("code", required=True, doc="Zone code (unique within the warehouse)"), C("name", required=True),
    C("zone_type", "enum", enum=ZoneType),
]


def _zone_rows(db: Session, _scope: str) -> Iterator[dict]:
    for z in db.scalars(select(Zone).options(joinedload(Zone.warehouse)).join(Warehouse, Warehouse.id == Zone.warehouse_id)
                        .order_by(Warehouse.code, Zone.code)):
        yield {"warehouse": z.warehouse.code, "code": z.code, "name": z.name, "zone_type": z.zone_type}


def _zone_load(db: Session, rows, res: ImportResult, _user: str) -> None:
    refs = Refs(db)
    for n, row in rows:
        try:
            wh = refs.warehouse(row.get("warehouse"))
        except WMSError as e:
            res.error(n, e.message)
            continue
        z = db.scalar(select(Zone).where(Zone.warehouse_id == wh.id, Zone.code == row["code"]))
        values = {"name": row.get("name"), "zone_type": row.get("zone_type")}
        if z is None:
            db.add(Zone(warehouse_id=wh.id, code=row["code"], name=row["name"],
                        zone_type=row.get("zone_type") or ZoneType.STORAGE))
            db.flush()
            res.created += 1
        elif _apply(z, values):
            res.updated += 1
        else:
            res.unchanged += 1


# ------------------------------------------------------------------ locations
LOCATION_COLS = [
    C("warehouse", doc="Warehouse code (may be left empty if there is only one warehouse)"),
    C("code", required=True, doc="Location code (unique within the warehouse)"),
    C("zone", doc="Zone code"), C("aisle"), C("bay"), C("level"), C("position"),
    C("location_type", "enum", enum=LocationType), C("pickable", "bool"), C("pick_sequence", "int"),
    C("max_units", "int"), C("active", "bool"),
]


def _location_rows(db: Session, _scope: str) -> Iterator[dict]:
    stmt = (select(Location).options(joinedload(Location.warehouse), joinedload(Location.zone))
            .join(Warehouse, Warehouse.id == Location.warehouse_id).order_by(Warehouse.code, Location.code))
    for loc in db.scalars(stmt):
        yield {"warehouse": loc.warehouse.code, "code": loc.code, "zone": loc.zone.code if loc.zone else None,
               **{c.name: getattr(loc, c.name) for c in LOCATION_COLS[3:]}}


def _location_load(db: Session, rows, res: ImportResult, _user: str) -> None:
    refs = Refs(db)
    for n, row in rows:
        try:
            wh = refs.warehouse(row.get("warehouse"))
            zone_id = refs.zone(wh, row["zone"]).id if row.get("zone") else None
        except WMSError as e:
            res.error(n, e.message)
            continue
        values = {c.name: row.get(c.name) for c in LOCATION_COLS[3:]}
        values["zone_id"] = zone_id
        loc = db.scalar(select(Location).where(Location.warehouse_id == wh.id, Location.code == row["code"]))
        if loc is None:
            db.add(Location(warehouse_id=wh.id, code=row["code"], **{k: v for k, v in values.items() if v is not None}))
            db.flush()
            res.created += 1
        elif _apply(loc, values):
            res.updated += 1
        else:
            res.unchanged += 1


# ------------------------------------------------------------------ suppliers
SUPPLIER_COLS = [
    C("code", required=True, doc="Supplier code (unique)"), C("name", required=True),
    C("contact_name"), C("email"), C("phone"), C("active", "bool"),
]


def _supplier_rows(db: Session, _scope: str) -> Iterator[dict]:
    for s in db.scalars(select(Supplier).order_by(Supplier.code)):
        yield {c.name: getattr(s, c.name) for c in SUPPLIER_COLS}


# ------------------------------------------------------------------ items
_ITEM_PLAIN = [
    C("description"), C("barcode"), C("category"), C("brand"),
]
_ITEM_REST = [
    C("uom", doc="Unit of measure, e.g. EA"), C("unit_type", doc="e.g. EACH or LINEAR"),
    C("unit_cost", "dec"), C("price", "dec"), C("weight", "dec"), C("weight_unit"),
    C("length", "dec"), C("width", "dec"), C("height", "dec"), C("dim_unit"),
    C("reorder_point", "int"), C("reorder_qty", "int"), C("lot_tracked", "bool"),
]
ITEM_COLS = [
    C("sku", required=True, doc="Item number (unique)"), C("name", required=True),
    *_ITEM_PLAIN, C("supplier", doc="Supplier code"), *_ITEM_REST,
    C("default_warehouse", doc="Warehouse of the default location"),
    C("default_location", doc="Default (home) location code"),
    C("image_url"), C("active", "bool"),
]


def _item_rows(db: Session, _scope: str) -> Iterator[dict]:
    stmt = (select(Item).options(joinedload(Item.supplier), joinedload(Item.default_location)
                                 .joinedload(Location.warehouse)).order_by(Item.sku))
    for it in db.scalars(stmt):
        loc = it.default_location
        yield {"sku": it.sku, "name": it.name, **{c.name: getattr(it, c.name) for c in _ITEM_PLAIN},
               "supplier": it.supplier.code if it.supplier else None,
               **{c.name: getattr(it, c.name) for c in _ITEM_REST},
               "default_warehouse": loc.warehouse.code if loc else None,
               "default_location": loc.code if loc else None,
               "image_url": it.image_url, "active": it.active}


def _item_load(db: Session, rows, res: ImportResult, _user: str) -> None:
    refs = Refs(db)
    for n, row in rows:
        try:
            supplier_id = refs.supplier(row["supplier"]).id if row.get("supplier") else None
            loc_id = None
            if row.get("default_location"):
                loc_id = refs.location(refs.warehouse(row.get("default_warehouse")), row["default_location"]).id
        except WMSError as e:
            res.error(n, e.message)
            continue
        values = {c.name: row.get(c.name) for c in (*_ITEM_PLAIN, *_ITEM_REST)}
        values.update(name=row.get("name"), image_url=row.get("image_url"), active=row.get("active"),
                      supplier_id=supplier_id, default_location_id=loc_id)
        it = db.scalar(select(Item).where(Item.sku == row["sku"]))
        if it is None:
            if row.get("name") is None:
                res.error(n, f"name is required for a new SKU '{row['sku']}'")
                continue
            db.add(Item(sku=row["sku"], **{k: v for k, v in values.items() if v is not None}))
            db.flush()
            res.created += 1
        elif _apply(it, values):
            res.updated += 1
        else:
            res.unchanged += 1


# ------------------------------------------------------------------ inventory
INVENTORY_COLS = [
    C("warehouse", doc="Warehouse code (may be left empty if there is only one warehouse)"),
    C("location", required=True, doc="Location code"), C("sku", required=True),
    C("lot_number", doc="Empty if the item is not lot-tracked"), C("expiration_date", "date"),
    C("status", "enum", enum=InventoryStatus, doc="Default AVAILABLE"),
    C("qty_on_hand", "int", required=True, doc="On-hand quantity; on import this becomes the quantity"),
    C("qty_allocated", "int", export_only=True, doc="Reserved for orders (export only)"),
    C("qty_available", "int", export_only=True, doc="On hand minus allocated (export only)"),
]


def _inventory_rows(db: Session, _scope: str) -> Iterator[dict]:
    stmt = (select(InventoryBalance)
            .options(joinedload(InventoryBalance.item),
                     joinedload(InventoryBalance.location).joinedload(Location.warehouse))
            .join(Location, Location.id == InventoryBalance.location_id)
            .join(Warehouse, Warehouse.id == Location.warehouse_id).join(Item, Item.id == InventoryBalance.item_id)
            .where(InventoryBalance.qty_on_hand != 0)
            .order_by(Warehouse.code, Location.code, Item.sku, InventoryBalance.lot_number))
    for b in db.scalars(stmt):
        yield {"warehouse": b.location.warehouse.code, "location": b.location.code, "sku": b.item.sku,
               "lot_number": b.lot_number or None, "expiration_date": b.expiration_date, "status": b.status,
               "qty_on_hand": b.qty_on_hand, "qty_allocated": b.qty_allocated, "qty_available": b.qty_available}


def _inventory_load(db: Session, rows, res: ImportResult, user: str) -> None:
    refs = Refs(db)
    for n, row in rows:
        target = row["qty_on_hand"]
        if target < 0:
            res.error(n, "qty_on_hand cannot be negative")
            continue
        try:
            wh = refs.warehouse(row.get("warehouse"))
            loc = refs.location(wh, row["location"])
            item = refs.item(row["sku"])
            lot = row.get("lot_number") or ""
            status = row.get("status") or InventoryStatus.AVAILABLE
            bal = db.scalar(select(InventoryBalance).where(
                InventoryBalance.item_id == item.id, InventoryBalance.location_id == loc.id,
                InventoryBalance.lot_number == lot, InventoryBalance.status == status))
            current = bal.qty_on_hand if bal else 0
            if target == current:
                if bal is not None and row.get("expiration_date") and bal.expiration_date != row["expiration_date"]:
                    bal.expiration_date = row["expiration_date"]
                    res.updated += 1
                else:
                    res.unchanged += 1
                continue
            inv.adjust(db, item_id=item.id, location_id=loc.id, qty_delta=target - current, reason_code="IMPORT",
                       username=user, lot=lot, status=status, expiration_date=row.get("expiration_date"),
                       notes="Data import", reference_type="IMPORT")
            if current == 0:
                res.created += 1
            else:
                res.updated += 1
        except WMSError as e:
            res.error(n, e.message)


# ------------------------------------------------------------------ receipts (inbound)
RECEIPT_HEADER = [
    C("receipt_number", required=True, doc="Receipt / PO / ASN number (unique)"),
    C("order_type", "enum", enum=InboundType), C("status", export_only=True, doc="Export only"),
    C("warehouse", doc="Warehouse code (may be left empty if there is only one warehouse)"),
    C("supplier", doc="Supplier code"), C("reference"), C("expected_date", "date"), C("notes"),
    C("created_at", "datetime", export_only=True, doc="Export only"),
]
RECEIPT_LINE = [
    C("line_no", "int"), C("sku", required=True), C("qty_expected", "int", required=True),
    C("qty_received", "int", doc="Already received (carried over on import)"),
]
RECEIPT_COLS = RECEIPT_HEADER + RECEIPT_LINE
CLOSED_RECEIPT = {InboundStatus.RECEIVED, InboundStatus.CLOSED, InboundStatus.CANCELLED}


def _receipt_rows(db: Session, scope: str) -> Iterator[dict]:
    stmt = (select(InboundOrder).options(joinedload(InboundOrder.warehouse), joinedload(InboundOrder.supplier),
                                         joinedload(InboundOrder.lines).joinedload(InboundLine.item))
            .order_by(InboundOrder.number))
    if scope != "all":
        stmt = stmt.where(InboundOrder.status.not_in(CLOSED_RECEIPT))
    for r in db.scalars(stmt).unique():
        head = {"receipt_number": r.number, "order_type": r.order_type, "status": r.status,
                "warehouse": r.warehouse.code, "supplier": r.supplier.code if r.supplier else None,
                "reference": r.reference, "expected_date": r.expected_date, "notes": r.notes,
                "created_at": r.created_at}
        for ln in r.lines:
            yield {**head, "line_no": ln.line_no, "sku": ln.item.sku, "qty_expected": ln.qty_expected,
                   "qty_received": ln.qty_received}


def _group(rows: list[tuple[int, dict]], key: str) -> dict[str, list[tuple[int, dict]]]:
    groups: dict[str, list[tuple[int, dict]]] = {}
    for n, row in rows:
        groups.setdefault(row[key], []).append((n, row))
    return groups


def _bump_sequence(db: Session, kind: str, number: str) -> None:
    """Keep Dockyard's own numbering ahead of imported numbers like RCV000123."""
    m = re.fullmatch(re.escape(PREFIXES[kind]) + r"(\d+)", number)
    if not m:
        return
    seq = db.scalar(select(NumberSequence).where(NumberSequence.name == kind))
    if seq is None:
        db.add(NumberSequence(name=kind, next_value=int(m.group(1)) + 1))
    elif seq.next_value <= int(m.group(1)):
        seq.next_value = int(m.group(1)) + 1
    db.flush()


def _receipt_load(db: Session, rows, res: ImportResult, _user: str) -> None:
    refs = Refs(db)
    for number, lines in _group(rows, "receipt_number").items():
        n0, head = lines[0]
        if db.scalar(select(InboundOrder.id).where(InboundOrder.number == number)):
            res.skip(n0, f"receipt {number} already exists - left as it is")
            continue
        if (head.get("status") or "").upper() in CLOSED_RECEIPT:
            res.skip(n0, f"receipt {number} is {head['status']} in the file - not imported")
            continue
        try:
            wh = refs.warehouse(head.get("warehouse"))
            supplier_id = refs.supplier(head["supplier"]).id if head.get("supplier") else None
            new_lines = []
            for i, (n, row) in enumerate(sorted(lines, key=lambda x: x[1].get("line_no") or 0), start=1):
                if row["qty_expected"] <= 0:
                    raise WMSError(f"row {n}: qty_expected must be positive")
                try:
                    item = refs.item(row["sku"])
                except WMSError as e:
                    raise WMSError(f"row {n}: {e.message}") from None
                new_lines.append(InboundLine(line_no=row.get("line_no") or i, item_id=item.id,
                                             qty_expected=row["qty_expected"], qty_received=row.get("qty_received") or 0))
        except WMSError as e:
            res.error(n0, f"receipt {number}: {e.message}")
            continue
        r = InboundOrder(number=number, order_type=head.get("order_type") or InboundType.PO, warehouse_id=wh.id,
                         supplier_id=supplier_id, reference=head.get("reference"),
                         expected_date=head.get("expected_date"), notes=head.get("notes"), lines=new_lines)
        refresh_receipt_status(r)
        db.add(r)
        db.flush()
        _bump_sequence(db, "inbound", number)
        res.created += 1


# ------------------------------------------------------------------ orders (outbound)
_ORDER_PLAIN = ["customer_name", "customer_email", "customer_phone", "ship_name", "ship_address1", "ship_address2",
                "ship_city", "ship_state", "ship_postal_code", "ship_country", "ship_method"]
ORDER_HEADER = [
    C("order_number", required=True, doc="Order number (unique)"), C("external_id", doc="Order id in the source system"),
    C("channel", doc="e.g. MANUAL, SHOPIFY"), C("category", doc="e.g. STANDARD"),
    C("status", export_only=True, doc="Export only"), C("priority", "int", doc="1 (highest) to 9"),
    C("warehouse", doc="Warehouse code (may be left empty if there is only one warehouse)"),
    *[C(f) for f in _ORDER_PLAIN], C("requested_ship_date", "date"), C("notes"),
    C("created_at", "datetime", export_only=True, doc="Export only"),
]
ORDER_LINE = [
    C("line_no", "int"), C("sku", required=True), C("external_line_id"),
    C("qty_ordered", "int", required=True),
    C("qty_allocated", "int", export_only=True, doc="Export only"),
    C("qty_picked", "int", export_only=True, doc="Export only"),
    C("qty_shipped", "int", export_only=True, doc="Export only"),
]
ORDER_COLS = ORDER_HEADER + ORDER_LINE
CLOSED_ORDER = {OrderStatus.SHIPPED, OrderStatus.CANCELLED}


def _order_rows(db: Session, scope: str) -> Iterator[dict]:
    stmt = (select(OutboundOrder).options(joinedload(OutboundOrder.warehouse),
                                          joinedload(OutboundOrder.lines).joinedload(OutboundLine.item))
            .order_by(OutboundOrder.number))
    if scope != "all":
        stmt = stmt.where(OutboundOrder.status.not_in(CLOSED_ORDER))
    for o in db.scalars(stmt).unique():
        head = {"order_number": o.number, "external_id": o.external_id, "channel": o.channel, "category": o.category,
                "status": o.status, "priority": o.priority, "warehouse": o.warehouse.code,
                **{f: getattr(o, f) for f in _ORDER_PLAIN},
                "requested_ship_date": o.requested_ship_date, "notes": o.notes, "created_at": o.created_at}
        for ln in o.lines:
            yield {**head, "line_no": ln.line_no, "sku": ln.item.sku, "external_line_id": ln.external_line_id,
                   "qty_ordered": ln.qty_ordered, "qty_allocated": ln.qty_allocated, "qty_picked": ln.qty_picked,
                   "qty_shipped": ln.qty_shipped}


def _order_load(db: Session, rows, res: ImportResult, _user: str) -> None:
    refs = Refs(db)
    for number, lines in _group(rows, "order_number").items():
        n0, head = lines[0]
        if db.scalar(select(OutboundOrder.id).where(OutboundOrder.number == number)):
            res.skip(n0, f"order {number} already exists - left as it is")
            continue
        if (head.get("status") or "").upper() in CLOSED_ORDER:
            res.skip(n0, f"order {number} is {head['status']} in the file - not imported")
            continue
        try:
            wh = refs.warehouse(head.get("warehouse"))
            if head.get("priority") is not None and not 1 <= head["priority"] <= 9:
                raise WMSError("priority must be 1 to 9")
            new_lines = []
            for i, (n, row) in enumerate(sorted(lines, key=lambda x: x[1].get("line_no") or 0), start=1):
                if row["qty_ordered"] <= 0:
                    raise WMSError(f"row {n}: qty_ordered must be positive")
                try:
                    item = refs.item(row["sku"])
                except WMSError as e:
                    raise WMSError(f"row {n}: {e.message}") from None
                if not item.active:
                    raise WMSError(f"row {n}: item {item.sku} is inactive")
                new_lines.append(OutboundLine(line_no=row.get("line_no") or i, item_id=item.id,
                                              external_line_id=row.get("external_line_id"),
                                              qty_ordered=row["qty_ordered"]))
        except WMSError as e:
            res.error(n0, f"order {number}: {e.message}")
            continue
        o = OutboundOrder(number=number, warehouse_id=wh.id, status=OrderStatus.NEW,
                          external_id=head.get("external_id"), channel=head.get("channel") or "IMPORT",
                          category=head.get("category") or "STANDARD", priority=head.get("priority") or 5,
                          **{f: head.get(f) for f in _ORDER_PLAIN},
                          requested_ship_date=head.get("requested_ship_date"), notes=head.get("notes"),
                          lines=new_lines)
        db.add(o)
        db.flush()
        _bump_sequence(db, "order", number)
        res.created += 1


# ------------------------------------------------------------------ transactions (history, export only)
TRANSACTION_COLS = [
    C("created_at", "datetime"), C("txn_type"), C("sku"), C("warehouse"), C("from_location"), C("to_location"),
    C("lot_number"), C("qty", "int"), C("from_status"), C("to_status"), C("reason_code"),
    C("reference_type"), C("reference_number"), C("username"), C("notes"),
]


def _transaction_rows(db: Session, _scope: str) -> Iterator[dict]:
    whs = {w.id: w.code for w in db.scalars(select(Warehouse))}
    locs = {loc.id: loc.code for loc in db.scalars(select(Location))}
    skus = dict(db.execute(select(Item.id, Item.sku)).all())
    for t in db.scalars(select(InventoryTransaction).order_by(InventoryTransaction.id).execution_options(yield_per=1000)):
        yield {"created_at": t.created_at, "txn_type": t.txn_type, "sku": skus.get(t.item_id),
               "warehouse": whs.get(t.warehouse_id), "from_location": locs.get(t.from_location_id),
               "to_location": locs.get(t.to_location_id), "lot_number": t.lot_number or None, "qty": t.qty,
               "from_status": t.from_status, "to_status": t.to_status, "reason_code": t.reason_code,
               "reference_type": t.reference_type, "reference_number": t.reference_number,
               "username": t.username, "notes": t.notes}


# ------------------------------------------------------------------ registry (import order matters)
DATASETS: dict[str, Dataset] = {d.name: d for d in [
    Dataset("warehouses", "Warehouses", "Sites", WAREHOUSE_COLS, _warehouse_rows,
            _simple_upsert(Warehouse, "code", WAREHOUSE_COLS), key=["code"]),
    Dataset("zones", "Zones", "Areas within a warehouse", ZONE_COLS, _zone_rows, _zone_load, key=["warehouse", "code"]),
    Dataset("locations", "Locations", "Bins, shelves, docks and staging lanes", LOCATION_COLS, _location_rows,
            _location_load, key=["warehouse", "code"]),
    Dataset("suppliers", "Suppliers", "Vendors you receive from", SUPPLIER_COLS, _supplier_rows,
            _simple_upsert(Supplier, "code", SUPPLIER_COLS), key=["code"]),
    Dataset("items", "Items", "Item master", ITEM_COLS, _item_rows, _item_load, key=["sku"]),
    Dataset("inventory", "Inventory", "Stock on hand by location, lot and status", INVENTORY_COLS,
            _inventory_rows, _inventory_load, key=["warehouse", "location", "sku", "lot_number", "status"]),
    Dataset("receipts", "Receipts", "Inbound orders (PO / ASN / return), one row per line", RECEIPT_COLS,
            _receipt_rows, _receipt_load, scoped=True, key=["receipt_number", "line_no"]),
    Dataset("orders", "Orders", "Outbound orders, one row per line", ORDER_COLS, _order_rows, _order_load,
            scoped=True, key=["order_number", "line_no"]),
    Dataset("transactions", "Inventory transactions", "Audit trail of every stock movement (export only)",
            TRANSACTION_COLS, _transaction_rows, None),
]}


def get_dataset(name: str) -> Dataset:
    ds = DATASETS.get(name)
    if ds is None:
        raise WMSError(f"Unknown dataset '{name}'. Choose from: {', '.join(DATASETS)}", 404)
    return ds


# ------------------------------------------------------------------ export
def counts(db: Session, scope: str = "open") -> dict[str, int]:
    out = {}
    for ds in DATASETS.values():
        if ds.name == "transactions":
            out[ds.name] = db.query(InventoryTransaction).count()
        else:
            out[ds.name] = sum(1 for _ in ds.rows(db, scope))
    return out


def to_csv(ds: Dataset, rows: Iterable[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([c.name for c in ds.columns])
    for r in rows:
        w.writerow([to_text(r.get(c.name)) for c in ds.columns])
    return buf.getvalue()


def csv_bytes(db: Session, name: str, scope: str) -> bytes:
    ds = get_dataset(name)
    return ("\ufeff" + to_csv(ds, ds.rows(db, scope))).encode("utf-8")  # BOM so Excel opens it as UTF-8


def readme(scope: str, exported_at: str, n: dict[str, int]) -> str:
    lines = [
        "Dockyard WMS data export",
        "========================",
        f"Exported: {exported_at} (UTC)",
        f"Orders and receipts: {'all' if scope == 'all' else 'open only (not shipped / received / closed / cancelled)'}",
        "",
        "Every file is a plain table keyed by business codes (warehouse, location, SKU, order number),",
        "not by Dockyard's internal ids. CSV files are UTF-8, comma-separated, with a header row.",
        "Dates are YYYY-MM-DD, date-times ISO 8601 in UTC, true/false for yes/no, empty for no value.",
        "data.json has the same rows as the CSV files, grouped by dataset.",
        "",
        "Suggested load order: warehouses, zones, locations, suppliers, items, inventory, receipts, orders.",
        "",
    ]
    for ds in DATASETS.values():
        lines += [f"{ds.filename} - {ds.title}: {ds.doc} ({n.get(ds.name, 0)} rows)"]
        for c in ds.columns:
            extra = " [required]" if c.required else ""
            doc = c.doc or (f"one of {', '.join(c.enum)}" if c.enum else "")
            lines.append(f"    {c.name:<22} {c.kind:<9}{extra} {doc}".rstrip())
        lines.append("")
    return "\r\n".join(lines)


def zip_bytes(db: Session, scope: str) -> bytes:
    exported_at = to_text(utcnow())
    data: dict[str, list[dict]] = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ds in DATASETS.values():
            rows = list(ds.rows(db, scope))
            data[ds.name] = [{c.name: to_json(r.get(c.name)) for c in ds.columns} for r in rows]
            z.writestr(ds.filename, "\ufeff" + to_csv(ds, rows))
        n = {k: len(v) for k, v in data.items()}
        manifest = {"source": "Dockyard WMS", "format_version": FORMAT_VERSION, "exported_at": exported_at,
                    "scope": scope, "row_counts": n,
                    "columns": {ds.name: [c.name for c in ds.columns] for ds in DATASETS.values()}}
        z.writestr("data.json", json.dumps({"manifest": manifest, **data}, indent=1, ensure_ascii=False))
        z.writestr("README.txt", readme(scope, exported_at, n))
    return buf.getvalue()


# ------------------------------------------------------------------ import
def _read_csv(ds: Dataset, text: str, res: ImportResult) -> list[tuple[int, dict]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    reader.fieldnames = headers
    known = {c.name: c for c in ds.columns if not c.export_only}
    missing = [c.name for c in known.values() if c.required and c.name not in headers]
    if missing:
        raise WMSError(f"{ds.filename}: missing column(s) {', '.join(missing)}")
    ignored = [h for h in headers if h and h not in known and h not in {c.name for c in ds.columns}]
    if ignored:
        res.notes.append(f"{ds.filename}: ignored unknown column(s) {', '.join(ignored)}")
    rows: list[tuple[int, dict]] = []
    for n, raw in enumerate(reader, start=2):
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue
        res.rows += 1
        try:
            row = {name: parse(col, raw.get(name)) for name, col in known.items()}
            # keep the source status so closed orders / receipts can be skipped
            if "status" in headers and "status" not in row:
                row["status"] = (raw.get("status") or "").strip() or None
        except WMSError as e:
            res.error(n, e.message)
            continue
        gaps = _missing(list(known.values()), row)
        if gaps:
            res.error(n, f"missing {', '.join(gaps)}")
            continue
        rows.append((n, row))
    return rows


def import_files(db: Session, files: dict[str, str], username: str) -> list[ImportResult]:
    """files: dataset name -> CSV text. Loaded in dependency order."""
    results = []
    for name, ds in DATASETS.items():
        if name not in files:
            continue
        res = ImportResult(name)
        results.append(res)
        if ds.load is None:
            res.notes.append(f"{ds.filename} is export only - not imported")
            continue
        try:
            rows = _read_csv(ds, files[name], res)
        except WMSError as e:
            res.errors.append(e.message)
            continue
        ds.load(db, rows, res, username)
        db.flush()
    return results


def files_from_upload(filename: str, content: bytes, dataset: str | None) -> dict[str, str]:
    """A single CSV (dataset from the parameter or the file name) or a zip of CSVs named like the export."""
    if zipfile.is_zipfile(io.BytesIO(content)):
        out = {}
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            for info in z.infolist():
                base = info.filename.rsplit("/", 1)[-1].lower()
                if base.endswith(".csv") and base[:-4] in DATASETS:
                    out[base[:-4]] = z.read(info).decode("utf-8-sig")
        if not out:
            raise WMSError(f"The zip has no CSV named like an export file ({', '.join(d.filename for d in DATASETS.values())})", 422)
        return out
    name = dataset or filename.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    if name not in DATASETS:
        raise WMSError(f"Cannot tell which data '{filename}' holds - name it like the export "
                       f"({', '.join(d.filename for d in DATASETS.values())}) or choose the dataset", 422)
    try:
        return {name: content.decode("utf-8-sig")}
    except UnicodeDecodeError:
        raise WMSError(f"{filename} is not UTF-8 text - save it as 'CSV UTF-8'", 422) from None

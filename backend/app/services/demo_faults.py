"""Demo tools: send one order to the SOFTBOT Platform with a mistake in it, then the corrected message.

For the order tracker's "Bad order from the WMS" demo (WMS_DEMO_TOOLS=true): arm(order) before the order is released;
when its hand-over message is queued, it gets one mistake (FAULTS: line 1 without its SKU, its task without a quantity,
the quantity or task id as text, OccurredAt not ISO 8601) - the SOFTBOT's schema check refuses it: the SBP
answers 400, the run faults with the order number as its correlation id, and Dockyard marks the message FAILED with
the SBP's answer). The good message is kept, and fix(order) puts it back on the same message and sends it again.
Nothing is stored in the database: a restart forgets armed orders and kept messages.
"""
from __future__ import annotations

import json
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import MessageStatus, OutboundMessage, utcnow

_lock = threading.Lock()
_armed: dict[str, str] = {}          # order number -> fault (one of FAULTS)
_kept: dict[str, dict] = {}          # order number -> {message_id, good, bad, problem}
_wms_down = {"on": False}            # "WMS can't take updates": the confirmations API answers 503
HAND_OVER = ("order.released", "wave.released")


def set_wms_down(on: bool) -> None:
    _wms_down["on"] = bool(on)


def wms_down() -> bool:
    return settings.demo_tools and _wms_down["on"]


def arm(order_number: str, fault: str = "missing_sku") -> None:
    with _lock:
        _armed[order_number] = fault


FAULTS = ("missing_sku", "missing_quantity", "quantity_as_text", "task_id_as_text", "bad_date")


def _damage(body: dict, fault: str) -> tuple[str, dict] | None:
    """Puts one mistake in the hand-over message. Returns (what is wrong, where to point in the two messages):
    mark = {bad: key, good: key, after: key or None (search from this key on), bad_note, good_note}."""
    lines = body.get("Lines") if isinstance(body, dict) else None
    if not isinstance(lines, list) or not lines or not isinstance(lines[0], dict):
        return None
    line = lines[0]
    n = line.get("LineNumber", 1)
    task = (line.get("Tasks") or [None])[0]
    if fault == "missing_sku":
        key = next((k for k in line if k.lower() == "sku"), None)
        if key is None:
            return None
        sku = line.pop(key)
        return (f"Line {n} was sent without its SKU ({sku}): \"{key}\" is required",
                {"bad": "LineNumber", "good": key, "after": None, "bad_note": f"line {n}: no Sku", "good_note": "Sku restored"})
    if not isinstance(task, dict):
        return None
    if fault == "missing_quantity" and "Quantity" in task:
        q = task.pop("Quantity")
        return (f"Line {n}'s task was sent without its quantity ({q}): \"Quantity\" is required",
                {"bad": "TaskId", "good": "Quantity", "after": "Tasks", "bad_note": "task: no Quantity", "good_note": "Quantity restored"})
    if fault == "quantity_as_text" and isinstance(task.get("Quantity"), (int, float)):
        q = task["Quantity"]
        task["Quantity"] = f"{q:g} each"
        return (f"Line {n}'s task quantity was sent as text (\"{q:g} each\") instead of a number ({q:g})",
                {"bad": "Quantity", "good": "Quantity", "after": "Tasks", "bad_note": "text, not a number", "good_note": "a number again"})
    if fault == "task_id_as_text" and isinstance(task.get("TaskId"), int):
        t = task["TaskId"]
        task["TaskId"] = f"T-{t}"
        return (f"Line {n}'s task id was sent as text (\"T-{t}\") instead of a number ({t})",
                {"bad": "TaskId", "good": "TaskId", "after": "Tasks", "bad_note": "text, not a number", "good_note": "a number again"})
    if fault == "bad_date" and isinstance(body.get("OccurredAt"), str):
        good = body["OccurredAt"]
        body["OccurredAt"] = "12/31/2026 7:00 PM"
        return (f"\"OccurredAt\" was sent as a local date (\"12/31/2026 7:00 PM\") instead of an ISO 8601 timestamp ({good})",
                {"bad": "OccurredAt", "good": "OccurredAt", "after": None, "bad_note": "not ISO 8601", "good_note": "ISO 8601 again"})
    return None


def apply(msg: OutboundMessage) -> None:
    """Called when a message is queued: damages the hand-over message of an armed order."""
    if not settings.demo_tools or msg.event not in HAND_OVER or not msg.reference:
        return
    with _lock:
        fault = _armed.get(msg.reference)
    if not fault:
        return
    body = json.loads(msg.payload)
    done = _damage(body, fault)
    if done is None:
        return
    problem, mark = done
    with _lock:
        _armed.pop(msg.reference, None)
        _kept[msg.reference] = {"message_id": msg.id, "good": msg.payload, "bad": json.dumps(body), "problem": problem,
                                "fault": fault, "mark": mark}
    msg.payload = json.dumps(body)


def info(db: Session, order_number: str) -> dict | None:
    with _lock:
        k = _kept.get(order_number)
    if not k:
        return None
    msg = db.get(OutboundMessage, k["message_id"])
    return {"order": order_number, "message_id": k["message_id"], "problem": k["problem"],
            "fault": k.get("fault", "missing_sku"), "mark": k.get("mark"),
            "bad": json.loads(k["bad"]), "corrected": json.loads(k["good"]),
            "status": msg.status if msg else None, "response_code": msg.response_code if msg else None,
            "response_body": msg.response_body if msg else None}


def fix(db: Session, order_number: str) -> dict | None:
    """Put the good message back on the order's hand-over message and send it again (same delivery id)."""
    out = info(db, order_number)
    if out is None:
        return None
    msg = db.get(OutboundMessage, out["message_id"])
    if msg is None:
        return None
    msg.payload = json.dumps(out["corrected"])
    msg.status = MessageStatus.PENDING
    msg.attempts = 0
    msg.next_attempt_at = utcnow()
    msg.last_error = None
    out["status"] = msg.status
    return out


# --------------------------------------------------------------------------- demo restock
def restock(db: Session, warehouse_id: int, minimum: int = 10, top_up_to: int = 40, username: str = "demo") -> dict:
    """Demo orders are never shipped, so their picked stock stays reserved in staging and pickable stock runs out
    after a few demos (waves then stay NEW: nothing can be allocated). Top up every active item whose pickable
    available quantity is below `minimum` to `top_up_to`, with a DEMO_RESTOCK adjustment at the item's default
    location when it is pickable, else a pickable location already holding it, else the first pickable bin."""
    from sqlalchemy import func, select, true

    from ..models import InventoryBalance, InventoryStatus, Item, Location, LocationType
    from . import inventory

    pickable = (Location.warehouse_id == warehouse_id, Location.pickable == true(), Location.active == true(),
                Location.location_type.notin_([LocationType.DOCK, LocationType.STAGING]))
    avail = dict(db.execute(
        select(InventoryBalance.item_id, func.sum(InventoryBalance.qty_on_hand - InventoryBalance.qty_allocated))
        .join(Location, Location.id == InventoryBalance.location_id)
        .where(InventoryBalance.status == InventoryStatus.AVAILABLE, *pickable)
        .group_by(InventoryBalance.item_id)).all())
    first_bin = db.scalar(select(Location).where(*pickable).order_by(Location.pick_sequence, Location.code).limit(1))
    done = []
    for item in db.scalars(select(Item).where(Item.active == true()).order_by(Item.sku)):
        have = int(avail.get(item.id) or 0)
        if have >= minimum:
            continue
        loc = db.get(Location, item.default_location_id) if item.default_location_id else None
        if loc is None or not (loc.warehouse_id == warehouse_id and loc.pickable and loc.active
                               and loc.location_type not in (LocationType.DOCK, LocationType.STAGING)):
            loc = db.scalar(select(Location).join(InventoryBalance, InventoryBalance.location_id == Location.id)
                            .where(InventoryBalance.item_id == item.id, *pickable)
                            .order_by(Location.pick_sequence, Location.code).limit(1)) or first_bin
        if loc is None:
            continue
        qty = top_up_to - have
        inventory.adjust(db, item_id=item.id, location_id=loc.id, qty_delta=qty, reason_code="DEMO_RESTOCK",
                         username=username, lot="DEMO" if item.lot_tracked else "",
                         notes="Demo restock: demo orders keep their picked stock reserved")
        done.append({"sku": item.sku, "qty": qty, "location": loc.code})
    return {"restocked": done, "items": len(done)}


# --------------------------------------------------------------------------- credentials-expired demo (WMS side)
_CONFIRMING = {"hash": None}   # hash of the API key that last sent task confirmations (in memory)


def note_confirming_key(key: str | None) -> None:
    if key and settings.demo_tools:
        from ..security import hash_api_key
        _CONFIRMING["hash"] = hash_api_key(key)


def softbot_key(db: Session, caller_hash: str | None, pausing: bool):
    """The API key the SOFTBOTs use: the one that last confirmed tasks; else (e.g. after a restart) the most recently
    used active key that is not the caller's. When resuming, a paused key is preferred."""
    from ..models import ApiKey
    keys = [k for k in db.scalars(select(ApiKey).where(ApiKey.active == True)).all() if k.key_hash != caller_hash]  # noqa: E712
    if not pausing:
        paused = [k for k in keys if k.paused]
        if paused:
            return next((k for k in paused if k.key_hash == _CONFIRMING["hash"]), paused[0])
    hit = next((k for k in keys if k.key_hash == _CONFIRMING["hash"]), None)
    if hit:
        return hit
    used = sorted((k for k in keys if k.last_used_at), key=lambda k: k.last_used_at, reverse=True)
    return used[0] if used else None

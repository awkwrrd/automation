"""Exceptions reported by the picking system (e.g. KFX did not take an order): shown on the order / receipt
until someone re-sends it, the picking system confirms work for it, or a supervisor clears it."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import InboundLine, InboundOrder, OutboundOrder, Task, utcnow


def find(db: Session, reference: str, task_type: str | None):
    """The order or receipt a picking-system reference means. Receipts may be sent as '<receipt>-<task id>'."""
    ref = reference.strip()
    kind = (task_type or "").upper()
    if kind != "PUTAWAY":
        o = db.scalar(select(OutboundOrder).where(OutboundOrder.number == ref))
        if o is not None:
            return "order", o
    if kind != "PICK":
        for number in dict.fromkeys([ref, re.sub(r"-\d+$", "", ref)]):
            r = db.scalar(select(InboundOrder).where(InboundOrder.number == number))
            if r is not None:
                return "receipt", r
    return None, None


def record(db: Session, target, system: str, reason: str) -> None:
    target.exception = f"{system or 'Picking system'} did not take it: {reason or 'no reason given'}"[:1000]
    target.exception_at = utcnow()


def clear(target) -> None:
    if target is not None and target.exception:
        target.exception = None
        target.exception_at = None


def clear_for_reference(db: Session, reference: str | None) -> None:
    if reference:
        for kind in ("PICK", "PUTAWAY"):
            clear(find(db, reference, kind)[1])


def clear_for_task(db: Session, task: Task) -> None:
    if task.order_id:
        clear(db.get(OutboundOrder, task.order_id))
    if task.inbound_line_id:
        line = db.get(InboundLine, task.inbound_line_id)
        if line is not None:
            clear(db.get(InboundOrder, line.inbound_id))

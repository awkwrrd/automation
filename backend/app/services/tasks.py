from sqlalchemy.orm import Session

from ..errors import WMSError
from ..models import InboundLine, InboundOrder, Location, Task, TaskStatus, TaskType, TxnType, utcnow
from . import integrations, inventory, outbound


def complete(db: Session, task: Task, qty: int | None, username: str, to_location_id: int | None = None,
             close: bool = False) -> None:
    if task.status not in (TaskStatus.OPEN, TaskStatus.IN_PROGRESS):
        raise WMSError(f"Task is {task.status}")
    remaining = task.qty - task.qty_done
    qty = remaining if qty is None else qty
    if close and task.task_type == TaskType.PUTAWAY:
        _close_putaway(db, task, qty, username, to_location_id)
        return

    if task.task_type == TaskType.PICK:
        outbound.complete_pick(db, task, qty, username, to_location_id)
        return

    # putaway / move / replenish are all location-to-location moves
    dest_id = to_location_id or task.to_location_id
    if dest_id is None:
        raise WMSError("Choose a destination location")
    dest = db.get(Location, dest_id)
    if dest is None or dest.warehouse_id != task.warehouse_id:
        raise WMSError("Invalid destination location")
    if qty <= 0 or qty > remaining:
        raise WMSError(f"Quantity must be between 1 and {remaining}")
    txn = {TaskType.PUTAWAY: TxnType.PUTAWAY}.get(TaskType(task.task_type), TxnType.MOVE)
    inventory.move(
        db, item_id=task.item_id, from_location_id=task.from_location_id, to_location_id=dest.id,
        qty=qty, username=username, lot=task.lot_number, txn_type=txn,
        reference_type="TASK", reference_number=task.reference_number or str(task.id),
    )
    task.qty_done += qty
    task.to_location_id = dest.id
    if task.qty_done >= task.qty:
        task.status = TaskStatus.COMPLETE
        task.completed_at = utcnow()
        task.completed_by = username
    else:
        task.status = TaskStatus.IN_PROGRESS


def _flag_receipt(db: Session, task: Task, note: str) -> None:
    line = db.get(InboundLine, task.inbound_line_id) if task.inbound_line_id else None
    receipt = db.get(InboundOrder, line.inbound_id) if line else None
    if receipt is None:
        return
    receipt.putaway_issue = ((receipt.putaway_issue + "; ") if receipt.putaway_issue else "") + note
    receipt.putaway_issue = receipt.putaway_issue[-2000:]
    receipt.putaway_issue_at = utcnow()


def _close_putaway(db: Session, task: Task, qty: int, username: str, to_location_id: int | None) -> None:
    """The automation is done with this put-away task, whatever it put away.
    Less than sent: what it put away moves, the rest stays where it was (the dock); the task closes and the receipt is
    flagged. More than sent: everything on the task moves and the extra units are added at the destination with a
    reason-coded adjustment; the receipt is flagged. Nothing: the task is cancelled and the receipt flagged."""
    if qty < 0:
        raise WMSError("Quantity cannot be negative")
    remaining = task.qty - task.qty_done
    moved, extra = min(qty, remaining), max(0, qty - remaining)
    sku = task.item.sku if task.item else f"item {task.item_id}"
    dest = None
    if moved or extra:
        dest = db.get(Location, to_location_id or task.to_location_id) if (to_location_id or task.to_location_id) else None
        if dest is None or dest.warehouse_id != task.warehouse_id:
            raise WMSError("Choose a destination location")
    ref = task.reference_number or str(task.id)
    if moved:
        inventory.move(db, item_id=task.item_id, from_location_id=task.from_location_id, to_location_id=dest.id,
                       qty=moved, username=username, lot=task.lot_number, txn_type=TxnType.PUTAWAY,
                       reference_type="TASK", reference_number=ref)
        task.qty_done += moved
        task.to_location_id = dest.id
    if extra:
        inventory.adjust(db, item_id=task.item_id, location_id=dest.id, qty_delta=extra, reason_code="PUTAWAY_OVER",
                         username=username, lot=task.lot_number, reference_type="TASK", reference_number=ref,
                         notes=f"Put away {extra} more than sent on task {task.id}")
    task.status = TaskStatus.COMPLETE if moved else TaskStatus.CANCELLED
    task.completed_at = utcnow()
    task.completed_by = username
    left = remaining - moved
    if left:
        dock = db.get(Location, task.from_location_id) if task.from_location_id else None
        _flag_receipt(db, task, f"Put away {moved} of {remaining} {sku} (task {task.id}): {left} left at "
                                f"{dock.code if dock else 'the dock'}")
    if extra:
        _flag_receipt(db, task, f"Put away {extra} more {sku} than sent (task {task.id}): added to stock at {dest.code}")


def cancel(db: Session, task: Task, username: str) -> None:
    if task.status not in (TaskStatus.OPEN, TaskStatus.IN_PROGRESS):
        raise WMSError(f"Task is {task.status}")
    if task.task_type == TaskType.PICK:
        # cancelling a pick == confirming zero picked: releases the reservation
        outbound.complete_pick(db, task, 0, username)
        task.status = TaskStatus.CANCELLED
    else:
        task.status = TaskStatus.CANCELLED
        task.completed_at = utcnow()
        task.completed_by = username
    integrations.emit_tasks_cancelled(db, [task], f"Task {task.id} cancelled by {username}")

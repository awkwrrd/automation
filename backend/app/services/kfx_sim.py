"""Stand-in for KFX finishing orders (demo / test setups only, WMS_DEMO_TOOLS=true).

The mock picking system (tools/mock_picking) answers the SOFTBOTs like KFX but never finishes anything; in a demo
someone had to send KFX's "order updated" notifications from Postman. This module sends them instead, to the same
SOFTBOT Platform endpoints KFX would call:

  goods-out  POST <SBP>/kfx/goods-out-order   one "Goods-Out Order Updated" per order: every open pick task Dockyard
                                              handed over becomes a line (Id = task id, which the SOFTBOTs turn back
                                              into the task confirmation), status COMPLETED (5) or SHORTED (9);
                                              an order named in "cancel" comes back CANCELLED (8), nothing picked
  goods-in   POST <SBP>/kfx/goods-in-order    one "Goods-In Order Updated" per put-away task (the SOFTBOTs number a
                                              goods-in order <receipt>-<task id>), status Closed (6). Outcomes per
                                              task ("outcomes"): short (fewer put away), cancel (Cancelled 9, nothing
                                              put away), over (2 more than sent, a top-off), steps (first a "Goods-In
                                              Line Partially Updated" on /kfx/goods-in-line/partial with about half,
                                              the final update STEP_SECONDS later)

"repeat" (order numbers / receipt numbers): KFX sends that update a second time, REPEAT_SECONDS after the first,
byte for byte the same (same TransactionId) - as KFX does when the SOFTBOT Platform's 200 got lost on the way back.
The second copy goes out even though Dockyard has closed the task by then: that is the point (the WMS must not book
it twice). Duplicate-update demo.

Where to: MOCK_KFX_SBP_URL if set, else the address (scheme + host) of the integration endpoint the task was handed
over to, with that endpoint's own sign-in (Bearer / Basic / header): the SOFTBOT Platform takes the same sign-in on
all its HTTP endpoints. Paths: MOCK_KFX_GOODS_OUT_PATH, MOCK_KFX_GOODS_IN_PATH.

"Held by KFX" = a pick / put-away task Dockyard handed over (dispatch_endpoint_id set) that is still OPEN or
IN_PROGRESS, whose order / receipt is not marked "did not take it". finish() schedules them: now, or after a random
delay (the background thread sends them when due). Nothing is stored in the database: a restart forgets the schedule.
"""
from __future__ import annotations

import base64
import json
import logging
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import AuthType, InboundLine, InboundOrder, IntegrationEndpoint, Item, OutboundOrder, Task, TaskStatus, TaskType

log = logging.getLogger("wms.kfx_sim")

OPEN = (TaskStatus.OPEN, TaskStatus.IN_PROGRESS)
RESEND_AFTER = 120  # seconds: a finished-but-still-open order is not sent again within this time by "finish all"
STEP_SECONDS = 8    # "steps": time between KFX's partial put-away update and its final one
REPEAT_SECONDS = 12  # "repeat": time between KFX's update and its duplicate
OUTCOMES = {"order": {"", "cancel", "short"}, "receipt": {"", "short", "cancel", "over", "steps"}}


@dataclass
class Job:
    kind: str            # "order" | "receipt"
    ref: str             # order number, or <receipt>-<task id>
    due: float
    short_percent: int
    cancel: bool = False
    outcome: str = ""        # see OUTCOMES; "" = normal (short_percent still applies)
    partial_done: bool = False
    not_taken: bool = False  # finish it even though Dockyard has it marked "did not take it"
    repeat: bool = False     # send the final update twice (see "repeat" above)
    repeat_body: tuple[int, str, dict] | None = None   # (endpoint id, path, body) of the update to send again
    state: str = "pending"   # pending | sending | sent | failed
    sent_at: float | None = None
    error: str = ""


@dataclass
class _State:
    jobs: dict[tuple[str, str], Job] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


STATE = _State()


# --------------------------------------------------------------------------- what KFX holds
def _held_picks(db: Session, not_taken: bool = False) -> dict[str, list[Task]]:
    """Open handed-over pick tasks by order number. not_taken=True also includes orders marked "did not take it"
    (e.g. re-sent from the SBP after an outage: KFX has them now, but Dockyard was not told)."""
    q = (select(Task, OutboundOrder).join(OutboundOrder, OutboundOrder.id == Task.order_id)
         .where(Task.task_type == TaskType.PICK, Task.status.in_(OPEN), Task.dispatch_endpoint_id.is_not(None)))
    if not not_taken:
        q = q.where(OutboundOrder.exception.is_(None))
    rows = db.execute(q.order_by(Task.id)).all()
    out: dict[str, list[Task]] = {}
    for task, order in rows:
        out.setdefault(order.number, []).append(task)
    return out


def _held_putaways(db: Session, not_taken: bool = False) -> dict[str, Task]:
    q = (select(Task, InboundOrder).join(InboundLine, InboundLine.id == Task.inbound_line_id)
         .join(InboundOrder, InboundOrder.id == InboundLine.inbound_id)
         .where(Task.task_type == TaskType.PUTAWAY, Task.status.in_(OPEN), Task.dispatch_endpoint_id.is_not(None)))
    if not not_taken:
        q = q.where(InboundOrder.exception.is_(None))
    rows = db.execute(q.order_by(Task.id)).all()
    return {f"{receipt.number}-{task.id}": task for task, receipt in rows}


def held(db: Session, not_taken: bool = False) -> dict:
    return {"orders": sorted(_held_picks(db, not_taken)), "receipts": sorted(_held_putaways(db, not_taken))}


# --------------------------------------------------------------------------- KFX's messages
def _unit(item: Item | None) -> str:
    u = (item.unit_type if item and item.unit_type else "EACH").replace("_", " ").title()
    return u


def _short(qty: int, short_percent: int) -> int:
    if qty > 0 and short_percent > 0 and random.random() * 100 < short_percent:
        return max(0, qty - max(1, qty // 3))
    return qty


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def goods_out_message(number: str, tasks: list[Task], short_percent: int, cancel: bool = False, outcome: str = "") -> dict:
    cancel = cancel or outcome == "cancel"
    lines = []
    for t in tasks:
        qty = t.qty - (t.qty_done or 0)
        actual = 0 if cancel else _short(qty, 100 if outcome == "short" else short_percent)
        lines.append({"Id": str(t.id), "Sku": t.item.sku if t.item else "", "UnitType": _unit(t.item),
                      "Quantity": qty, "ActualQuantity": actual, "Status": 8 if cancel else 5 if actual >= qty else 9})
    return {"TransactionId": str(uuid.uuid4()), "OrderNumber": number, "Status": 8 if cancel else 5, "Timestamp": _now(),
            "UpdatedBy": "Mock KFX", "TotalLines": len(lines), "Lines": lines}


def goods_in_message(ref: str, task: Task, short_percent: int, outcome: str = "") -> dict:
    qty = task.qty - (task.qty_done or 0)
    line = {"Id": str(task.id), "Sku": task.item.sku if task.item else "", "UnitType": _unit(task.item), "Quantity": qty}
    status = 6
    if outcome == "cancel":
        status, line["ActualQuantity"] = 9, 0
    elif outcome == "over":
        line.update(ActualQuantity=qty + 2, AllowableOverQuantity=2, TopOff=True)
    else:
        line["ActualQuantity"] = _short(qty, 100 if outcome == "short" else 0 if outcome == "steps" else short_percent)
    return {"TransactionId": str(uuid.uuid4()), "OrderNumber": ref, "Status": status, "Timestamp": _now(),
            "UpdatedBy": "Mock KFX", "ContainerBarcode": f"TOTE-{task.id}", "Lines": [line]}


def goods_in_partial_message(ref: str, task: Task) -> dict:
    qty = task.qty - (task.qty_done or 0)
    return {"TransactionId": str(uuid.uuid4()), "OrderNumber": ref, "Id": str(task.id),
            "Sku": task.item.sku if task.item else "", "UnitType": _unit(task.item), "Quantity": qty,
            "ActualQuantity": max(1, qty // 2) if qty > 1 else qty, "ContainerBarcode": f"TOTE-{task.id}",
            "Timestamp": _now(), "UpdatedBy": "Mock KFX"}


# --------------------------------------------------------------------------- sending
def _target(ep: IntegrationEndpoint | None, path: str) -> tuple[str, dict[str, str]]:
    base = settings.mock_kfx_sbp_url
    if not base:
        if ep is None:
            raise RuntimeError("the task's integration endpoint no longer exists; set MOCK_KFX_SBP_URL")
        u = urlsplit(ep.url)
        base = f"{u.scheme}://{u.netloc}"
    headers = {"Content-Type": "application/json", "User-Agent": "DockyardMockKFX/1.0"}
    if ep is not None:
        if ep.auth_type == AuthType.BEARER and ep.auth_value:
            headers["Authorization"] = f"Bearer {ep.auth_value}"
        elif ep.auth_type == AuthType.BASIC and ep.auth_value:
            headers["Authorization"] = "Basic " + base64.b64encode(ep.auth_value.encode()).decode()
        elif ep.auth_type == AuthType.HEADER and ep.auth_value:
            headers[ep.auth_header or "X-API-Key"] = ep.auth_value
        if ep.extra_headers:
            try:
                headers.update({str(k): str(v) for k, v in json.loads(ep.extra_headers).items()})
            except (ValueError, AttributeError):
                pass
    return base.rstrip("/") + path, headers


def _post(client: httpx.Client, db: Session, endpoint_id: int, path: str, body: dict) -> None:
    url, headers = _target(db.get(IntegrationEndpoint, endpoint_id), path)
    r = client.post(url, content=json.dumps(body), headers=headers)
    if r.status_code >= 300:
        raise RuntimeError(f"the SOFTBOT Platform answered {r.status_code} on {path}: {r.text[:200]}")


def send(job: Job, db: Session, client: httpx.Client) -> None:
    """Send KFX's update for one order / receipt task, if Dockyard still has it open."""
    if job.repeat_body is not None:   # the duplicate: same message again, whatever Dockyard did with the first
        _post(client, db, *job.repeat_body)
        return
    if job.kind == "order":
        tasks = _held_picks(db, job.not_taken).get(job.ref)
        if not tasks:
            raise RuntimeError("nothing open any more for this order")
        args = (tasks[0].dispatch_endpoint_id, settings.mock_kfx_goods_out_path,
                goods_out_message(job.ref, tasks, job.short_percent, job.cancel, job.outcome))
        _post(client, db, *args)
        if job.repeat:
            job.repeat_body = args
    else:
        task = _held_putaways(db, job.not_taken).get(job.ref)
        if task is None:
            raise RuntimeError("nothing open any more for this receipt task")
        if job.outcome == "steps" and not job.partial_done:
            _post(client, db, task.dispatch_endpoint_id, settings.mock_kfx_goods_in_partial_path,
                  goods_in_partial_message(job.ref, task))
            return
        args = (task.dispatch_endpoint_id, settings.mock_kfx_goods_in_path,
                goods_in_message(job.ref, task, job.short_percent, job.outcome))
        _post(client, db, *args)
        if job.repeat:
            job.repeat_body = args


def finish(db: Session, orders: list[str] | None, receipts: list[str] | None, delay_min: float, delay_max: float,
           short_percent: int, client: httpx.Client | None = None, cancel: list[str] | None = None,
           outcomes: dict[str, str] | None = None, include_not_taken: bool = False,
           repeat: list[str] | None = None) -> dict:
    """Schedule KFX's updates. Both None = everything KFX holds; name either list = only those. delay 0 = send now.
    Orders named in cancel come back cancelled by KFX instead of picked."""
    cancel_set = set(cancel or [])
    repeat_set = set(repeat or [])
    outcomes = dict(outcomes or {})
    if orders is None and receipts is None:
        include_not_taken = False   # "everything KFX holds" never includes orders KFX did not take
    h = held(db, include_not_taken)
    if orders is not None or receipts is not None:
        orders, receipts = orders or [], receipts or []
    want_o = h["orders"] if orders is None else [o for o in orders if o in h["orders"]]
    # a receipt number stands for all of its held tasks (<receipt>-<task>)
    if receipts is None:
        want_r = h["receipts"]
    else:
        want_r = [r for r in h["receipts"] if r in receipts or r.rsplit("-", 1)[0] in receipts]
    now = time.time()
    jobs = []
    with STATE.lock:
        for kind, refs in (("order", want_o), ("receipt", want_r)):
            for ref in refs:
                old = STATE.jobs.get((kind, ref))
                if old and (old.state in ("pending", "sending") or (old.state == "sent" and now - (old.sent_at or 0) < RESEND_AFTER)):
                    continue
                lo, hi = sorted((max(0.0, delay_min), max(0.0, delay_max)))
                outcome = outcomes.get(ref, "")
                if outcome not in OUTCOMES[kind]:
                    outcome = ""
                job = Job(kind, ref, now + random.uniform(lo, hi), max(0, min(100, short_percent)),
                          cancel=kind == "order" and ref in cancel_set, outcome=outcome, not_taken=include_not_taken,
                          repeat=ref in repeat_set or (kind == "receipt" and ref.rsplit("-", 1)[0] in repeat_set))
                if delay_max <= 0:
                    job.state = "sending"   # sent below, by this request: the background worker must not take it too
                STATE.jobs[(kind, ref)] = job
                jobs.append(job)
    sent = failed = 0
    if delay_max <= 0 and jobs:
        own = client is None
        client = client or httpx.Client(timeout=15)
        try:
            for job in jobs:
                _run(job, db, client)
                sent += job.state == "sent" or job.partial_done or (job.repeat_body is not None and job.state != "failed")
                failed += job.state == "failed"
        finally:
            if own:
                client.close()
    return {"scheduled": len(jobs), "sent": sent, "failed": failed,
            "orders": [j.ref for j in jobs if j.kind == "order"], "receipts": [j.ref for j in jobs if j.kind == "receipt"],
            "cancelled": [j.ref for j in jobs if j.cancel or j.outcome == "cancel"],
            "outcomes": {j.ref: j.outcome for j in jobs if j.outcome},
            "repeated": [j.ref for j in jobs if j.repeat],
            "errors": [f"{j.ref}: {j.error}" for j in jobs if j.state == "failed"]}


def _run(job: Job, db: Session, client: httpx.Client) -> None:
    try:
        first_step = job.outcome == "steps" and not job.partial_done
        first_copy = job.repeat and job.repeat_body is None
        send(job, db, client)
        if first_step:   # partial update sent: the final one follows later (background worker)
            with STATE.lock:
                job.partial_done, job.state, job.due, job.error = True, "pending", time.time() + STEP_SECONDS, ""
            return
        if first_copy and job.repeat_body is not None:   # KFX "did not hear the 200": the duplicate follows later
            with STATE.lock:
                job.state, job.due, job.error = "pending", time.time() + REPEAT_SECONDS, ""
            return
        job.state, job.sent_at, job.error = "sent", time.time(), ""
    except Exception as e:  # noqa: BLE001 - reported in the status, never raised to the caller
        job.state, job.error = "failed", str(e)[:300]
        log.warning("mock KFX could not finish %s %s: %s", job.kind, job.ref, job.error)


def run_due(client: httpx.Client, session_factory=SessionLocal) -> int:
    now = time.time()
    with STATE.lock:
        due = [j for j in STATE.jobs.values() if j.state == "pending" and j.due <= now]
    if not due:
        return 0
    with session_factory() as db:
        for job in due:
            _run(job, db, client)
    return len(due)


def status() -> dict:
    with STATE.lock:
        jobs = list(STATE.jobs.values())
    failed = [j for j in jobs if j.state == "failed"]
    return {"pending": sum(j.state in ("pending", "sending") for j in jobs), "sent": sum(j.state == "sent" for j in jobs),
            "failed": len(failed), "last_error": f"{failed[-1].ref}: {failed[-1].error}" if failed else ""}


def cancel_pending() -> int:
    with STATE.lock:
        pend = [k for k, j in STATE.jobs.items() if j.state == "pending"]
        for k in pend:
            del STATE.jobs[k]
    return len(pend)


class Worker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="wms-mock-kfx", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        with httpx.Client(timeout=15) as client:
            while not self._stop.is_set():
                try:
                    run_due(client)
                except Exception:  # never let the thread die
                    log.exception("mock KFX worker error")
                self._stop.wait(2)


worker = Worker()

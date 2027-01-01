"""Integration endpoints (outbound push), message log, API keys and task confirmations."""
import json
import secrets

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..deps import current_user, require_role
from ..errors import WMSError
from ..models import (ApiKey, AuthType, InboundOrder, IntegrationEndpoint, IntegrationEvent, Location, MessageStatus,
                      OutboundMessage, OutboundOrder, Role, Task, User, utcnow, TaskStatus)
from ..schemas import (ApiKeyCreated, ApiKeyIn, ApiKeyOut, ConfirmationResult, ConfirmationsIn, EndpointIn,
                       EndpointOut, MessageDetail, MessageOut, Page, RejectionResult, RejectionsIn)
from ..security import new_api_key
from ..services import dispatcher, exceptions, integrations
from ..services import tasks as task_svc
from ..services.common import get_or_404
from ._util import like, paginate

router = APIRouter(prefix="/automation", tags=["automation & integrations"])
admin = Depends(require_role(Role.ADMIN))

EVENT_HELP = {
    IntegrationEvent.WAVE_RELEASED: "A wave was released: its orders and pick tasks",
    IntegrationEvent.ORDER_RELEASED: "A single order was released to pick (outside a wave)",
    IntegrationEvent.PUTAWAY_CREATED: "Receiving created a putaway task",
    IntegrationEvent.TASK_CANCELLED: "A task previously sent to this endpoint was cancelled",
    IntegrationEvent.TEST: "Manual test message from the GUI",
}


def _hint(secret: str | None) -> str | None:
    if not secret:
        return None
    return "••••" + secret[-4:] if len(secret) > 8 else "••••"


def _ep_out(db: Session, ep: IntegrationEndpoint) -> EndpointOut:
    counts = dict(db.execute(select(OutboundMessage.status, func.count()).where(OutboundMessage.endpoint_id == ep.id)
                             .group_by(OutboundMessage.status)).all())
    return EndpointOut(
        id=ep.id, name=ep.name, url=ep.url, warehouse_id=ep.warehouse_id, events=ep.event_list,
        zone_ids=ep.zone_id_list, auth_type=ep.auth_type, auth_header=ep.auth_header,
        auth_value_hint=_hint(ep.auth_value), has_signing_secret=bool(ep.signing_secret),
        extra_headers=json.loads(ep.extra_headers) if ep.extra_headers else {},
        timeout_seconds=ep.timeout_seconds, max_attempts=ep.max_attempts, assign_tasks=ep.assign_tasks,
        active=ep.active, created_at=ep.created_at, payload_format=ep.payload_format or "STANDARD",
        field_names=json.loads(ep.field_names) if ep.field_names else {},
        static_fields=json.loads(ep.static_fields) if ep.static_fields else {}, pending=counts.get(MessageStatus.PENDING, 0),
        failed=counts.get(MessageStatus.FAILED, 0),
        last_sent_at=db.scalar(select(func.max(OutboundMessage.sent_at)).where(OutboundMessage.endpoint_id == ep.id)),
    )


def _apply(ep: IntegrationEndpoint, body: EndpointIn) -> None:
    ep.name, ep.url, ep.warehouse_id = body.name.strip(), body.url.strip(), body.warehouse_id
    ep.events = ",".join(dict.fromkeys(e.value for e in body.events))
    ep.zone_ids = ",".join(str(z) for z in body.zone_ids) or None
    ep.auth_type = body.auth_type
    ep.auth_header = (body.auth_header or "X-API-Key") if body.auth_type == AuthType.HEADER else None
    if body.auth_type == AuthType.NONE:
        ep.auth_value = None
    elif body.auth_value:
        ep.auth_value = body.auth_value
    if body.clear_signing_secret:
        ep.signing_secret = None
    elif body.signing_secret:
        ep.signing_secret = body.signing_secret
    ep.extra_headers = json.dumps(body.extra_headers) if body.extra_headers else None
    ep.timeout_seconds, ep.max_attempts = body.timeout_seconds, body.max_attempts
    ep.assign_tasks, ep.active = body.assign_tasks, body.active
    ep.payload_format = body.payload_format
    ep.field_names = json.dumps(body.field_names) if body.field_names else None
    ep.static_fields = json.dumps(body.static_fields) if body.static_fields else None


# ------------------------------------------------------------------ endpoints
@router.get("/events", dependencies=[Depends(current_user)])
def events():
    return [{"value": e.value, "description": d} for e, d in EVENT_HELP.items()]


@router.get("/endpoints", response_model=list[EndpointOut], dependencies=[Depends(require_role(Role.SUPERVISOR))])
def list_endpoints(db: Session = Depends(get_db, scope="function")):
    return [_ep_out(db, e) for e in db.scalars(select(IntegrationEndpoint).order_by(IntegrationEndpoint.name))]


@router.post("/endpoints", response_model=EndpointOut, status_code=201, dependencies=[admin])
def create_endpoint(body: EndpointIn, db: Session = Depends(get_db, scope="function")):
    ep = IntegrationEndpoint()
    _apply(ep, body)
    try:
        db.add(ep)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"An endpoint named {body.name} already exists")
    return _ep_out(db, ep)


@router.put("/endpoints/{ep_id}", response_model=EndpointOut, dependencies=[admin])
def update_endpoint(ep_id: int, body: EndpointIn, db: Session = Depends(get_db, scope="function")):
    ep = get_or_404(db, IntegrationEndpoint, ep_id, "Endpoint")
    _apply(ep, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"An endpoint named {body.name} already exists")
    return _ep_out(db, ep)


@router.delete("/endpoints/{ep_id}", dependencies=[admin])
def delete_endpoint(ep_id: int, db: Session = Depends(get_db, scope="function")):
    ep = get_or_404(db, IntegrationEndpoint, ep_id, "Endpoint")
    for m in db.scalars(select(OutboundMessage).where(OutboundMessage.endpoint_id == ep.id)):
        db.delete(m)
    db.delete(ep)
    return {"ok": True}


@router.post("/endpoints/{ep_id}/generate-secret", dependencies=[admin])
def generate_secret(ep_id: int, db: Session = Depends(get_db, scope="function")):
    """Create a new HMAC signing secret. It is returned once; copy it into the receiving system."""
    ep = get_or_404(db, IntegrationEndpoint, ep_id, "Endpoint")
    ep.signing_secret = "whsec_" + secrets.token_urlsafe(32)
    return {"signing_secret": ep.signing_secret}


@router.post("/endpoints/{ep_id}/test", response_model=MessageDetail, dependencies=[admin])
def test_endpoint(ep_id: int, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)):
    """Send a `test` event right now (bypassing the queue) and return the result."""
    ep = get_or_404(db, IntegrationEndpoint, ep_id, "Endpoint")
    body, raw = _test_body(db, ep, user.username)
    msg = integrations.enqueue(db, ep, IntegrationEvent.TEST, "TEST", ep.warehouse_id, body, raw=raw)
    with httpx.Client() as client:
        if ep.active:
            dispatcher.deliver(db, msg, client)
        else:
            raise WMSError("Endpoint is inactive; activate it before testing")
    if msg.status == MessageStatus.PENDING:  # don't keep retrying a test message
        msg.status = MessageStatus.FAILED
    return _msg_out(msg, detail=True)


def _test_body(db: Session, ep: IntegrationEndpoint, username: str) -> tuple[dict, bool]:
    """(body, raw) for a test message. ORDER-format endpoints get a sample order in their exact shape
    (IsTest=true, OrderNumber TEST-0001) so receivers can run their normal processing on it."""
    if integrations.is_order_format(ep):
        return integrations.sample_order_message(db, ep.warehouse_id), True
    return {"message": f"Test from {username}", "endpoint": ep.name}, False


@router.post("/endpoints/preview", dependencies=[admin])
def preview_endpoint(body: EndpointIn, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)):
    """Show the test/sample message exactly as an endpoint with these (unsaved) settings would send it."""
    ep = IntegrationEndpoint()
    _apply(ep, body)
    data, raw = _test_body(db, ep, user.username)
    if raw:
        return integrations.shape(ep, {**data, "DeliveryId": 0})
    return integrations.shape(ep, {"event": "test", "delivery_id": 0, "schema_version": integrations.SCHEMA_VERSION,
                                   "occurred_at": utcnow().isoformat() + "Z", "warehouse": None, "data": data,
                                   "callbacks": {"confirm_tasks": "…/api/automation/confirmations"}})


# ------------------------------------------------------------------ message log
# messages that hand an order / receipt to the picking system: they are the ones to re-send when it did not take it
HANDOVER_EVENTS = (IntegrationEvent.ORDER_RELEASED, IntegrationEvent.WAVE_RELEASED, IntegrationEvent.PUTAWAY_CREATED)


def _not_taken(db: Session, refs: set[str]) -> dict[str, str]:
    """reference -> the order's / receipt's 'did not take it' note, for references that have one."""
    refs = {r for r in refs if r}
    if not refs:
        return {}
    out = dict(db.execute(select(InboundOrder.number, InboundOrder.exception)
                          .where(InboundOrder.number.in_(refs), InboundOrder.exception.is_not(None))).all())
    out.update(db.execute(select(OutboundOrder.number, OutboundOrder.exception)
                          .where(OutboundOrder.number.in_(refs), OutboundOrder.exception.is_not(None))).all())
    return out


def _latest_handovers():
    """The newest hand-over message per reference: the one to re-send (older ones are history)."""
    return (select(func.max(OutboundMessage.id)).where(OutboundMessage.event.in_(HANDOVER_EVENTS))
            .group_by(OutboundMessage.reference))


def _marks(db: Session, msgs: list[OutboundMessage]) -> dict[int, str]:
    """message id -> 'did not take it' note, for the newest hand-over of each marked order / receipt."""
    notes = _not_taken(db, {m.reference for m in msgs if m.event in HANDOVER_EVENTS})
    if not notes:
        return {}
    latest = set(db.scalars(_latest_handovers().where(OutboundMessage.reference.in_(notes))))
    return {m.id: notes[m.reference] for m in msgs if m.id in latest and m.reference in notes}


def _msg_out(m: OutboundMessage, detail: bool = False, marks: dict[int, str] | None = None):
    out = (MessageDetail if detail else MessageOut).model_validate(m)
    out.endpoint_name = m.endpoint.name if m.endpoint else ""
    out.not_taken = (marks or {}).get(m.id)
    return out


@router.get("/messages", response_model=Page[MessageOut], dependencies=[Depends(require_role(Role.SUPERVISOR))])
def list_messages(endpoint_id: int | None = None, status: str | None = None, event: str | None = None,
                  q: str | None = None, limit: int = 100, offset: int = 0, db: Session = Depends(get_db, scope="function")):
    stmt = select(OutboundMessage).options(joinedload(OutboundMessage.endpoint)).order_by(OutboundMessage.id.desc())
    if endpoint_id:
        stmt = stmt.where(OutboundMessage.endpoint_id == endpoint_id)
    if status == "NOT_TAKEN":  # hand-overs whose order / receipt the picking system did not take: re-send these
        marked = select(OutboundOrder.number).where(OutboundOrder.exception.is_not(None)).union(
            select(InboundOrder.number).where(InboundOrder.exception.is_not(None)))
        stmt = stmt.where(OutboundMessage.reference.in_(marked), OutboundMessage.id.in_(_latest_handovers()))
    elif status:
        stmt = stmt.where(OutboundMessage.status == status)
    if event:
        stmt = stmt.where(OutboundMessage.event == event)
    if q:
        stmt = stmt.where(or_(OutboundMessage.reference.ilike(like(q)), OutboundMessage.last_error.ilike(like(q))))
    rows, total = paginate(db, stmt, limit, offset)
    marks = _marks(db, [r[0] for r in rows])
    return Page(items=[_msg_out(r[0], marks=marks) for r in rows], total=total)


@router.get("/messages/{msg_id}", response_model=MessageDetail, dependencies=[Depends(require_role(Role.SUPERVISOR))])
def get_message(msg_id: int, db: Session = Depends(get_db, scope="function")):
    m = get_or_404(db, OutboundMessage, msg_id, "Message")
    return _msg_out(m, detail=True, marks=_marks(db, [m]))


@router.post("/messages/{msg_id}/retry", response_model=MessageDetail, dependencies=[Depends(require_role(Role.SUPERVISOR))])
def retry_message(msg_id: int, db: Session = Depends(get_db, scope="function")):
    """Re-queue a FAILED / CANCELLED (or re-send a SENT) message. Same delivery id, so receivers can de-dupe."""
    m = get_or_404(db, OutboundMessage, msg_id, "Message")
    m.status, m.attempts, m.next_attempt_at, m.last_error = MessageStatus.PENDING, 0, utcnow(), None
    exceptions.clear_for_reference(db, m.reference)  # re-sent: wait for the picking system's new answer
    return _msg_out(m, detail=True)


@router.post("/messages/{msg_id}/cancel", response_model=MessageDetail, dependencies=[Depends(require_role(Role.SUPERVISOR))])
def cancel_message(msg_id: int, db: Session = Depends(get_db, scope="function")):
    m = get_or_404(db, OutboundMessage, msg_id, "Message")
    if m.status != MessageStatus.PENDING:
        raise WMSError(f"Message is {m.status}")
    m.status = MessageStatus.CANCELLED
    return _msg_out(m, detail=True)


# ------------------------------------------------------------------ API keys
def _key_out(k: ApiKey, model=ApiKeyOut, **extra):
    return model.model_validate({**{c: getattr(k, c) for c in ("id", "name", "user_id", "prefix", "active",
                                                                 "created_at", "last_used_at")},
                                 "paused": bool(k.paused), "username": k.user.username, **extra})


@router.get("/api-keys", response_model=list[ApiKeyOut], dependencies=[admin])
def list_keys(db: Session = Depends(get_db, scope="function")):
    return [_key_out(k) for k in db.scalars(select(ApiKey).options(joinedload(ApiKey.user)).order_by(ApiKey.id.desc()))]


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=201, dependencies=[admin])
def create_key(body: ApiKeyIn, db: Session = Depends(get_db, scope="function")):
    """Create an API key acting as the given user (its role decides what the key may do).
    The plaintext key is returned once only."""
    user = get_or_404(db, User, body.user_id, "User")
    key, prefix, digest = new_api_key()
    rec = ApiKey(name=body.name, user_id=user.id, prefix=prefix, key_hash=digest)
    db.add(rec)
    db.flush()
    return _key_out(rec, ApiKeyCreated, key=key)


@router.post("/api-keys/{key_id}/revoke", response_model=ApiKeyOut, dependencies=[admin])
def revoke_key(key_id: int, db: Session = Depends(get_db, scope="function")):
    rec = get_or_404(db, ApiKey, key_id, "API key")
    rec.active = False
    return _key_out(rec)


# ------------------------------------------------------------------ inbound: task confirmations
@router.post("/confirmations", response_model=list[ConfirmationResult])
def confirm_tasks(body: ConfirmationsIn, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user),
                  x_api_key: str | None = Header(default=None)):
    """Bulk-confirm tasks done by automation (picks, putaways, moves).
    Each confirmation is applied independently; one failure does not undo the others.
    Re-sending an already-completed task returns ok=false with its status and duplicate=true (safe to retry); so does
    a qty 0 confirmation for a task that is already CANCELLED (a repeated cancel). A real quantity for a cancelled
    task is not a duplicate: someone has to look at it."""
    from ..services import demo_faults
    if demo_faults.wms_down():   # demo tools only: "WMS can't take updates"
        raise HTTPException(503, "The WMS is not taking updates right now (demo: WMS down)")
    demo_faults.note_confirming_key(x_api_key)
    results = []
    for c in body.confirmations:
        sp = db.begin_nested()
        try:
            task = db.get(Task, c.task_id)
            if task is None:
                raise WMSError("Task not found")
            dest_id = c.to_location_id
            if c.to_location_code:
                loc = db.scalar(select(Location).where(Location.warehouse_id == task.warehouse_id,
                                                       func.upper(Location.code) == c.to_location_code.strip().upper()))
                if loc is None:
                    raise WMSError(f"Location {c.to_location_code} not found")
                dest_id = loc.id
            task_svc.complete(db, task, c.qty, user.username, dest_id, close=c.close)
            exceptions.clear_for_task(db, task)  # the picking system has the work after all
            db.flush()
            sp.commit()
            results.append(ConfirmationResult(task_id=c.task_id, ok=True, status=task.status, qty_done=task.qty_done))
        except WMSError as e:
            sp.rollback()
            t = db.get(Task, c.task_id)
            dup = bool(t) and (t.status == TaskStatus.COMPLETE or (t.status == TaskStatus.CANCELLED and c.qty == 0))
            results.append(ConfirmationResult(task_id=c.task_id, ok=False, error=e.message, duplicate=dup or None,
                                              status=t.status if t else None, qty_done=t.qty_done if t else None))
    return results


# ------------------------------------------------------------------ inbound: picking system did not take it
@router.post("/rejections", response_model=list[RejectionResult])
def report_rejections(body: RejectionsIn, db: Session = Depends(get_db, scope="function"), _: User = Depends(current_user)):
    """The picking system (e.g. KFX, via its SOFTBOT) did not take an order or receipt: it rejected it, or could
    not be reached. Each one is marked with the reason until it is re-sent (Message Log), the picking system
    confirms work for it, or a supervisor clears it. Nothing else changes: the order and its tasks stay as they are.
    An unknown reference comes back as ok=false."""
    results = []
    for r in body.rejections:
        kind, target = exceptions.find(db, r.reference, r.task_type)
        if target is None:
            results.append(RejectionResult(reference=r.reference, ok=False, error="Order or receipt not found"))
            continue
        exceptions.record(db, target, r.system, r.reason)
        results.append(RejectionResult(reference=r.reference, ok=True, kind=kind, number=target.number))
    return results

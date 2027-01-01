"""Failure switches for recording failure scenarios (demo / test setups only).

Off unless WMS_DEMO_TOOLS=true (404 otherwise). Supervisor role. Used by the SOFTBOT order tracker's
"Test setup" panel, so the setup changes a failure test needs are one click instead of editing a mock or a secret:

  GET  /api/demo/status        the mock's failure switch and which API keys are paused
  POST /api/demo/kfx-mock      {"mode": "normal" | "reject" | "down" | "not_found" | "expired", "path": "/api/goods-out-order"}
                               (expired: 401 "API key expired" - credentials-expired demo, KFX side;
                               busy + "busy_count": 503 for the first tries of each order - KFX busy demo;
                               slow + "delay_s": answers after delay_s (default 105 s, past the SBP's 100 s
                               timeout), a repeat of that order answers 3012 already exists - KFX too slow demo)
                               sets the failure switch of the mock picking system (tools/mock_picking), which
                               stands in for KFX: reject = 200 with Success false, down = 503, not_found = 404
  POST /api/demo/api-keys      {"name": "SOFTBOT", "paused": true | false}
                               pauses / resumes the API keys with that name: Dockyard answers 401 to them,
                               as if the SOFTBOT had the wrong key. The key making the call cannot be paused.
                               {"softbot": true, "paused": ...} instead of a name: the key the SOFTBOTs use - the one
                               that last sent task confirmations, else the most recently used key other than the
                               caller's (credentials-expired demo, WMS side; no key name to configure).
  POST /api/demo/kfx-finish    {"orders": [...] | null, "receipts": [...] | null, "delay_min": 0, "delay_max": 0,
                                "short_percent": 0, "cancel": ["ORD000041"]}
                               KFX finishes the orders / receipts it holds (both null = all; name one list = only those): Dockyard sends KFX's
                               "order updated" notifications to the SOFTBOT Platform, now or after a random delay
                               (services/kfx_sim.py). A receipt number stands for all of its put-away tasks.
                               Orders in "cancel" come back cancelled by KFX (status 8, nothing picked).
                               "outcomes": {"<order>": "cancel" | "short", "<receipt>-<task>": "short" | "cancel" |
                               "over" | "steps"} sets what KFX does with each one (see services/kfx_sim.py).
                               "include_not_taken": true also finishes the named orders / receipts that are marked
                               "did not take it" (re-sent from the SBP after an outage; KFX has them now).
                               "repeat": ["ORD000041", "RCV000012"] sends those updates twice, 12 s apart (KFX
                               did not hear the 200): the duplicate-update demo.
  POST /api/demo/kfx-finish/cancel   drops the notifications not sent yet
  POST /api/demo/restock       {"warehouse_id": 1, "minimum": 10, "top_up_to": 40}: tops up pickable stock that demo
                               orders used up (they are never shipped, so their picks stay reserved)
  POST /api/demo/wms-down      {"on": true | false}: while on, POST /api/automation/confirmations answers 503
                               ("WMS can't take updates" demo; no API key involved)
  POST /api/demo/bad-message   {"order": "ORD000041", "fault": "missing_sku"} before the order is released: its
                               hand-over message goes out with one mistake, so the SOFTBOT refuses it. fault:
                               missing_sku | missing_quantity | quantity_as_text | task_id_as_text | bad_date
                               (services/demo_faults.py)
  GET  /api/demo/bad-message/{order}       the problem, the message as sent (bad) and the corrected one
  POST /api/demo/bad-message/{order}/fix   sends the corrected message (same message, same delivery id)
"""
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import require_role
from ..models import ApiKey, Role, User
from ..services import demo_faults, kfx_sim
from ..security import hash_api_key

router = APIRouter(prefix="/demo", tags=["demo tools"])
supervisor = require_role(Role.SUPERVISOR)


def enabled() -> None:
    if not settings.demo_tools:
        raise HTTPException(404, "Demo tools are off (set WMS_DEMO_TOOLS=true)")


class MockMode(BaseModel):
    mode: Literal["normal", "reject", "down", "not_found", "expired", "busy", "slow"]
    path: str | None = Field(default=None, max_length=200)
    busy_count: int = Field(default=2, ge=1, le=5)      # busy: 503 answers per order before it is accepted
    delay_s: float = Field(default=105, ge=1, le=600)   # slow: seconds before the (late) answer


class Finish(BaseModel):
    orders: list[str] | None = Field(default=None, max_length=500)
    receipts: list[str] | None = Field(default=None, max_length=500)
    delay_min: float = Field(default=0, ge=0, le=3600)
    delay_max: float = Field(default=0, ge=0, le=3600)
    short_percent: int = Field(default=0, ge=0, le=100)
    cancel: list[str] | None = Field(default=None, max_length=500)
    outcomes: dict[str, Literal["", "cancel", "short", "over", "steps"]] | None = None
    include_not_taken: bool = False
    repeat: list[str] | None = Field(default=None, max_length=500)


class Restock(BaseModel):
    warehouse_id: int
    minimum: int = Field(default=10, ge=0, le=10000)
    top_up_to: int = Field(default=40, ge=1, le=10000)


class WmsDown(BaseModel):
    on: bool


class BadMessage(BaseModel):
    order: str = Field(min_length=1, max_length=32)
    fault: Literal["missing_sku", "missing_quantity", "quantity_as_text", "task_id_as_text", "bad_date"] = "missing_sku"


class KeyPause(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    softbot: bool = False    # instead of a name: the key the SOFTBOTs use (see the module docstring)
    paused: bool


def _mock(method: str, body: dict | None = None) -> dict:
    headers = {"x-api-key": settings.mock_picking_api_key} if settings.mock_picking_api_key else {}
    try:
        # trust_env=False: the mock is on the same machine / Docker network, never behind a proxy
        with httpx.Client(trust_env=False, timeout=5) as c:
            r = c.request(method, settings.mock_picking_url + "/_control", json=body, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Mock picking system not reachable at {settings.mock_picking_url}: {e}") from e
    if r.status_code == 401:
        raise HTTPException(502, "The mock picking system refused the key: set MOCK_PICKING_API_KEY for Dockyard "
                                 "to the mock's key")
    if r.status_code >= 400:
        raise HTTPException(502, f"Mock picking system answered {r.status_code}: {r.text[:200]}")
    return r.json()


def _paused(db: Session) -> list[str]:
    return sorted({k.name for k in db.scalars(select(ApiKey).where(ApiKey.paused == True))})  # noqa: E712


@router.get("/status", dependencies=[Depends(enabled)])
def status(db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    try:
        mock = _mock("GET")
    except HTTPException as e:
        mock = {"error": e.detail}
    held = kfx_sim.held(db)
    return {"kfx_mock": mock, "paused_keys": _paused(db), "wms_down": demo_faults.wms_down(),
            "kfx_finish": {**kfx_sim.status(), "held_orders": len(held["orders"]), "held_receipts": len(held["receipts"])}}


@router.post("/kfx-finish", dependencies=[Depends(enabled)])
def kfx_finish(body: Finish, db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    return kfx_sim.finish(db, body.orders, body.receipts, body.delay_min, body.delay_max, body.short_percent,
                          cancel=body.cancel, outcomes=body.outcomes, include_not_taken=body.include_not_taken,
                          repeat=body.repeat)


@router.post("/kfx-finish/cancel", dependencies=[Depends(enabled)])
def kfx_finish_cancel(_: User = Depends(supervisor)):
    return {"cancelled": kfx_sim.cancel_pending()}


@router.post("/kfx-mock", dependencies=[Depends(enabled)])
def set_mock(body: MockMode, _: User = Depends(supervisor)):
    return _mock("POST", body.model_dump())


@router.post("/api-keys", dependencies=[Depends(enabled)])
def pause_keys(body: KeyPause, db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor),
               x_api_key: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    caller = x_api_key or (authorization[7:] if authorization and authorization.startswith("Bearer wms_") else None)
    if body.softbot:
        k = demo_faults.softbot_key(db, hash_api_key(caller) if caller else None, body.paused)
        if k is None:
            raise HTTPException(404, "No API key has called Dockyard yet apart from this one: run a demo order first")
        body.name = k.name
        keys = [k]
    elif not body.name:
        raise HTTPException(422, "Give the key's name, or softbot: true")
    else:
        keys = db.scalars(select(ApiKey).where(ApiKey.name == body.name, ApiKey.active == True)).all()  # noqa: E712
    if not keys:
        raise HTTPException(404, f"No active API key named '{body.name}'")
    if body.paused and caller and any(k.key_hash == hash_api_key(caller) for k in keys):
        raise HTTPException(409, f"The key making this call is named '{body.name}' too: pausing it would lock this "
                                 "caller out. Give the tracker its own API key.")
    for k in keys:
        k.paused = body.paused
    db.commit()
    return {"name": body.name, "paused": body.paused, "keys": len(keys), "paused_keys": _paused(db)}


@router.post("/bad-message", dependencies=[Depends(enabled)])
def arm_bad_message(body: BadMessage, _: User = Depends(supervisor)):
    demo_faults.arm(body.order, body.fault)
    return {"armed": body.order, "fault": body.fault}


@router.get("/bad-message/{order}", dependencies=[Depends(enabled)])
def bad_message(order: str, db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    out = demo_faults.info(db, order)
    if out is None:
        raise HTTPException(404, f"No bad message was sent for {order}")
    return out


@router.post("/bad-message/{order}/fix", dependencies=[Depends(enabled)])
def fix_bad_message(order: str, db: Session = Depends(get_db, scope="function"), _: User = Depends(supervisor)):
    out = demo_faults.fix(db, order)
    if out is None:
        raise HTTPException(404, f"No bad message was sent for {order}")
    return out


@router.post("/wms-down", dependencies=[Depends(enabled)])
def set_wms_down(body: WmsDown, _: User = Depends(supervisor)):
    demo_faults.set_wms_down(body.on)
    return {"wms_down": demo_faults.wms_down()}


@router.post("/restock", dependencies=[Depends(enabled)])
def restock(body: Restock, db: Session = Depends(get_db, scope="function"), user: User = Depends(supervisor)):
    return demo_faults.restock(db, body.warehouse_id, body.minimum, max(body.top_up_to, body.minimum), user.username)

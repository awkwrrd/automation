"""Failure switches for recording failure scenarios (demo / test setups only).

Off unless WMS_DEMO_TOOLS=true (404 otherwise). Supervisor role. Used by the SOFTBOT order tracker's
"Test setup" panel, so the setup changes a failure test needs are one click instead of editing a mock or a secret:

  GET  /api/demo/status        the mock's failure switch and which API keys are paused
  POST /api/demo/kfx-mock      {"mode": "normal" | "reject" | "down" | "not_found", "path": "/api/goods-out-order"}
                               sets the failure switch of the mock picking system (tools/mock_picking), which
                               stands in for KFX: reject = 200 with Success false, down = 503, not_found = 404
  POST /api/demo/api-keys      {"name": "SOFTBOT", "paused": true | false}
                               pauses / resumes the API keys with that name: Dockyard answers 401 to them,
                               as if the SOFTBOT had the wrong key. The key making the call cannot be paused.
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
from ..security import hash_api_key

router = APIRouter(prefix="/demo", tags=["demo tools"])
supervisor = require_role(Role.SUPERVISOR)


def enabled() -> None:
    if not settings.demo_tools:
        raise HTTPException(404, "Demo tools are off (set WMS_DEMO_TOOLS=true)")


class MockMode(BaseModel):
    mode: Literal["normal", "reject", "down", "not_found"]
    path: str | None = Field(default=None, max_length=200)


class KeyPause(BaseModel):
    name: str = Field(min_length=1, max_length=64)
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
def status(db: Session = Depends(get_db), _: User = Depends(supervisor)):
    try:
        mock = _mock("GET")
    except HTTPException as e:
        mock = {"error": e.detail}
    return {"kfx_mock": mock, "paused_keys": _paused(db)}


@router.post("/kfx-mock", dependencies=[Depends(enabled)])
def set_mock(body: MockMode, _: User = Depends(supervisor)):
    return _mock("POST", body.model_dump())


@router.post("/api-keys", dependencies=[Depends(enabled)])
def pause_keys(body: KeyPause, db: Session = Depends(get_db), _: User = Depends(supervisor),
               x_api_key: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    keys = db.scalars(select(ApiKey).where(ApiKey.name == body.name, ApiKey.active == True)).all()  # noqa: E712
    if not keys:
        raise HTTPException(404, f"No active API key named '{body.name}'")
    caller = x_api_key or (authorization[7:] if authorization and authorization.startswith("Bearer wms_") else None)
    if body.paused and caller and any(k.key_hash == hash_api_key(caller) for k in keys):
        raise HTTPException(409, f"The key making this call is named '{body.name}' too: pausing it would lock this "
                                 "caller out. Give the tracker its own API key.")
    for k in keys:
        k.paused = body.paused
    db.commit()
    return {"name": body.name, "paused": body.paused, "keys": len(keys), "paused_keys": _paused(db)}

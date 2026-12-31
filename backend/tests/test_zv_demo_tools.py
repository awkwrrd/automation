"""Demo tools: the tracker's failure switches (mock picking system / KFX, pausing the SOFTBOT's Dockyard key)."""
import argparse
import importlib.util
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app.config import settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def mock_kfx(monkeypatch):
    spec = importlib.util.spec_from_file_location("mock_picking_server", ROOT / "tools" / "mock_picking" / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    args = argparse.Namespace(status=200, delay=0, api_key="mock-key", api_key_header="x-api-key", basic=None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(args))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(settings, "demo_tools", True)
    monkeypatch.setattr(settings, "mock_picking_url", url)
    monkeypatch.setattr(settings, "mock_picking_api_key", "mock-key")
    with httpx.Client(trust_env=False, base_url=url, headers={"x-api-key": "mock-key"}) as kfx:
        yield kfx
    srv.shutdown()


def test_off_by_default(client, admin):
    assert settings.demo_tools is False
    assert client.get("/api/demo/status", headers=admin).status_code == 404


def test_kfx_mock_switch(client, admin, operator, mock_kfx):
    order = {"TransactionId": "t-1", "OrderNumber": "ORD1"}
    assert mock_kfx.post("/api/goods-out-order", json=order).json()["Success"] is True
    assert client.post("/api/demo/kfx-mock", headers=operator, json={"mode": "reject"}).status_code == 403

    r = client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "reject"})
    assert r.status_code == 200 and r.json()["mode"] == "reject"
    a = mock_kfx.post("/api/goods-out-order", json=order)
    assert a.status_code == 200 and a.json()["Success"] is False and a.json()["ErrorCode"] == 3012

    client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "down"})
    assert mock_kfx.post("/api/goods-in-order", json=order).status_code == 503

    client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "not_found", "path": "/api/goods-out-order/expedite"})
    assert mock_kfx.post("/api/goods-out-order/expedite", json=order).status_code == 404
    assert mock_kfx.post("/api/goods-out-order", json=order).status_code == 200  # other paths unaffected

    st = client.get("/api/demo/status", headers=admin).json()
    assert st["kfx_mock"]["mode"] == "not_found" and st["kfx_mock"]["path"] == "/api/goods-out-order/expedite"
    client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "normal"})
    assert mock_kfx.post("/api/goods-out-order/expedite", json=order).status_code == 200
    assert client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "broken"}).status_code == 422


def test_mock_unreachable_is_explained(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", True)
    monkeypatch.setattr(settings, "mock_picking_url", "http://127.0.0.1:9")
    r = client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "down"})
    assert r.status_code == 502 and "not reachable" in r.json()["detail"]
    assert "error" in client.get("/api/demo/status", headers=admin).json()["kfx_mock"]


def test_pause_softbot_key(client, admin, monkeypatch):
    monkeypatch.setattr(settings, "demo_tools", True)
    mk = lambda name: client.post("/api/automation/api-keys", headers=admin, json={"name": name, "user_id": 1}).json()
    softbot, tracker = mk("SOFTBOT demo"), mk("Tracker demo")
    sb, tr = {"X-API-Key": softbot["key"]}, {"X-API-Key": tracker["key"]}
    confirm = lambda: client.post("/api/automation/confirmations", headers=sb, json={"confirmations": []})
    assert confirm().status_code == 200

    r = client.post("/api/demo/api-keys", headers=tr, json={"name": "SOFTBOT demo", "paused": True})
    assert r.status_code == 200 and "SOFTBOT demo" in r.json()["paused_keys"]
    r = confirm()
    assert r.status_code == 401 and "paused" in r.json()["detail"]
    keys = {k["name"]: k for k in client.get("/api/automation/api-keys", headers=admin).json()}
    assert keys["SOFTBOT demo"]["paused"] is True and keys["Tracker demo"]["paused"] is False

    # the key making the call cannot pause itself (the tracker would lock itself out)
    r = client.post("/api/demo/api-keys", headers=tr, json={"name": "Tracker demo", "paused": True})
    assert r.status_code == 409 and "its own API key" in r.json()["detail"]

    assert client.post("/api/demo/api-keys", headers=tr, json={"name": "SOFTBOT demo", "paused": False}).status_code == 200
    assert confirm().status_code == 200
    assert client.post("/api/demo/api-keys", headers=tr, json={"name": "nobody", "paused": True}).status_code == 404


def test_pause_the_key_the_softbots_use_without_its_name(client, admin, monkeypatch):
    """Credentials-expired demo, WMS side: the key that last confirmed tasks is paused, whatever it is called."""
    monkeypatch.setattr(settings, "demo_tools", True)
    mk = lambda name: client.post("/api/automation/api-keys", headers=admin, json={"name": name, "user_id": 1}).json()
    softbot, tracker = mk("Whatever the SBP uses"), mk("Tracker key")
    sb, tr = {"X-API-Key": softbot["key"]}, {"X-API-Key": tracker["key"]}
    confirm = lambda: client.post("/api/automation/confirmations", headers=sb, json={"confirmations": []})
    assert confirm().status_code == 200
    r = client.post("/api/demo/api-keys", headers=tr, json={"softbot": True, "paused": True})
    assert r.status_code == 200 and r.json()["name"] == "Whatever the SBP uses", r.json()
    assert confirm().status_code == 401
    r = client.post("/api/demo/api-keys", headers=tr, json={"softbot": True, "paused": False})
    assert r.status_code == 200 and r.json()["name"] == "Whatever the SBP uses" and confirm().status_code == 200
    assert client.post("/api/demo/api-keys", headers=tr, json={"paused": True}).status_code == 422


def test_mock_expired_mode_is_accepted(client, admin, monkeypatch):
    from app.routers import demo
    monkeypatch.setattr(settings, "demo_tools", True)
    sent = []
    monkeypatch.setattr(demo, "_mock", lambda method, body=None: sent.append(body) or {"mode": body["mode"]})
    assert client.post("/api/demo/kfx-mock", headers=admin, json={"mode": "expired"}).status_code == 200
    assert sent[-1]["mode"] == "expired"

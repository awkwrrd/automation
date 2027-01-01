"""Stand-in for a picking system (KFX, AutoStore, ...) during proofs of concept.

Accepts what an outbound signal_to_http SOFTBOT sends and answers like a healthy system:
  POST <any path>          JSON body -> 200 {"Success": true, "ErrorCode": 0, "TransactionId": ..., ...}
                           and the message is recorded
  POST /token              OAuth2 client-credentials token endpoint (for AuthType "OAuth2")
  GET  /                   web page listing the received messages (newest first, auto-refresh)
  GET  /_messages          the same as JSON;  DELETE /_messages clears them
  GET  /health             200 "ok"

Authentication is accepted whatever it is (none, x-api-key, Basic, Bearer) and shown on the page.
Set --api-key / --basic to *require* a specific credential instead. With an API key set (also via the
MOCK_API_KEY environment variable) the messages page needs it too: open /?key=<key>. Use this whenever
the mock is reachable from the internet (e.g. through a tunnel).

Testing failure handling: add ?status=503 (or any code) to the SOFTBOT's URL path, or start with
--status 500 / --delay 5 to make every response fail or be slow, or flip the failure switch while it runs:
  GET  /_control           the current failure mode
  POST /_control           {"mode": "normal" | "reject" | "down" | "not_found" | "expired", "path": "/api/goods-out-order"}
                           expired: answers 401 "API key expired" whatever key is sent (credentials-expired demo)
                           busy: the first "busy_count" (default 2) POSTs of each order answer 503 "KFX is busy",
                             then it is accepted - the SOFTBOT's retries (HttpResponseCodesToRetry) get it through
                           slow: answers only after "delay_s" seconds (default 105, past the SBP's 100 s timeout)
                             but accepts the order; a later POST of the same order answers like KFX: 3012
                             "Order Number already exists" (KFX-too-slow demo)
                           reject = 200 with Success false and a KFX error; down = 503; not_found = 404.
                           "path" limits it to POSTs on that path (ending), none = every path.
                           Needs the API key like the page. Dockyard's demo API calls this for the tracker.

Standard library only:  python tools/mock_picking/server.py --port 9100
"""
import argparse
import base64
import html
import json
import os
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MESSAGES: deque = deque(maxlen=500)
LOCK = threading.Lock()
SEQ = [0]
TOKENS: set[str] = set()
FAULT = {"mode": "normal", "path": None, "set_at": None, "busy_count": 2, "delay_s": 105,
         "busy_answers": 0, "slow_held": 0, "already_exists": 0}
FAULT_STATUS = {"normal": None, "reject": 200, "down": 503, "not_found": 404, "expired": 401, "busy": 503, "slow": 200}
ATTEMPTS: dict[str, int] = {}     # busy: POSTs seen per order (path + order number)
SLOW_SEEN: set[str] = set()       # slow: orders accepted late; a repeat answers "already exists"

# KFX-style answers per operation (path ending): what KFX says on success, and a typical rejection
KFX_OPS = [
    ("/goods-out-order/expedite", "Goods-out order expedited", 3013, "Order Number does not exist"),
    ("/goods-out-order/update-priority", "Goods-out order priority updated", 3013, "Order Number does not exist"),
    ("/goods-out-order", "Goods-out order added", 3012, "Order Number already exists"),
    ("/goods-out-line", "Goods-out line added", 3031, "Line ID already exists (within Goods-Out Order)"),
    ("/goods-in-order", "Goods-in order added", 3012, "Order Number already exists"),
    ("/goods-in-line", "Goods-in line added", 3031, "Line ID already exists (within Goods-In Order)"),
    ("/product-master/add-update", "Product added or updated", 5, "Missing required message field: Sku"),
    ("/product-inventory-count", "Product inventory count added", 5, "Missing required message field: Sku"),
    ("/bin-inventory-count", "Bin inventory count added", 5, "Missing required message field: Bin"),
]


def kfx_op(path: str):
    p = path.split("?")[0].rstrip("/")
    return next((op for op in KFX_OPS if p.endswith(op[0])), None)


def fault_for(path: str) -> str:
    """The failure mode that applies to a POST on this path ("normal" when none)."""
    with LOCK:
        mode, only = FAULT["mode"], FAULT["path"]
    if mode == "normal":
        return mode
    if only and not path.split("?")[0].rstrip("/").endswith(only.rstrip("/")):
        return "normal"
    return mode


def fault_text() -> str:
    with LOCK:
        mode, only = FAULT["mode"], FAULT["path"]
    if mode == "normal":
        return ""
    what = {"reject": "answers 200 with Success false (KFX rejects the message)", "down": "answers 503 (down)",
            "not_found": "answers 404 (no such operation)",
            "expired": "answers 401 (the API key has expired)",
            "busy": "answers 503 (busy) to the first tries of each order",
            "slow": "answers only after a long delay (past the SBP's timeout)"}[mode]
    return f"Failure switch ON: {'POST ' + only if only else 'every POST'} {what}"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def describe_auth(headers) -> str:
    auth = headers.get("Authorization", "")
    if auth.startswith("Basic "):
        try:
            user = base64.b64decode(auth[6:]).decode().split(":", 1)[0]
            return f"Basic (user '{user}')"
        except Exception:
            return "Basic (unreadable)"
    if auth.startswith("Bearer "):
        tok = auth[7:]
        return "Bearer (token issued here)" if tok in TOKENS else "Bearer (unknown token)"
    for h in ("x-api-key", "X-Api-Key", "api-key", "ApiKey"):
        if headers.get(h):
            return f"API key header '{h}'"
    return "none"


PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Mock picking system</title>
<style>body{{font:14px system-ui,sans-serif;margin:0;background:#f3f5f8;color:#1a2230}}
header{{background:#111a2b;color:#fff;padding:14px 20px}}main{{padding:16px 20px;max-width:1100px}}
.m{{background:#fff;border:1px solid #e1e5eb;border-radius:8px;margin-bottom:12px}}
.h{{padding:10px 14px;border-bottom:1px solid #e1e5eb;display:flex;gap:14px;flex-wrap:wrap;font-size:13px}}
pre{{margin:0;padding:12px 14px;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;
word-break:break-word;max-height:320px;overflow:auto}}.b{{font-weight:600}}.ok{{color:#1a7f4b}}.bad{{color:#c4321f}}
.muted{{color:#7a8494}}@media (prefers-color-scheme:dark){{body{{background:#0d1320;color:#e4e9f1}}
.m{{background:#151d2c;border-color:#263247}}.h{{border-color:#263247}}}}</style></head><body>
<header><b>Mock picking system</b> &middot; {count} message(s) received &middot; refreshes every 5 s</header>
{banner}<main>{body}</main></body></html>"""


def render_page() -> str:
    with LOCK:
        msgs = list(MESSAGES)[::-1]
    if not msgs:
        body = "<p class='muted'>Nothing received yet. Point the outbound SOFTBOT's BaseUrl at this server.</p>"
    else:
        parts = []
        for m in msgs:
            cls = "ok" if 200 <= m["status"] < 300 else "bad"
            parts.append(
                f"<div class='m'><div class='h'><span class='b'>#{m['id']}</span><span>{m['received_at']}</span>"
                f"<span class='b'>{html.escape(m['method'])} {html.escape(m['path'])}</span>"
                f"<span>auth: {html.escape(m['auth'])}</span><span class='{cls}'>replied {m['status']}</span>"
                f"<span class='muted'>{html.escape(m.get('summary') or '')}</span></div>"
                f"<pre>{html.escape(m['body_pretty'])}</pre></div>")
        body = "".join(parts)
    ft = fault_text()
    banner = (f"<div style='background:#c4321f;color:#fff;padding:10px 20px;font-weight:600'>{html.escape(ft)}</div>"
              if ft else "")
    return PAGE.format(count=len(msgs), body=body, banner=banner)


def summarize(obj) -> str:
    """One-line hint of what the message is, for common shapes."""
    if not isinstance(obj, dict):
        return ""
    for k in ("OrderNumber", "orderNumber", "order_number", "OrderId", "orderId", "MessageType", "Event", "event"):
        if k in obj:
            return f"{k}: {obj[k]}"
    return ", ".join(list(obj.keys())[:6])


def make_handler(args):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MockPicking/1.0"

        def _send(self, code: int, obj=None, text: str | None = None, ctype="application/json"):
            data = text.encode() if text is not None else json.dumps(obj).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype if text is None or ctype != "application/json" else "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):   # the caller gave up waiting (slow mode: SBP timeout)
                print(f"[{now()}] the caller had already hung up; answer not delivered", flush=True)

        def _viewer_ok(self) -> bool:
            if not args.api_key:
                return True
            q = parse_qs(urlparse(self.path).query)
            return args.api_key in (q.get("key", [None])[0], self.headers.get(args.api_key_header))

        def do_GET(self):
            p = urlparse(self.path).path
            if p not in ("/health",) and not self._viewer_ok():
                return self._send(401, text="API key required: open /?key=<your key>", ctype="text/plain")
            if p == "/health":
                return self._send(200, text="ok", ctype="text/plain")
            if p == "/_messages":
                with LOCK:
                    return self._send(200, list(MESSAGES)[::-1])
            if p == "/_control":
                with LOCK:
                    return self._send(200, {**FAULT, "messages": len(MESSAGES)})
            if p in ("/", "/index.html"):
                return self._send(200, text=render_page(), ctype="text/html; charset=utf-8")
            return self._send(404, {"error": "not found"})

        def do_DELETE(self):
            if not self._viewer_ok():
                return self._send(401, {"error": "API key required"})
            if urlparse(self.path).path == "/_messages":
                with LOCK:
                    MESSAGES.clear()
                return self._send(200, {"cleared": True})
            return self._send(404, {"error": "not found"})

        def do_PUT(self):
            self.do_POST()

        def do_POST(self):
            url = urlparse(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
            if url.path == "/_control":
                return self._control(raw)
            if url.path.rstrip("/").endswith("/token") and b"grant_type" in raw:
                return self._token(raw)
            q = parse_qs(url.query)
            status = int(q.get("status", [args.status])[0])
            if args.delay:
                time.sleep(args.delay)
            auth = describe_auth(self.headers)
            reject = None
            if args.api_key:
                got = self.headers.get(args.api_key_header)
                if got is None:
                    reject = (f"missing header '{args.api_key_header}' (headers received: "
                              f"{', '.join(sorted(k for k in self.headers.keys() if not k.lower().startswith(('cf-', 'x-forwarded', 'cdn-'))))})")
                elif got != args.api_key:
                    hint = " (has surrounding spaces/quotes)" if got.strip().strip('"') == args.api_key else ""
                    reject = (f"wrong key in '{args.api_key_header}': received {len(got)} chars "
                              f"'{got[:3]}…{got[-2:] if len(got) > 4 else ''}', expected {len(args.api_key)} chars "
                              f"'{args.api_key[:3]}…'{hint}")
            if args.basic and self.headers.get("Authorization") != "Basic " + base64.b64encode(args.basic.encode()).decode():
                reject = "missing or wrong Basic credentials"
            if reject:
                status = 401
            fault = "normal" if reject else fault_for(url.path)
            if fault != "normal":
                status = FAULT_STATUS[fault]
            try:
                body = json.loads(raw) if raw else None
                pretty = json.dumps(body, indent=2)
            except ValueError:
                body, pretty = None, raw.decode(errors="replace")
            op = kfx_op(url.path)
            ref = (str(body.get("OrderNumber") or body.get("TransactionId") or "") if isinstance(body, dict) else "")
            key = url.path.split("?")[0].rstrip("/") + "|" + ref
            extra = None
            if not reject and ref:
                with LOCK:
                    seen = key in SLOW_SEEN
                    if seen:
                        FAULT["already_exists"] += 1
                    elif fault == "busy":
                        ATTEMPTS[key] = ATTEMPTS.get(key, 0) + 1
                        if ATTEMPTS[key] <= int(FAULT["busy_count"]):
                            FAULT["busy_answers"] += 1
                            extra = "busy"
                    elif fault == "slow":
                        FAULT["slow_held"] += 1
                        delay = float(FAULT["delay_s"])
                        SLOW_SEEN.add(key)   # KFX has the order from the moment it arrives, however late it answers
                if seen and op:
                    extra, status = "exists", 200
                elif fault == "busy" and extra is None:
                    fault, status = "normal", int(q.get("status", [args.status])[0])
                elif fault == "slow":
                    print(f"[{now()}] slow: holding {ref} for {delay:.0f} s", flush=True)
                    time.sleep(delay)
                    fault = "normal"
            with LOCK:
                SEQ[0] += 1
                mid = SEQ[0]
                MESSAGES.append({"id": mid, "received_at": now(), "method": self.command, "path": self.path,
                                 "auth": auth + (f" — REJECTED: {reject}" if reject else ""), "status": status,
                                 "fault": None if fault == "normal" else fault,
                                 "summary": summarize(body),
                                 "content_type": self.headers.get("Content-Type"), "body_pretty": pretty})
            print(f"[{now()}] #{mid} {self.command} {self.path} auth={auth} -> {status} {summarize(body)}", flush=True)
            # Reply in the shape KFX-style SOFTBOT workflows check: TransactionId / ErrorCode / Success / Description
            txn = body.get("TransactionId") if isinstance(body, dict) else None
            reply = {"TransactionId": txn or f"mock-{mid}", "id": mid, "received_at": now()}
            if extra == "exists":
                return self._send(200, {**reply, "ErrorCode": op[2], "Success": False, "accepted": False,
                                        "Description": op[3]})
            if extra == "busy":
                return self._send(503, {**reply, "ErrorCode": 503, "Success": False, "accepted": False,
                                        "Description": "KFX is busy, try again later"})
            if fault == "reject":
                code, text = (op[2], op[3]) if op else (5, "Message rejected (mock failure switch)")
                return self._send(200, {**reply, "ErrorCode": code, "Success": False, "accepted": False,
                                        "Description": text})
            if 200 <= status < 300:
                return self._send(status, {**reply, "ErrorCode": 0, "Success": True, "accepted": True,
                                           "Description": op[1] if op else "Accepted by mock picking system"})
            if fault == "not_found":
                return self._send(404, {**reply, "ErrorCode": 404, "Success": False, "accepted": False,
                                        "Description": f"No operation at {url.path}"})
            if fault == "expired":
                return self._send(401, {**reply, "ErrorCode": 401, "Success": False, "accepted": False,
                                        "Description": "Unauthorized: the API key has expired", "error": "API key expired"})
            desc = f"unauthorized: {reject}" if reject else f"simulated HTTP {status}"
            return self._send(status, {**reply, "ErrorCode": status, "Success": False, "accepted": False,
                                       "Description": desc, "error": desc})

        def _control(self, raw: bytes):
            if not self._viewer_ok():
                return self._send(401, {"error": "API key required"})
            try:
                req = json.loads(raw or b"{}")
            except ValueError:
                return self._send(400, {"error": "body must be JSON"})
            mode = str(req.get("mode") or "normal")
            if mode not in FAULT_STATUS:
                return self._send(400, {"error": f"mode must be one of {', '.join(FAULT_STATUS)}"})
            path = req.get("path") or None
            with LOCK:
                FAULT.update(mode=mode, path=path if mode != "normal" else None, set_at=now())
                if mode in ("busy", "slow"):   # a new run of the demo starts counting from zero
                    FAULT.update(busy_count=max(1, min(5, int(req.get("busy_count") or 2))),
                                 delay_s=max(1, min(600, float(req.get("delay_s") or 105))),
                                 busy_answers=0, slow_held=0, already_exists=0)
                    ATTEMPTS.clear()
                state = dict(FAULT)
            print(f"[{now()}] failure switch: {fault_text() or 'normal'}", flush=True)
            return self._send(200, state)

        def _token(self, raw: bytes):
            form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            if form.get("grant_type") != "client_credentials":
                return self._send(400, {"error": "unsupported_grant_type"})
            token = secrets.token_urlsafe(24)
            TOKENS.add(token)
            print(f"[{now()}] issued OAuth2 token (scope={form.get('scope')!r}, auth={describe_auth(self.headers)})",
                  flush=True)
            return self._send(200, {"access_token": token, "token_type": "Bearer", "expires_in": 3600,
                                    "scope": form.get("scope", "")})

        def log_message(self, *a):
            pass

    return Handler


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9100)
    p.add_argument("--status", type=int, default=200, help="status code for every message (default 200)")
    p.add_argument("--delay", type=float, default=0.0, help="seconds to wait before answering")
    p.add_argument("--api-key", default=os.environ.get("MOCK_API_KEY") or None,
                   help="require this API key (otherwise any auth is accepted); env MOCK_API_KEY")
    p.add_argument("--api-key-header", default=os.environ.get("MOCK_API_KEY_HEADER", "x-api-key"))
    p.add_argument("--basic", help="require Basic auth 'user:password'")
    a = p.parse_args()
    print(f"Mock picking system on http://{a.host}:{a.port}/  (messages page at /, Ctrl+C to stop)", flush=True)
    if a.api_key:
        print(f"API key required: header '{a.api_key_header}' on POSTs; open the page as /?key=<key>", flush=True)
    ThreadingHTTPServer((a.host, a.port), make_handler(a)).serve_forever()


if __name__ == "__main__":
    main()

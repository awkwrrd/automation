# Mock picking system (stand-in for KFX / AutoStore)

For proofs of concept, before the real picking system is reachable:

```
WMS ──► inbound SOFTBOT (http_to_signal) ──► signal ──► outbound SOFTBOT (signal_to_http) ──► mock picking system
                                                                                               answers 200, shows message
```

`tools/mock_picking/server.py` (standard library only) accepts what a `signal_to_http` SOFTBOT sends and
answers like a healthy system: any **POST** on **any path** gets `200 {"accepted": true, ...}`. Every message
is listed, newest first, at **http://localhost:9100/**.

## Run it

With Docker Compose it starts together with the WMS (`docker compose up --build`), on port **9100**.
Or run it on its own:
```
python tools/mock_picking/server.py --port 9100
```

## Point the outbound SOFTBOT at it

In the outbound SOFTBOT's `<edge tech>HttpConfig` secret, set `BaseUrl` to the mock's address. Keep your
`OutboundPostUrlPath` (e.g. `/kfx/orders`): the mock accepts every path and shows it.

| SOFTBOT platform runs… | BaseUrl |
|---|---|
| on the same PC as Docker | `http://localhost:9100` (or `http://host.docker.internal:9100` from inside a container) |
| on another machine in your network | `http://<this PC's IP>:9100` (`ipconfig` shows it; allow port 9100 in Windows Firewall) |
| in the cloud (SVT-hosted) | the tunnel's public address, see below |

Authentication: anything is accepted and displayed (none, `ApiKey` header, `Basic`, `OAuth2`). For
`AuthType: OAuth2` set `LoginUrl` to `<BaseUrl>/token`: the mock issues client-credentials tokens there.
To *require* a credential, start it with `--api-key <key>` or `--basic user:password`.

## Cloud-hosted SOFTBOT platform: the tunnel

A cloud platform can't reach `localhost` on your PC. Docker Compose includes a Cloudflare quick tunnel
(free, no account, outbound connection only, so no router or firewall changes are needed) that gives the
mock a public HTTPS address.

1. Put a key in `.env` (project folder), so strangers can't post to or read the mock:
   `MOCK_PICKING_API_KEY=<long random string>`
2. Start everything **with the tunnel profile** (still one terminal):
   `docker compose --profile tunnel up --build -d`
3. Get the public address:
   `docker compose logs tunnel` and look for `https://<random-words>.trycloudflare.com`
4. In the outbound SOFTBOT's `<edge tech>HttpConfig` secret:
   `"BaseUrl": "https://<random-words>.trycloudflare.com", "AuthType": "ApiKey", "PasswordHeaderName": "x-api-key", "PasswordHeaderFormatString": "${password}"`
   and put the key in the `<edge tech>Password` secret.
5. Watch messages arrive at `http://localhost:9100/?key=<key>`.

Stop everything with `docker compose --profile tunnel down` (a plain `docker compose down` leaves the
tunnel running). The quick-tunnel address **changes every time the tunnel restarts**, so update `BaseUrl` after a restart.
For a fixed address use a named Cloudflare tunnel (free Cloudflare account + your own domain) or an ngrok
static domain. A corporate network may block tunnels; if `docker compose logs tunnel` shows connection
errors, try another network or ask IT.

## Testing failure handling

- `?status=503` on the URL path (e.g. `OutboundPostUrlPath: /kfx/orders?status=503`) returns that status,
  which exercises the SOFTBOT's retry (401, 429, 5xx) and fault (other 4xx/5xx) paths.
- `--status 500` makes every message fail; `--delay 30` makes every reply slow (timeout testing).
- `GET /_messages` returns the messages as JSON; `DELETE /_messages` clears them.

## Failure switch (for recording failure tests)

The mock can be told to fail while it runs, so a failure test needs no change to a Postman example or a secret:

| Mode | What the mock answers to a POST |
|---|---|
| `normal` | 200 with `Success: true` and KFX's text for the operation ("Goods-out order added", ...) |
| `reject` | 200 with `Success: false` and a KFX error, e.g. `3012 Order Number already exists` |
| `down` | 503, so the SOFTBOT retries and then faults |
| `not_found` | 404, so the SOFTBOT faults without retrying |

A `path` limits the mode to one operation (e.g. `/api/goods-out-order/expedite`); without one it applies to every
POST. The messages page shows a red banner while the switch is on.

- Directly: `POST /_control` with `{"mode": "reject", "path": null}` and the `x-api-key` header (`GET /_control`
  shows the current mode).
- Through Dockyard (what the SOFTBOT order tracker's **Test setup** panel uses): set `WMS_DEMO_TOOLS=true` in
  `.env`, then a supervisor or its API key calls `POST /api/demo/kfx-mock` with the same body. Dockyard passes it on
  to the mock inside Docker with `MOCK_PICKING_API_KEY`, so the tracker needs no extra key.
- `POST /api/demo/api-keys` with `{"name": "<key name>", "paused": true}` pauses Dockyard API keys with that name:
  Dockyard answers 401 to them, as if the SOFTBOT had the wrong key; `"paused": false` resumes them. The key making
  the call cannot be paused, so give the tracker its own key. `GET /api/demo/status` shows both switches.

### Public address with Tailscale Funnel

On a server already published with Tailscale Funnel (Dockyard on port 443), publish the mock on Funnel port 8443:

```bash
tailscale funnel --bg --https=8443 http://127.0.0.1:9100
```

It is then at `https://<machine>.<tailnet>.ts.net:8443`. Set `MOCK_PICKING_API_KEY` in `.env` first: the address is
public. Point the KFX SOFTBOTs' `KFXHttpConfig` at it:
`"BaseUrl": "https://<machine>.<tailnet>.ts.net:8443", "AuthType": "ApiKey", "PasswordHeaderName": "x-api-key", "PasswordHeaderFormatString": "${password}"`, with
the key in the `KFXPassword` secret. Messages page: `https://<machine>.<tailnet>.ts.net:8443/?key=<key>`.

## Finishing orders like KFX (demo runs)

The mock answers the SOFTBOTs but never finishes anything. With `WMS_DEMO_TOOLS=true`, Dockyard can do that part:
it sends KFX's "order updated" notifications to the SOFTBOT Platform, the same calls Postman made by hand
(`backend/app/services/kfx_sim.py`). The SOFTBOT order tracker's **Demo** panel uses it.

- **What KFX holds:** every pick and put-away task Dockyard handed over that is still open, unless its order or
  receipt is marked "did not take it".
- **Goods-out:** one "Goods-Out Order Updated" per order on `POST <SBP>/kfx/goods-out-order`, a line per open pick
  task (`Id` = task id), status COMPLETED, or SHORTED for a line picked short. An order named in `cancel` comes
  back CANCELLED (order and lines status 8, nothing picked): the SOFTBOTs confirm its tasks with quantity 0, so
  Dockyard closes them and releases the stock.
- **Goods-in:** one "Goods-In Order Updated" per put-away task on `POST <SBP>/kfx/goods-in-order`, order number
  `<receipt>-<task id>` as the SOFTBOTs number it, status Closed. Per task (`outcomes`): `short` (a third fewer put away),
  `cancel` (Cancelled, nothing put away), `over` (2 more than sent, a top-off), `steps` (first a "Goods-In Line
  Partially Updated" on `/kfx/goods-in-line/partial` with about half, the final update 8 seconds later). With the
  put-away SOFTBOT's `close`, Dockyard closes the task and flags the receipt for short, cancelled and over.
- **Where to:** the address (scheme and host) of the integration endpoint the task went to, with that endpoint's
  sign-in, because the SOFTBOT Platform takes the same sign-in on all its HTTP endpoints. Override with
  `MOCK_KFX_SBP_URL` (and `MOCK_KFX_GOODS_OUT_PATH`, `MOCK_KFX_GOODS_IN_PATH`) if KFX's endpoints are elsewhere.

```
POST /api/demo/kfx-finish   {"orders": ["ORD000041"], "receipts": ["RCV000012"],     (both left out = everything held)
                             "delay_min": 20, "delay_max": 90, "short_percent": 10,  (delay 0 = send now)
                             "cancel": ["ORD000042"],                                 (KFX cancels these orders)
                             "outcomes": {"RCV000012-41": "short", "RCV000012-42": "steps"}}
POST /api/demo/kfx-finish/cancel                                                     (drop what is not sent yet)
GET  /api/demo/status       "kfx_finish": {pending, sent, failed, last_error, held_orders, held_receipts}
```

The schedule lives in memory: restarting Dockyard drops notifications not sent yet.

## A bad order from the WMS (demo)

For the order tracker's "Bad order from the WMS" demo: `POST /api/demo/bad-message {"order": "ORD000041"}` before the
order is released makes its hand-over message go out with the first line's SKU missing. The SOFTBOT's schema check
refuses it: the SBP answers 400, its run faults (correlation id = the order number) and the Message Log shows the
message FAILED with the SBP's answer. `GET /api/demo/bad-message/ORD000041` returns the problem, the message as sent
and the corrected one; `POST /api/demo/bad-message/ORD000041/fix` sends the corrected message (same message, same
delivery id). Kept in memory only (`backend/app/services/demo_faults.py`).

## The WMS not taking updates (demo)

`POST /api/demo/wms-down {"on": true}` makes `POST /api/automation/confirmations` answer **503** ("The WMS is not
taking updates right now") until it is switched off again, as if Dockyard were down for the SOFTBOTs' updates. Used
by the order tracker's "WMS can't take updates" demo; unlike pausing an API key, it needs no key name. Shown as
`wms_down` in `GET /api/demo/status`. Kept in memory: a restart switches it off.

## Credentials expired

- KFX side: `POST /api/demo/kfx-mock {"mode": "expired"}` - the mock answers every POST with 401 "Unauthorized: the
  API key has expired", whatever key is sent. `{"mode": "normal"}` = renewed.
- WMS side: `POST /api/demo/api-keys {"softbot": true, "paused": true}` pauses the key the SOFTBOTs use, without
  knowing its name: the key that last sent task confirmations (remembered in memory), else the most recently used
  active key other than the caller's. `"paused": false` resumes it (a paused key is preferred).

## KFX sends an update twice

`POST /api/demo/kfx-finish` with `"repeat": ["ORD000041", "RCV000012"]` sends those orders' / receipts' updates a
second time, 12 s after the first and byte for byte the same (same TransactionId), as KFX does when the SOFTBOT
Platform's 200 got lost. The second copy goes out even though the task is closed by then. Dockyard answers the
repeated confirmations with `ok: false`, the task's status and `"duplicate": true` (a COMPLETE task, or a CANCELLED
one confirmed again with qty 0); the GenericWms update SOFTBOTs treat that as done. A real quantity for a cancelled
task has no `duplicate` flag and still faults.

## Restocking after demos

Demo orders are never packed or shipped, so their picked stock stays reserved in staging and the pickable stock runs
out after a few demos: waves are then created but stay NEW (nothing can be allocated, so nothing is released or sent).
`POST /api/demo/restock {"warehouse_id": 1, "minimum": 10, "top_up_to": 40}` tops up every active item whose pickable
available quantity is below `minimum` to `top_up_to`, as a `DEMO_RESTOCK` adjustment (Transaction History shows it)
at the item's default location, or a pickable location already holding it, or the first pickable bin. The order
tracker's demos call it before every wave.

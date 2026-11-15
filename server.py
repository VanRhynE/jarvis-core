"""The local web server: the desktop screen's way into the service.

It exposes the event stream over a WebSocket and a few small JSON endpoints, and
serves the static screen from the ui/ folder. It binds to this computer only.

Protections (all enforced here, in code):
  * Bound to 127.0.0.1. Nothing is reachable from the network.
  * A random token is made on every start and is needed for the WebSocket and the
    JSON endpoints. It travels in the address the window is opened with.
  * The Host and Origin headers must be this server's own address, which stops
    other web pages from talking to Jarvis through the browser.
  * Approvals are answered only through the WebSocket, one at a time, matched to
    the exact request. A typed-only approval (like unlocking) is refused unless the
    word "confirm" was typed. The screen cannot hide or skip this: the check is here.
  * Messages are size-limited, unknown message types are ignored, and nothing the
    client sends is ever run as code.
"""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import ui_proposals
import ui_spec
from events import APPROVAL_REQUESTED, NOTICE, UI_CHANGED

MAX_MESSAGE_CHARS = 4000
APPROVAL_TIMEOUT_SECONDS = 90.0
DEFAULT_PORT = 8765
CONFIRM_WORD = "confirm"


# ---------- approvals through the screen ----------
class WebApprover:
    """The service's approver for requests that came from the screen.

    The service publishes 'approval.requested' and then calls this object, which
    waits (in the service's thread) for the person to answer through the WebSocket.
    No answer within the timeout means no.
    """

    def __init__(self, bus, timeout: float = APPROVAL_TIMEOUT_SECONDS):
        self.timeout = timeout
        self._cond = threading.Condition()
        self._last_request = None   # (seq, typed_only) of the newest approval.requested event
        self._pending = None
        self._decision = None
        bus.subscribe(self._on_event)

    def _on_event(self, event: dict) -> None:
        if event["type"] == APPROVAL_REQUESTED:
            with self._cond:
                self._last_request = (event["seq"], bool(event["data"].get("typed_only")))

    def __call__(self, action, device, typed_only) -> bool:
        with self._cond:
            self._pending = self._last_request
            self._decision = None
            answered = self._cond.wait_for(lambda: self._decision is not None, timeout=self.timeout)
            decision = bool(self._decision) if answered else False
            self._pending = None
            self._decision = None
        return decision

    def answer(self, seq, approved, confirm_text: str = ""):
        """Returns (accepted, message). A refused answer leaves the request waiting."""
        with self._cond:
            if self._pending is None or self._pending[0] != seq:
                return False, "Nothing is waiting for that approval any more."
            _, typed_only = self._pending
            if approved and typed_only and str(confirm_text).strip().lower() != CONFIRM_WORD:
                return False, f"This one needs you to type the word '{CONFIRM_WORD}'."
            self._decision = bool(approved)
            self._cond.notify_all()
        return True, ""


# ---------- the app ----------
def allowed_hosts(port: int) -> set:
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


def allowed_origins(port: int) -> set:
    return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


def create_app(service, approver: WebApprover, token: str, port: int, ui_dir: Path = None) -> FastAPI:
    ui_dir = Path(ui_dir or ui_spec.UI_DIR)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hosts, origins = allowed_hosts(port), allowed_origins(port)
    bus = service.bus

    def token_ok(candidate) -> bool:
        return bool(candidate) and secrets.compare_digest(str(candidate), token)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in hosts:
            return JSONResponse({"error": "wrong host"}, status_code=403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return JSONResponse({"error": "wrong origin"}, status_code=403)
        if request.url.path.startswith("/api/") and not token_ok(request.headers.get("x-jarvis-token")):
            return JSONResponse({"error": "missing or wrong token"}, status_code=401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self' ws://127.0.0.1:%d ws://localhost:%d; "
            "style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'" % (port, port)
        )
        return response

    @app.get("/")
    async def index():
        return FileResponse(ui_dir / "index.html")

    @app.get("/api/info")
    async def info():
        return {
            "name": service.name,
            "protocol": 1,
            "settings": {key: _setting(key) for key in ("agent", "ui_theme", "ui_mode", "ui_adapt", "speech")},
        }

    @app.get("/api/spec")
    async def spec(request: Request):
        safe = request.query_params.get("safe") == "1"
        return await asyncio.to_thread(ui_spec.load_spec, safe)

    async def json_body(request: Request):
        """The JSON object sent, or an error response. Size-limited."""
        raw = await request.body()
        if len(raw) > ui_spec.MAX_PAYLOAD_BYTES:
            return None, JSONResponse({"ok": False, "message": "That was too large."}, status_code=413)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return None, JSONResponse({"ok": False, "message": "That was not valid JSON."}, status_code=400)
        if not isinstance(body, dict):
            return None, JSONResponse({"ok": False, "message": "Expected a JSON object."}, status_code=400)
        return body, None

    async def finish(result, what: str):
        ok, message = result[0], result[1]
        notes = result[2] if len(result) > 2 else []
        if ok:
            bus.publish(UI_CHANGED, what=what)
        return JSONResponse({"ok": ok, "message": message, "notes": notes}, status_code=200 if ok else 400)

    @app.post("/api/layout/check")
    async def layout_check(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        errors = ui_spec.check_layout_for_save(body.get("layout"))
        layout, notes = ui_spec.validate_layout(body.get("layout")) if not errors else (None, [])
        return {"ok": not errors, "errors": errors, "notes": notes, "layout": layout}

    @app.put("/api/layout")
    async def layout_save(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        return await finish(await asyncio.to_thread(ui_spec.save_user_layout, body.get("layout")), "layout")

    @app.delete("/api/layout")
    async def layout_reset():
        return await finish(await asyncio.to_thread(ui_spec.reset_user_layout), "reset")

    @app.put("/api/theme/{name}")
    async def theme_save(name: str, request: Request):
        body, error = await json_body(request)
        if error:
            return error
        return await finish(await asyncio.to_thread(ui_spec.save_user_theme, name, body.get("tokens")), "theme")

    @app.delete("/api/theme/{name}")
    async def theme_delete(name: str):
        return await finish(await asyncio.to_thread(ui_spec.delete_user_theme, name), "theme")

    @app.post("/api/proposals/sample")
    async def proposal_sample():
        ok, result = await asyncio.to_thread(lambda: service.ui_proposals.propose(**ui_proposals.sample_proposal()))
        return JSONResponse({"ok": ok, "id" if ok else "message": result}, status_code=200 if ok else 400)

    @app.post("/api/proposals/{pid}/answer")
    async def proposal_answer(pid: str, request: Request):
        body, error = await json_body(request)
        if error:
            return error
        ok, message = await asyncio.to_thread(service.ui_proposals.answer, pid, body.get("approved") is True)
        return JSONResponse({"ok": ok, "message": message}, status_code=200 if ok else 400)

    @app.get("/api/modules")
    async def modules_list():
        return {"modules": await asyncio.to_thread(service.modules.status), "notes": service.modules.notes}

    @app.get("/api/modules/{key}/data")
    async def module_data(key: str):
        return await asyncio.to_thread(service.modules.data, key)

    @app.post("/api/modules/{key}/enable")
    async def module_enable(key: str):
        # Only modules that need no approval can be turned on from the screen; the others go through the chat.
        ok, message = await asyncio.to_thread(service.add_module, key, False)
        return JSONResponse({"ok": ok, "message": message}, status_code=200 if ok else 400)

    # ----- first-run setup (the screen sends answers, a shuffle number and what to keep; layouts are made here) -----
    def _seed_locks(body):
        seed = body.get("seed", 0)
        seed = seed if isinstance(seed, int) and not isinstance(seed, bool) and 0 <= seed <= 1_000_000 else 0
        return seed, body.get("locks") if isinstance(body.get("locks"), dict) else {}

    @app.get("/api/onboarding")
    async def onboarding_info():
        return service.setup_info()

    @app.post("/api/onboarding/answers")
    async def onboarding_answers(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        return await asyncio.to_thread(service.setup_answers, body)

    @app.post("/api/onboarding/previews")
    async def onboarding_previews(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        seed, locks = _seed_locks(body)
        return await asyncio.to_thread(service.setup_previews, seed, locks)

    @app.post("/api/onboarding/apply")
    async def onboarding_apply(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        seed, locks = _seed_locks(body)
        ok, message = await asyncio.to_thread(service.setup_apply, seed, locks, body.get("index"))
        return JSONResponse({"ok": ok, "message": message}, status_code=200 if ok else 400)

    @app.post("/api/onboarding/skip")
    async def onboarding_skip():
        await asyncio.to_thread(service.setup_skip)
        return {"ok": True}

    # ----- looking around this computer: pick, scan, review, then save (nothing is saved before the review) -----
    @app.get("/api/scan")
    async def scan_info():
        return service.scan_info()

    @app.post("/api/scan/start")
    async def scan_start(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        categories = body.get("categories") if isinstance(body.get("categories"), list) else []
        return await asyncio.to_thread(service.scan_start, [c for c in categories if isinstance(c, str)])

    @app.post("/api/scan/commit")
    async def scan_commit(request: Request):
        body, error = await json_body(request)
        if error:
            return error
        return await asyncio.to_thread(service.scan_commit, body.get("keep"))

    @app.post("/api/scan/cancel")
    async def scan_cancel():
        await asyncio.to_thread(service.scan_cancel)
        return {"ok": True}

    @app.get("/api/history")
    async def history_list():
        return {"points": await asyncio.to_thread(ui_spec.list_history)}

    @app.post("/api/history/{point_id}/restore")
    async def history_restore(point_id: str):
        return await finish(await asyncio.to_thread(ui_spec.restore_history, point_id), "restore")

    @app.post("/api/settings")
    async def change_setting(request: Request):
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"ok": False, "message": "That was not valid JSON."}, status_code=400)
        key, value = (body.get("key"), body.get("value")) if isinstance(body, dict) else (None, None)
        ok, message = ui_spec.check_setting(key, value)
        if not ok:
            return JSONResponse({"ok": False, "message": message}, status_code=400)
        await asyncio.to_thread(service.change_setting, key, value)
        return {"ok": True}

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if websocket.headers.get("host", "") not in hosts or (origin is not None and origin not in origins) \
                or not token_ok(websocket.query_params.get("token")):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        unsubscribe = bus.subscribe(lambda event: loop.call_soon_threadsafe(queue.put_nowait, event))
        try:
            since = int(websocket.query_params.get("since", "0"))
        except ValueError:
            since = 0
        last_sent = since
        for event in bus.history(since):           # what the client missed
            await websocket.send_text(json.dumps(event, ensure_ascii=False, default=str))
            last_sent = event["seq"]

        async def pump():
            nonlocal last_sent
            while True:
                event = await queue.get()
                if event["seq"] <= last_sent:       # already sent in the replay
                    continue
                last_sent = event["seq"]
                await websocket.send_text(json.dumps(event, ensure_ascii=False, default=str))

        tasks = set()

        async def run_request(text):
            await asyncio.to_thread(service.handle, text, "ui")

        pump_task = asyncio.create_task(pump())
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                kind = message.get("type")
                if kind == "message":
                    text = message.get("text")
                    if not isinstance(text, str) or not text.strip():
                        continue
                    if len(text) > MAX_MESSAGE_CHARS:
                        bus.publish(NOTICE, text=f"That message is too long (the limit is {MAX_MESSAGE_CHARS} characters).")
                        continue
                    task = asyncio.create_task(run_request(text))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                elif kind == "approval.answer":
                    accepted, note = approver.answer(message.get("seq"), message.get("approved") is True,
                                                     message.get("confirm_text", ""))
                    if not accepted:
                        bus.publish(NOTICE, text=note)
                # any other message type is ignored (tolerant protocol)
        except WebSocketDisconnect:
            pass
        finally:
            pump_task.cancel()
            unsubscribe()

    def _setting(key):
        import settings

        return settings.get(key)

    if (ui_dir).is_dir():
        app.mount("/ui", StaticFiles(directory=str(ui_dir)), name="ui")
    return app


# ---------- running it ----------
def find_port(preferred: int = DEFAULT_PORT) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise OSError("No free port was found between %d and %d." % (preferred, preferred + 19))


def start_in_thread(service, approver: WebApprover, preferred_port: int = DEFAULT_PORT):
    """Start the server in a background thread. Returns (url_with_token, stop_function)."""
    import uvicorn

    port = find_port(preferred_port)
    token = secrets.token_urlsafe(24)
    app = create_app(service, approver, token, port)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="jarvis-web")
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline and thread.is_alive():
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("The web server did not start. Run  pip install fastapi \"uvicorn[standard]\"  and try again.")

    def stop():
        server.should_exit = True

    return f"http://127.0.0.1:{port}/?token={token}", stop


EDGE_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def open_window(url: str) -> str:
    """Open the screen as an app window in Edge, or in the default browser. Returns what was used."""
    if sys.platform.startswith("win"):
        for path in EDGE_PATHS:
            if os.path.exists(path):
                try:
                    subprocess.Popen([path, f"--app={url}"])
                    return "Edge app window"
                except OSError:
                    break
    webbrowser.open(url)
    return "your default browser"

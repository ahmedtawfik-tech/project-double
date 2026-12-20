"""Local dashboard server (standard library only).

Serves the same static page that is published, but with a live engine behind
it: /snapshot.json is generated on each request and /api/control can run,
pause, step, reset or accept a reviewed strategy change.

Nothing here talks to a broker. There is no order endpoint of any kind.
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from .config import Config
from .data import DataError, parse_csv_text
from .desk import Desk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "docs")
IMPORT_DIR = os.path.join(ROOT, "data", "imports")


class DeskState:
    def __init__(self, desk: Desk, tick_seconds: float = 0.05, snapshot_path: Optional[str] = None,
                 publish_every: float = 60.0) -> None:
        self.desk = desk
        self.tick = tick_seconds
        self.lock = threading.Lock()
        self.snapshot_path = snapshot_path
        self.publish_every = publish_every
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        last_write = 0.0
        while not self.stop.is_set():
            with self.lock:
                if self.desk.engine.running:
                    self.desk.step(1)
            now = time.time()
            if self.snapshot_path and now - last_write >= self.publish_every:
                last_write = now
                try:
                    with self.lock:
                        self.desk.write_snapshot(self.snapshot_path)
                except Exception:
                    pass
            time.sleep(self.tick)


def make_handler(state: DeskState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ProjectDouble/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # quieter console
            if "/healthz" not in (args[0] if args else ""):
                print("[desk] " + fmt % args)

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, payload: Dict[str, Any]) -> None:
            self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _file(self, name: str, ctype: str) -> None:
            path = os.path.join(WEB_DIR, name)
            if not os.path.exists(path):
                self._json(404, {"error": "not found: %s" % name})
                return
            with open(path, "rb") as fh:
                self._send(200, fh.read(), ctype)

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                return self._file("index.html", "text/html; charset=utf-8")
            if path == "/app.js":
                return self._file("app.js", "application/javascript; charset=utf-8")
            if path == "/snapshot.json":
                with state.lock:
                    payload = state.desk.snapshot()
                return self._json(200, payload)
            if path == "/api/journal.csv":
                with state.lock:
                    csv_text = state.desk.engine.journal_csv()
                return self._send(200, ("\ufeff" + csv_text).encode("utf-8"), "text/csv; charset=utf-8")
            if path == "/healthz":
                return self._json(200, {"ok": True, "running": state.desk.engine.running,
                                        "cursor": state.desk.engine.cursor})
            return self._json(404, {"error": "unknown path"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                return self._json(400, {"error": "invalid JSON"})
            path = self.path.split("?")[0]
            if path == "/api/control":
                return self._control(body)
            if path == "/api/import":
                return self._import(body)
            return self._json(404, {"error": "unknown path"})

        def _control(self, body: Dict[str, Any]) -> None:
            action = str(body.get("action", "")).lower()
            with state.lock:
                engine = state.desk.engine
                if action == "noop":
                    return self._json(200, {"ok": True, "running": engine.running})
                if action == "run":
                    if engine.finished:
                        return self._json(409, {"error": "انتهت الجلسة؛ أعد التعيين أولًا."})
                    engine.running = True
                    return self._json(200, {"ok": True, "running": True})
                if action == "pause":
                    engine.running = False
                    return self._json(200, {"ok": True, "running": False})
                if action == "step":
                    engine.running = False
                    engine.step()
                    return self._json(200, {"ok": True, "cursor": engine.cursor})
                if action == "reset":
                    state.desk.reset()
                    return self._json(200, {"ok": True, "reset": True})
                if action == "accept_improve":
                    proposal = state.desk._cache.get("improve") or {}
                    changes = proposal.get("set") or {}
                    if not changes:
                        return self._json(409, {"error": "لا يوجد مقترح مقبول للمراجعة."})
                    ok, problems = state.desk.config.apply_strategy(changes)
                    if not ok:
                        return self._json(400, {"error": "; ".join(problems)})
                    state.desk.reset()
                    return self._json(200, {"ok": True, "applied": changes,
                                            "version": state.desk.config.strategy.get("version")})
                return self._json(400, {"error": "unknown action: %s" % action})

        def _import(self, body: Dict[str, Any]) -> None:
            name = str(body.get("filename") or "upload.csv")
            content = body.get("content") or ""
            try:
                dataset = parse_csv_text(content, name)
            except DataError as exc:
                return self._json(400, {"error": str(exc), "problems": exc.problems})
            os.makedirs(IMPORT_DIR, exist_ok=True)
            safe = os.path.basename(name).replace("\\", "_")
            with open(os.path.join(IMPORT_DIR, safe), "w", encoding="utf-8") as fh:
                fh.write(content)
            with state.lock:
                state.desk.dataset = dataset
                state.desk.reset()
            return self._json(200, {"ok": True, "symbols": dataset.symbols(),
                                    "bars": dataset.total_bars()})

    return Handler


def serve(desk: Desk, host: str = "127.0.0.1", port: int = 8000, tick: float = 0.05,
          snapshot_path: Optional[str] = None, publish_every: float = 60.0) -> None:
    state = DeskState(desk, tick_seconds=tick, snapshot_path=snapshot_path,
                      publish_every=publish_every)
    state.start()
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    print("PROJECT DOUBLE dashboard: http://%s:%d/  (DEMO · SIMULATED)" % (host, port))
    print("Press Ctrl+C to stop. No broker connection exists in this program.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        state.stop.set()
        httpd.server_close()

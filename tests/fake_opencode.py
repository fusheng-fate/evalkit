"""假的 opencode 服务端。

存在的意义：让客户端的异步等待、SSE 解析、请求体兼容、以及整条编排链路
**在真实二进制到位之前就能被测到**。二进制一到，换 base_url 即可。
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

ReplyBuilder = Callable[[Path | None], str]


class FakeOpencode:
    def __init__(
        self,
        reply_builder: ReplyBuilder,
        *,
        reject_parts: bool = False,
        never_idle: bool = False,
        delay: float = 0.05,
    ) -> None:
        self.reply_builder = reply_builder
        self.reject_parts = reject_parts
        self.never_idle = never_idle
        self.delay = delay
        self.events: queue.Queue[dict] = queue.Queue()
        self.sessions: dict[str, Path | None] = {}
        self.calls: list[str] = []
        self._counter = 0
        self._httpd: ThreadingHTTPServer | None = None

    # ---------------------------------------------------------- 生命周期

    def start(self) -> "FakeOpencode":
        app = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args: object) -> None:  # 静音
                return

            def do_GET(self) -> None:
                app._handle(self, "GET")

            def do_POST(self) -> None:
                app._handle(self, "POST")

            def do_DELETE(self) -> None:
                app._handle(self, "DELETE")

            # --- 工具方法
            def send_json(self, code: int, payload: object) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def send_empty(self, code: int) -> None:
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def read_json(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if not raw:
                    return {}
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return {}
                return parsed if isinstance(parsed, dict) else {}

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @property
    def url(self) -> str:
        assert self._httpd is not None
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    # ---------------------------------------------------------- 路由

    def _handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        path = h.path.split("?")[0]  # type: ignore[attr-defined]
        self.calls.append(f"{method} {path}")

        if method == "GET":
            if path == "/api/info":
                return h.send_json(200, {"version": "fake-1", "ready": True})  # type: ignore[attr-defined]
            if path == "/api/event":
                return self._sse(h)
            if path == "/api/session/active":
                return h.send_json(200, {"sessions": list(self.sessions)})  # type: ignore[attr-defined]
            m = re.fullmatch(r"/api/session/([^/]+)/message", path)
            if m:
                return h.send_json(200, self._messages(m.group(1)))  # type: ignore[attr-defined]
            m = re.fullmatch(r"/api/session/([^/]+)/context", path)
            if m:
                return h.send_json(200, {"messages": []})  # type: ignore[attr-defined]
            m = re.fullmatch(r"/api/session/([^/]+)", path)
            if m:
                return h.send_json(200, {"id": m.group(1)})  # type: ignore[attr-defined]

        if method == "POST":
            if path == "/api/session":
                body = h.read_json()  # type: ignore[attr-defined]
                sid = f"ses_{self._counter}"
                self._counter += 1
                location = body.get("location") or {}
                directory = location.get("directory") if isinstance(location, dict) else None
                self.sessions[sid] = Path(directory) if directory else None
                return h.send_json(200, {"id": sid})  # type: ignore[attr-defined]

            m = re.fullmatch(r"/api/session/([^/]+)/prompt", path)
            if m:
                body = h.read_json()  # type: ignore[attr-defined]
                if self.reject_parts and "parts" in body:
                    return h.send_json(422, {"error": "parts unsupported"})  # type: ignore[attr-defined]
                if "parts" not in body and "text" not in body:
                    return h.send_json(400, {"error": "missing text"})  # type: ignore[attr-defined]
                self._schedule(m.group(1))
                return h.send_json(200, {"queued": True})  # type: ignore[attr-defined]

            m = re.fullmatch(r"/api/session/([^/]+)/(agent|model|compact|abort)", path)
            if m:
                return h.send_empty(204)  # type: ignore[attr-defined]

        if method == "DELETE":
            m = re.fullmatch(r"/api/session/([^/]+)", path)
            if m:
                self.sessions.pop(m.group(1), None)
                return h.send_empty(204)  # type: ignore[attr-defined]

        h.send_json(404, {"error": "not found", "path": path})  # type: ignore[attr-defined]

    def _schedule(self, session_id: str) -> None:
        def emit() -> None:
            time.sleep(self.delay)
            self.events.put(
                {
                    "type": "message.part.delta",
                    "properties": {"sessionID": session_id, "delta": "生成中…"},
                }
            )
            if self.never_idle:
                return
            time.sleep(0.02)
            self.events.put(
                {
                    "type": "session.status",
                    "properties": {"sessionID": session_id, "status": {"type": "idle"}},
                }
            )

        threading.Thread(target=emit, daemon=True).start()

    def _sse(self, h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)  # type: ignore[attr-defined]
        h.send_header("Content-Type", "text/event-stream")  # type: ignore[attr-defined]
        h.send_header("Connection", "close")  # type: ignore[attr-defined]
        h.end_headers()  # type: ignore[attr-defined]
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                event = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                h.wfile.write(b"data: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n")  # type: ignore[attr-defined]
                h.wfile.flush()  # type: ignore[attr-defined]
            except OSError:
                return
            if event.get("type") == "session.status":
                return

    def _messages(self, session_id: str) -> dict:
        directory = self.sessions.get(session_id)
        try:
            text = self.reply_builder(directory)
        except Exception as exc:  # noqa: BLE001 - 假服务端不该掩盖测试问题
            text = f"[fake builder error] {exc}"
        return {
            "messages": [
                {
                    "info": {"role": "assistant"},
                    "parts": [{"type": "text", "text": text}],
                }
            ]
        }

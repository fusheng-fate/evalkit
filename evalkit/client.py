"""opencode 瘦客户端。

只有一个前提要记住：**`prompt` 是异步的**——返回的是「已入队」，不是「已完成」。
等它跑完必须靠事件流，而官方把 `/api/experimental/session/{id}/wait` 标注为
「可能无兼容性保证」，所以这里不用它，改用 SSE + 轮询兜底。

因为接口会随版本漂移，做了三层防御：
1. 所有端点路径集中在方法里，改版本只改一处；
2. 响应解析全部走「形状容错」的递归提取，不假设字段名；
3. `prompt` 请求体先试 parts 形式，被拒再试 text 形式。
"""

from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Iterator

from .errors import UpstreamError, UpstreamTimeout, UpstreamUnavailable

# 触发「这一轮结束了」的事件类型
_TERMINAL_TYPES = {
    "session.idle",
    "session.status",
    "session.next.step.ended",
    "session.execution.ended",
}
_ERROR_TYPES = {"session.error", "session.execution.error", "error"}
# 这些块不是正文，拼文本时要跳过
_SKIP_BLOCK_TYPES = {"reasoning", "thinking", "step-start", "step-finish", "snapshot"}


def _walk(node: Any) -> Iterator[Any]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def find_session_id(payload: Any) -> str:
    for obj in _walk(payload):
        for key in ("id", "sessionID", "sessionId", "session_id"):
            value = obj.get(key)
            if isinstance(value, str) and value:
                return value
    raise UpstreamError(f"响应中找不到 session id: {str(payload)[:300]}")


def extract_text(payload: Any) -> str:
    """把任意形状的消息体拼成纯文本。不假设 parts[].text 这种结构一定对得上。"""
    chunks: list[str] = []
    for obj in _walk(payload):
        block_type = obj.get("type")
        if isinstance(block_type, str) and block_type in _SKIP_BLOCK_TYPES:
            continue
        text = obj.get("text")
        if isinstance(text, str) and text.strip():
            chunks.append(text)
    deduped: list[str] = []
    for chunk in chunks:
        if not deduped or deduped[-1] != chunk:
            deduped.append(chunk)
    return "\n".join(deduped).strip()


def _event_type(payload: Any) -> str:
    if isinstance(payload, dict) and isinstance(payload.get("type"), str):
        return payload["type"]
    return ""


def _event_session(payload: Any) -> str | None:
    for obj in _walk(payload):
        for key in ("sessionID", "sessionId", "session_id"):
            value = obj.get(key)
            if isinstance(value, str) and value:
                return value
    return None


def _is_terminal(payload: Any) -> bool:
    event = _event_type(payload)
    if event in _ERROR_TYPES:
        return True
    if event not in _TERMINAL_TYPES:
        return False
    if event != "session.status":
        return True
    for obj in _walk(payload):
        status = obj.get("status")
        if isinstance(status, dict) and status.get("type") in {"idle", "error", "aborted"}:
            return True
        if isinstance(status, str) and status in {"idle", "error", "aborted"}:
            return True
    return False


def iter_sse(resp: Any) -> Iterator[Any]:
    """解析 SSE 流，逐个产出事件 JSON。"""
    buf: list[str] = []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if buf:
                chunk, buf = "\n".join(buf), []
                try:
                    yield json.loads(chunk)
                except json.JSONDecodeError:
                    continue
            continue
        if line.startswith(":") or not line.startswith("data:"):
            continue
        buf.append(line[5:].strip())
    if buf:
        try:
            yield json.loads("\n".join(buf))
        except json.JSONDecodeError:
            pass


class OpencodeClient:
    def __init__(self, base_url: str, timeout: float = 60.0, poll_interval: float = 0.5) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.poll_interval = poll_interval

    # ------------------------------------------------------------ 底层

    def _open(self, method: str, path: str, body: Any = None, timeout: float | None = None):
        url = f"{self.base_url}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json, text/event-stream")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            return urllib.request.urlopen(req, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code >= 500:
                raise UpstreamError(f"opencode 返回 {exc.code}: {text[:400]}") from None
            if exc.code in (404, 503):
                raise UpstreamUnavailable(f"opencode 返回 {exc.code}: {text[:200]}") from None
            raise UpstreamError(f"opencode 返回 {exc.code}: {text[:400]}") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise UpstreamUnavailable(f"连不上 {url}: {reason}") from None

    def _call(self, method: str, path: str, body: Any = None, timeout: float | None = None) -> Any:
        with self._open(method, path, body, timeout) as resp:
            raw = resp.read()
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return raw.decode("utf-8", "replace")

    # ------------------------------------------------------------ 接口

    def info(self) -> Any:
        return self._call("GET", "/api/info", timeout=5.0)

    def healthy(self) -> bool:
        try:
            self.info()
            return True
        except Exception:  # noqa: BLE001 - 健康检查不抛
            return False

    def create_session(self, directory: str | None = None) -> str:
        body: dict[str, Any] = {}
        if directory:
            body["location"] = {"directory": directory}
        return find_session_id(self._call("POST", "/api/session", body))

    def set_agent(self, session_id: str, agent: str) -> None:
        self._call("POST", f"/api/session/{session_id}/agent", {"agent": agent})

    def set_model(self, session_id: str, model: str | dict[str, Any]) -> None:
        body = {"model": model} if isinstance(model, str) else dict(model)
        self._call("POST", f"/api/session/{session_id}/model", body)

    def prompt(self, session_id: str, text: str, extra: dict[str, Any] | None = None) -> Any:
        path = f"/api/session/{session_id}/prompt"
        candidates: list[dict[str, Any]] = [
            {"parts": [{"type": "text", "text": text}]},
            {"text": text},
        ]
        last_error: Exception | None = None
        for body in candidates:
            if extra:
                body.update(extra)
            try:
                return self._call("POST", path, body)
            except UpstreamError as exc:
                # 只有请求体格式不被接受时才换一种试；5xx 直接上抛
                if "返回 4" in str(exc):
                    last_error = exc
                    continue
                raise
        raise last_error or UpstreamError("prompt 请求失败")

    def messages(self, session_id: str) -> Any:
        return self._call("GET", f"/api/session/{session_id}/message")

    def context(self, session_id: str) -> Any:
        return self._call("GET", f"/api/session/{session_id}/context")

    def active(self) -> Any:
        return self._call("GET", "/api/session/active", timeout=10.0)

    def compact(self, session_id: str) -> Any:
        return self._call("POST", f"/api/session/{session_id}/compact", {})

    def delete(self, session_id: str) -> None:
        try:
            self._call("DELETE", f"/api/session/{session_id}", timeout=15.0)
        except Exception:  # noqa: BLE001 - 清理失败不影响主流程
            pass

    def abort(self, session_id: str) -> None:
        """尽力而为：不同版本路径不同，全部失败也不抛。"""
        for path in (
            f"/api/session/{session_id}/abort",
            f"/api/session/{session_id}/interrupt",
        ):
            try:
                self._call("POST", path, {}, timeout=10.0)
                return
            except Exception:  # noqa: BLE001
                continue

    def text(self, session_id: str) -> str:
        return extract_text(self.messages(session_id))

    # ------------------------------------------------------------ 等待

    def wait(
        self,
        session_id: str,
        timeout: float | None = None,
        should_cancel: callable | None = None,
    ) -> None:
        """阻塞直到 agent 停下。超时抛 UpstreamTimeout。"""
        deadline = time.monotonic() + (timeout or self.timeout)
        try:
            self._wait_events(session_id, deadline, should_cancel)
        except UpstreamUnavailable:
            self._wait_poll(session_id, deadline, should_cancel)

    def _wait_events(
        self, session_id: str, deadline: float, should_cancel: callable | None
    ) -> None:
        events: queue.Queue[tuple[str, Any]] = queue.Queue()
        holder: dict[str, Any] = {}

        def reader() -> None:
            try:
                resp = self._open("GET", "/api/event", timeout=None)
                holder["resp"] = resp
                with resp:
                    for payload in iter_sse(resp):
                        events.put(("event", payload))
                events.put(("end", None))
            except BaseException as exc:  # noqa: BLE001 - 交给主线程判断
                events.put(("error", exc))

        threading.Thread(target=reader, daemon=True, name=f"sse-{session_id}").start()
        try:
            while True:
                if should_cancel and should_cancel():
                    self.abort(session_id)
                    raise UpstreamError("任务已取消")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise UpstreamTimeout(f"等待会话超时（{session_id}）")
                try:
                    kind, payload = events.get(timeout=min(remaining, 1.0))
                except queue.Empty:
                    continue
                if kind == "error":
                    raise UpstreamUnavailable(f"事件流中断: {payload}")
                if kind == "end":
                    raise UpstreamUnavailable("事件流提前结束")
                sid = _event_session(payload)
                if sid is not None and sid != session_id:
                    continue
                if _event_type(payload) in _ERROR_TYPES:
                    raise UpstreamError(f"会话报错: {str(payload)[:400]}")
                if _is_terminal(payload):
                    return
        finally:
            resp = holder.get("resp")
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass

    def _wait_poll(
        self, session_id: str, deadline: float, should_cancel: callable | None
    ) -> None:
        """事件流不可用时的兜底。用子串匹配而不是假设响应结构。"""
        saw_running = False
        while True:
            if should_cancel and should_cancel():
                self.abort(session_id)
                raise UpstreamError("任务已取消")
            if time.monotonic() > deadline:
                raise UpstreamTimeout(f"等待会话超时（{session_id}）")
            try:
                running = session_id in json.dumps(self.active(), ensure_ascii=False)
            except Exception:  # noqa: BLE001
                running = False
            if running:
                saw_running = True
            elif saw_running:
                return
            time.sleep(self.poll_interval)

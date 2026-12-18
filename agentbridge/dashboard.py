"""Dashboard state tracking and FastAPI routes."""

import asyncio
import json
import logging
import re
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from .attribution import project_metadata
from .config import default_chat_model, session_log_dir
from .models import available_models
from .tracing import RequestTrace

logger = logging.getLogger(__name__)
_REQUEST_ID_PATTERN = re.compile(
    r"(?:chatcmpl-[a-f0-9]{8,32}|agentrun-[a-f0-9]{32}|(?:img|embed|batch)-[a-f0-9]{12})"
)


# ---------------------------------------------------------------------------
# In-memory state
# ---------------------------------------------------------------------------

class _ActiveRequest:
    """Tracks a single in-flight request."""

    __slots__ = (
        "request_id",
        "model",
        "start_time",
        "messages",
        "buffered_text",
        "trace",
        "metadata",
        "_subscribers",
    )

    def __init__(
        self,
        request_id: str,
        model: str,
        messages: list[dict] | None = None,
        trace: RequestTrace | None = None,
        metadata: dict | None = None,
    ):
        self.request_id = request_id
        self.model = model
        self.start_time = time.monotonic()
        self.messages = messages or []
        self.buffered_text = ""
        self.trace = trace
        self.metadata = trace.dashboard if trace else metadata or {}
        self._subscribers: list[asyncio.Queue] = []

    def to_dict(self) -> dict:
        live_only = self.request_id.startswith(("batch-", "img-", "embed-"))
        return {
            "request_id": self.request_id,
            "model": self.model,
            "dashboard": dict(self.metadata),
            "elapsed_s": round(time.monotonic() - self.start_time, 2),
            "messages": self.messages,
            "buffered_text": self.buffered_text,
            "timeline": self.trace.snapshot() if self.trace else None,
            "stream": self.trace.stream if self.trace else not live_only,
            "has_log": self.trace.operation == "chat" if self.trace else not live_only,
        }


class DashboardState:
    """Tracks active requests so the dashboard can display them and stream tokens."""

    def __init__(self):
        self._active: dict[str, _ActiveRequest] = {}
        self.recent_runs: deque[dict] = deque(maxlen=20)
        self._change_event = asyncio.Event()
        self._pool_change_event = asyncio.Event()

    def _notify(self) -> None:
        """Signal that the active requests list has changed."""
        self._change_event.set()

    def notify_pool_change(self) -> None:
        """Signal that pool status has changed."""
        self._pool_change_event.set()

    async def wait_for_pool_change(self, timeout: float = 5.0) -> None:
        """Wait for a pool change notification or timeout, then clear the event."""
        self._pool_change_event.clear()
        try:
            await asyncio.wait_for(self._pool_change_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass

    async def wait_for_change(self, timeout: float = 2.0) -> None:
        """Wait for a change notification or timeout, then clear the event."""
        self._change_event.clear()
        try:
            await asyncio.wait_for(self._change_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass

    def request_started(
        self,
        request_id: str,
        model: str,
        messages: list[dict] | None = None,
        trace: RequestTrace | None = None,
        metadata: dict | None = None,
    ) -> None:
        self._active[request_id] = _ActiveRequest(
            request_id,
            model,
            messages=messages,
            trace=trace,
            metadata=metadata,
        )
        self._notify()

    @asynccontextmanager
    async def live_request(
        self, http_request: Request | None, model: str, operation: str,
        *, requested_model: str | None = None, request_id: str | None = None,
    ):
        """Show the operation and project only while a private request runs."""
        prefix = {"Batch": "batch", "Embedding": "embed", "Image": "img"}[operation]
        request_id = request_id or f"{prefix}-{uuid4().hex[:12]}"
        metadata = await project_metadata(http_request)
        metadata["operation"] = operation
        if requested_model and requested_model != model:
            metadata["requested_model"] = requested_model
        self.request_started(
            request_id, model, metadata=metadata,
            messages=[{"role": "user", "content": "[image generation request]"}]
            if operation == "Image" else [],
        )
        try:
            yield
        except BaseException as exc:
            self.request_errored(request_id, type(exc).__name__)
            raise
        else:
            self.request_completed(request_id)

    def retain_run(self, trace: RequestTrace, model: str) -> None:
        """Keep a bounded, metadata-only Monitor history for ephemeral agent runs."""
        self.recent_runs.appendleft({
            "request_id": trace.request_id,
            "model": model,
            "dashboard": dict(trace.dashboard),
            "timestamp": datetime.fromtimestamp(trace.started_at / 1e9, timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "duration_ms": (trace.end or 0) // 1_000_000,
            "error": {
                "failed": "Agent run failed",
                "timeout": "Agent run timed out",
                "cancelled": "Agent run cancelled",
            }.get(trace.outcome),
            "is_active": False,
            "has_log": False,
            "timeline": trace.snapshot(),
        })

    def chunk_received(self, request_id: str, text: str) -> None:
        req = self._active.get(request_id)
        if req is None:
            return
        req.buffered_text += text
        msg = {"type": "chunk", "text": text}
        for q in req._subscribers:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass  # Drop for slow consumers

    def request_completed(self, request_id: str) -> None:
        req = self._active.pop(request_id, None)
        if req is None:
            return
        for q in req._subscribers:
            try:
                q.put_nowait({"type": "done"})
            except asyncio.QueueFull:
                # Completion must reach slow consumers so they can load the saved response.
                q.get_nowait()
                q.put_nowait({"type": "done"})
        self._notify()

    def request_errored(self, request_id: str, error: str) -> None:
        req = self._active.pop(request_id, None)
        if req is None:
            return
        for q in req._subscribers:
            try:
                q.put_nowait({"type": "error", "error": error})
            except asyncio.QueueFull:
                q.get_nowait()
                q.put_nowait({"type": "error", "error": error})
        self._notify()

    def get_active_requests(self) -> list[dict]:
        return [r.to_dict() for r in self._active.values()]

    def active_request_count(self) -> int:
        """Return the number of requests currently tracked as in flight."""
        return len(self._active)

    def subscribe(self, request_id: str, *, offset: int | None = None) -> asyncio.Queue | None:
        req = self._active.get(request_id)
        if req is None:
            return None
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        req._subscribers.append(q)
        if offset is not None:
            backlog = req.buffered_text[max(0, offset):]
            if backlog:
                q.put_nowait({"type": "chunk", "text": backlog})
        return q

    def unsubscribe(self, request_id: str, queue: asyncio.Queue) -> None:
        req = self._active.get(request_id)
        if req is None:
            return
        try:
            req._subscribers.remove(queue)
        except ValueError:
            pass


# ---------------------------------------------------------------------------
# Route helpers
# ---------------------------------------------------------------------------

def _sse_data_lines(text: str) -> str:
    """Return text formatted as SSE data lines."""
    if "\n" in text:
        return "\n".join(f"data: {line}" for line in text.split("\n"))
    return f"data: {text}"


def _validate_request_id(request_id: str) -> None:
    """Reject malformed request IDs before constructing filesystem paths."""
    if _REQUEST_ID_PATTERN.fullmatch(request_id) is None:
        raise HTTPException(status_code=400, detail="Invalid request ID")


DASHBOARD_ASSETS_DIR = Path(__file__).parent / "static" / "dashboard"
BRAND_ASSETS_DIR = Path(__file__).parent / "static" / "brand"
_BRAND_ASSET_MEDIA_TYPES = {
    "favicon.ico": "image/x-icon",
    "favicon.svg": "image/svg+xml",
    "favicon-16.png": "image/png",
    "favicon-32.png": "image/png",
    "favicon-48.png": "image/png",
    "apple-touch-icon.png": "image/png",
    "android-chrome-192.png": "image/png",
    "android-chrome-512.png": "image/png",
    "site.webmanifest": "application/manifest+json",
}


def _brand_asset_response(filename: str) -> FileResponse:
    """Return one allowlisted packaged brand asset."""
    media_type = _BRAND_ASSET_MEDIA_TYPES.get(filename)
    if media_type is None:
        raise HTTPException(status_code=404, detail="Brand asset not found")
    return FileResponse(
        BRAND_ASSETS_DIR / filename,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


def _parse_log_file(path: Path) -> dict | None:
    """Parse a session log file (JSON format) into a structured dict.

    Returns dict with session data or None if the file cannot be parsed.
    Only accepts dicts with a ``request_id`` key (skips attachment manifests, etc.).
    """
    try:
        with open(path) as f:
            data = json.load(f)
        if not isinstance(data, dict) or "request_id" not in data:
            return None
        return data
    except (OSError, json.JSONDecodeError):
        return None


def _get_recent_logs(limit: int = 20) -> list[dict]:
    """Read recent session log files, newest first."""
    if limit <= 0:
        return []
    log_dir = session_log_dir()
    if not log_dir.exists():
        return []

    def _mtime(f: Path) -> float:
        try:
            return f.stat().st_mtime
        except OSError:
            return 0.0

    log_files = sorted(
        log_dir.glob("*.json"),
        key=_mtime,
        reverse=True,
    )

    results = []
    for path in log_files:
        parsed = _parse_log_file(path)
        if parsed is not None:
            results.append(parsed)
            if len(results) >= limit:
                break

    return results


def _summary(log: dict) -> dict:
    """Bound the list payload. Messages, responses and tracebacks stay in detail."""
    def fields(key: str) -> dict:
        return log[key] if isinstance(log.get(key), dict) else {}

    messages = log.get("messages") or []
    prompt = next((msg.get("content") for msg in reversed(messages)
                   if isinstance(msg, dict) and msg.get("role") == "user"), "")
    files = log.get("attachments") or []
    if not prompt and files and isinstance(files[0], dict):
        prompt = files[0].get("filename")
    timeline = fields("timeline").get("entries") or []
    cancelled = any(isinstance(row, dict) and row.get("stage") == "finished"
                    and row.get("outcome") == "cancelled" for row in timeline)
    usage = fields("usage")
    return {
        "request_id": log["request_id"],
        "model": log.get("model"),
        "dashboard": fields("dashboard"),
        "timestamp": log.get("timestamp"),
        "duration_ms": fields("timing").get("duration_ms", log.get("duration_ms")),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cached_input_tokens": usage.get("cached_input_tokens"),
        "error": str(log["error"])[:240] if log.get("error") else None,
        "cancelled": cancelled,
        "preview": str(prompt or "").strip()[:512],
    }


class History:
    """Cache only summaries of saved requests, shared by connected dashboards."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cache: dict[Path, tuple[int, dict]] = {}

    def read(self) -> dict[str, dict]:
        with self.lock:
            current = {}
            rows = {}
            for path in session_log_dir().glob("*.json"):
                try:
                    if path.is_symlink() or not _REQUEST_ID_PATTERN.fullmatch(path.stem):
                        continue
                    modified = path.stat().st_mtime_ns
                    stamp, row = self.cache.get(path, (None, None))
                    if stamp != modified:
                        log = _parse_log_file(path)
                        if log is None or log["request_id"] != path.stem:
                            continue
                        row = _summary(log)
                    current[path] = (modified, row)
                    rows[path.stem] = row
                except (OSError, ValueError, TypeError, KeyError, IndexError):
                    continue
            self.cache = current
            return rows


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------

def create_dashboard_router(
    state: DashboardState,
    pool_status_fn: Callable[[], dict],
    *,
    capacity_fn: Callable[[], dict] | None = None,
    alias_targets_fn: Callable | None = None,
    retention: int | None = None,
) -> APIRouter:
    """Create and return a dashboard APIRouter.

    Args:
        state: DashboardState instance for tracking active requests.
        pool_status_fn: Callable returning pool status dict with keys
            'size' and 'in_use'.
    """
    router = APIRouter()

    @router.get("/dashboard/brand/{filename}")
    async def dashboard_brand_asset(filename: str):
        """Serve the small packaged asset set used by dashboard chrome."""
        return _brand_asset_response(filename)

    @router.get("/favicon.ico", include_in_schema=False)
    @router.get("/favicon.svg", include_in_schema=False)
    @router.get("/favicon-16.png", include_in_schema=False)
    @router.get("/favicon-32.png", include_in_schema=False)
    @router.get("/favicon-48.png", include_in_schema=False)
    @router.get("/apple-touch-icon.png", include_in_schema=False)
    @router.get("/android-chrome-192.png", include_in_schema=False)
    @router.get("/android-chrome-512.png", include_in_schema=False)
    @router.get("/site.webmanifest", include_in_schema=False)
    async def root_brand_asset(request: Request):
        """Serve brand assets from their conventional browser locations."""
        return _brand_asset_response(Path(request.url.path).name)

    @router.get("/dashboard", include_in_schema=False)
    @router.get("/dashboard/insights", include_in_schema=False)
    @router.get("/dashboard/chat", include_in_schema=False)
    async def dashboard_page():
        """Serve the packaged Svelte application at both dashboard URLs."""
        return FileResponse(
            DASHBOARD_ASSETS_DIR / "index.html",
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    @router.get("/dashboard/assets/{filename:path}", include_in_schema=False)
    async def dashboard_asset(filename: str):
        """Serve only built assets, with resolved-path containment."""
        assets_dir = (DASHBOARD_ASSETS_DIR / "assets").resolve()
        asset = (DASHBOARD_ASSETS_DIR / filename).resolve()
        if not asset.is_relative_to(assets_dir) or not asset.is_file():
            raise HTTPException(status_code=404, detail="Dashboard asset not found")
        return FileResponse(
            asset, headers={"Cache-Control": "public, max-age=31536000, immutable"}
        )

    @router.get("/dashboard/config")
    async def dashboard_config():
        """Model choices and the configured default for the Svelte chat."""
        return {"available_models": available_models(), "default_model": default_chat_model()}

    @router.get("/dashboard/aliases")
    async def dashboard_aliases():
        return await alias_targets_fn() if alias_targets_fn else {}

    history = History()

    @router.get("/dashboard/history")
    async def dashboard_history(request: Request):
        """Send a snapshot on connect, then only changed rows and removals."""
        async def events():
            previous = None
            while not await request.is_disconnected():
                rows = await asyncio.to_thread(history.read)
                at_limit = retention is not None and len(rows) >= retention
                for run in state.recent_runs:
                    rows[run["request_id"]] = _summary(run)
                for active in state.get_active_requests():
                    rows[active["request_id"]] = {
                        **_summary(active), "is_active": True, "stream": active["stream"],
                        "elapsed_s": active["elapsed_s"], "timeline": active["timeline"],
                    }
                payload = {
                    "reset": previous is None,
                    "at_limit": at_limit,
                    "rows": [row for key, row in rows.items()
                             if previous is None or previous.get(key) is not row],
                    "removed": list((previous or {}).keys() - rows.keys()),
                    "capacity": capacity_fn() if capacity_fn else pool_status_fn(),
                }
                yield f"data: {json.dumps(payload)}\n\n"
                previous = rows
                await state.wait_for_change()

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @router.get("/dashboard/pool")
    async def dashboard_pool():
        """Return pool capacity as JSON."""
        status = pool_status_fn()
        return {"size": status.get("size", 0), "in_use": status.get("in_use", 0)}

    @router.get("/dashboard/pool/stream")
    async def dashboard_pool_stream(request: Request):
        """SSE endpoint that pushes pool status JSON on change."""

        async def event_stream():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    status = pool_status_fn()
                    payload = {"size": status.get("size", 0), "in_use": status.get("in_use", 0)}
                    if capacity_fn:
                        payload.update(capacity_fn())
                    yield f"event: message\ndata: {json.dumps(payload)}\n\n"
                    await state.wait_for_pool_change(timeout=5.0)
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Error in pool SSE stream")

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _get_merged_requests(limit: int = 20) -> list[dict]:
        """Merge active and completed requests into a single list.

        Active requests appear first (newest first), then completed (newest first).
        Each item has an ``is_active`` flag.
        """
        active = state.get_active_requests()
        for req in active:
            req["is_active"] = True
        active.sort(key=lambda r: r["elapsed_s"])  # lowest elapsed = newest

        completed = _get_recent_logs(limit=limit)
        for log in completed:
            log["is_active"] = False
            timing = log.get("timing") if isinstance(log.get("timing"), dict) else {}
            if log.get("duration_ms") is None:
                log["duration_ms"] = timing.get("duration_ms", 0)
            if log.get("input_tokens") is None:
                usage_data = (
                    log.get("usage") if isinstance(log.get("usage"), dict) else {}
                )
                log["input_tokens"] = usage_data.get("input_tokens")
                log["output_tokens"] = usage_data.get("output_tokens")

        completed.extend(state.recent_runs)
        completed.sort(key=lambda request: request.get("timestamp") or "", reverse=True)
        merged = active + completed
        return merged[:limit]

    @router.get("/dashboard/requests")
    async def dashboard_requests(request: Request):
        """SSE endpoint that pushes unified requests JSON on change."""

        async def event_stream():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    merged = _get_merged_requests()
                    yield f"event: message\ndata: {json.dumps(merged)}\n\n"
                    await state.wait_for_change(timeout=2.0)
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Error in requests SSE stream")

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/dashboard/request/{request_id}")
    async def dashboard_request_detail(request_id: str):
        """Return request detail JSON, checking active state before the saved log."""
        _validate_request_id(request_id)

        # Check active requests first
        active_requests = state.get_active_requests()
        active = None
        for req in active_requests:
            if req["request_id"] == request_id:
                active = req
                break

        if active is not None:
            return {
                "request_id": request_id,
                "model": active["model"],
                "dashboard": active["dashboard"],
                "timestamp": "",
                "duration_ms": int(active["elapsed_s"] * 1000),
                "input_tokens": None,
                "output_tokens": None,
                "error": None,
                "exception_type": None,
                "is_active": True,
                "stream": active["stream"],
                "has_log": active["has_log"],
                "timeline": active["timeline"],
                "buffered_text": active.get("buffered_text", ""),
                "messages": active.get("messages", []),
                "response": None,
                "attachments": [],
            }

        for run in state.recent_runs:
            if run["request_id"] == request_id:
                return run

        # Fall back to log file
        log_dir = session_log_dir()
        log_path = log_dir / f"{request_id}.json"
        parsed = _parse_log_file(log_path)
        if parsed is None:
            raise HTTPException(status_code=404, detail="Request not found")

        timing = parsed.get("timing") if isinstance(parsed.get("timing"), dict) else {}
        usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
        return {
            "request_id": parsed.get("request_id", request_id),
            "model": parsed.get("model"),
            "dashboard": parsed.get("dashboard", {}),
            "parameters": parsed.get("parameters", {}),
            "cached_input_tokens": usage.get("cached_input_tokens"),
            "timestamp": parsed.get("timestamp", ""),
            "duration_ms": timing.get("duration_ms", 0),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "error": parsed.get("error"),
            "exception_type": parsed.get("exception_type"),
            "is_active": False,
            "timeline": parsed.get("timeline"),
            "buffered_text": "",
            "messages": parsed.get("messages", []),
            "response": parsed.get("response"),
            "attachments": parsed.get("attachments", []),
        }

    @router.get("/dashboard/log/{request_id}")
    async def dashboard_log(request_id: str):
        """Serve the raw JSON log for a completed request."""
        _validate_request_id(request_id)

        log_dir = session_log_dir()
        log_path = log_dir / f"{request_id}.json"
        if not log_path.is_file():
            raise HTTPException(status_code=404, detail="Request log not found")
        if not log_path.resolve().is_relative_to(log_dir.resolve()):
            raise HTTPException(status_code=400, detail="Invalid request ID")

        return FileResponse(log_path, media_type="application/json")

    @router.get("/dashboard/attachment/{request_id}/{filename}")
    async def dashboard_attachment(request_id: str, filename: str):
        """Serve a saved attachment file."""
        _validate_request_id(request_id)
        # Validate filename — no path traversal
        if ".." in filename or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename")

        log_dir = session_log_dir()
        file_path = log_dir / f"{request_id}_attachments" / filename
        # Resolved-path containment check to prevent path traversal
        if not file_path.resolve().is_relative_to(log_dir.resolve()):
            raise HTTPException(status_code=400, detail="Invalid filename")
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="Attachment not found")

        return FileResponse(file_path)

    @router.get("/dashboard/stream/{request_id}")
    async def dashboard_stream(request_id: str, offset: int = 0):
        """SSE endpoint for live token streaming."""
        _validate_request_id(request_id)
        queue = state.subscribe(request_id, offset=offset)
        if queue is None:
            raise HTTPException(status_code=404, detail="Request not active")

        async def event_stream():
            try:
                while True:
                    msg = await queue.get()
                    if msg["type"] == "chunk":
                        escaped = (
                            msg["text"]
                            .replace("&", "&amp;")
                            .replace("<", "&lt;")
                            .replace(">", "&gt;")
                        )
                        data_lines = _sse_data_lines(escaped)
                        yield f"event: chunk\n{data_lines}\n\n"
                    elif msg["type"] == "done":
                        yield "event: done\ndata: complete\n\n"
                        return
                    elif msg["type"] == "error":
                        escaped_err = (
                            msg["error"]
                            .replace("&", "&amp;")
                            .replace("<", "&lt;")
                            .replace(">", "&gt;")
                        )
                        data_lines = _sse_data_lines(escaped_err)
                        yield f"event: error\n{data_lines}\n\n"
                        return
            finally:
                state.unsubscribe(request_id, queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router

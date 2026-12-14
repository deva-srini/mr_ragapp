"""HTTP API (spec §6.9, §6.10). The chat UI in `web/` is served from the same app.

All routes are under `/api/v1`. `/ask` and `/chat` return a full answer; `/chat/stream` sends
Server-Sent Events (`status`, `delta`, `reset`, then `done` or `error`). The answer pipeline is
synchronous and runs in worker threads."""

import asyncio
import hmac
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from answer_engine.limits import RateLimiter, SpendMeter
from answer_engine.overview import SITE_DIR, Overview
from answer_engine.pipeline import AnswerResponse, Confidence
from answer_engine.rewrite import ChatTurn
from answer_engine.sessions import SessionStore
from answer_engine.streaming import Stage, StreamSink
from core import tracing
from core.config import Settings, load_settings
from core.models import Chunk, CleanDocument
from core.storage.object_store import ObjectNotFoundError, ObjectStore, make_object_store
from core.storage.sqlite import connect

WEB_DIR = Path(os.environ.get("RAGAPP_WEB_DIR", "web"))
log = logging.getLogger("ragapp.api")

LIMIT_REPLY = "The assistant has reached its usage limit for today. Please come back tomorrow."
METRICS_DDL = """
CREATE TABLE IF NOT EXISTS request_metrics (
    request_id TEXT, at TEXT, method TEXT, path TEXT, status INTEGER, latency_ms INTEGER,
    outcome TEXT
);
"""


class Answerer(Protocol):
    def answer(
        self,
        question: str,
        history: list[ChatTurn] = ...,
        memory: str | None = ...,
        sink: StreamSink | None = ...,
        session_id: str | None = ...,
    ) -> AnswerResponse: ...


class Indexes(Protocol):
    def current(self) -> list[Any]: ...
    def refresh(self) -> list[str]: ...


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(AnswerResponse):
    session_id: str
    message_id: str


@dataclass
class Services:
    settings: Settings
    pipeline: Answerer
    indexes: Indexes
    sessions: SessionStore
    limiter: RateLimiter
    spend: SpendMeter
    store: ObjectStore


def create_app(
    web_dir: Path = WEB_DIR,
    site_dir: Path = SITE_DIR,
    services: Services | None = None,
    start_background: bool = True,
) -> FastAPI:
    """`services` lets tests inject fakes; by default everything is built from the settings."""
    state: dict[str, Services] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state["s"] = services or _build_services()
        loader = state["s"].indexes
        if start_background and hasattr(loader, "start_polling"):
            loader.start_polling(state["s"].settings.index_poll_seconds)  # type: ignore[attr-defined]
        if start_background:
            threading.Thread(target=_warm_up, args=(state["s"],), daemon=True).start()
        yield
        if hasattr(loader, "stop_polling"):
            loader.stop_polling()  # type: ignore[attr-defined]
        tracing.shutdown()  # send buffered traces before the machine stops

    app = FastAPI(title="Public Health Knowledge Assistant", lifespan=lifespan)

    def svc() -> Services:
        return state["s"]

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        started = time.perf_counter()
        limit = svc().settings.limits.max_body_bytes if "s" in state else 4096
        if int(request.headers.get("content-length") or 0) > limit:
            response: Response = JSONResponse({"detail": "Request too large."}, status_code=413)
        else:
            request.state.request_id = request_id
            response = await call_next(request)
        latency = int((time.perf_counter() - started) * 1000)
        response.headers["x-request-id"] = request_id
        if request.url.path.startswith("/api/"):
            log.info(
                json.dumps(
                    {
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "latency_ms": latency,
                    }
                )
            )
            if "s" in state:
                _record_metric(svc(), request_id, request, response.status_code, latency)
        return response

    # ---- health ----

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        loaded = [i.index_version for i in svc().indexes.current()]
        if not loaded:
            return JSONResponse({"status": "no index loaded"}, status_code=503)
        return JSONResponse({"status": "ready", "indexes": loaded})

    # ---- answering ----

    @app.post("/api/v1/ask")
    def ask(body: AskRequest, request: Request) -> AnswerResponse:
        _check_rate(svc(), request)
        if svc().spend.exceeded():
            return _limit_response(body.question)
        with tracing.attributes(metadata={"entrypoint": "api-ask"}):
            response = svc().pipeline.answer(body.question)
        _charge_retrieval(svc(), response)
        return response

    @app.post("/api/v1/chat")
    def chat(body: ChatRequest, request: Request) -> ChatResponse:
        s = svc()
        _check_rate(s, request)
        session_id, history = _session(s, body)
        with tracing.attributes(metadata={"entrypoint": "api-chat"}):
            response = (
                _limit_response(body.message)
                if s.spend.exceeded()
                else s.pipeline.answer(body.message, history, session_id=session_id)
            )
        _charge_retrieval(s, response)
        return _store(s, session_id, body.message, response)

    @app.post("/api/v1/chat/stream")
    async def chat_stream(body: ChatRequest, request: Request) -> StreamingResponse:
        s = svc()
        _check_rate(s, request)
        session_id, history = _session(s, body)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        def emit(event: str, data: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (event, data))

        class Sink:
            def status(self, stage: Stage) -> None:
                emit("status", {"stage": stage})

            def text(self, piece: str) -> None:
                emit("delta", {"text": piece})

            def reset(self) -> None:
                emit("reset", {})

        def work() -> None:
            try:
                with tracing.attributes(metadata={"entrypoint": "api-chat-stream"}):
                    response = (
                        _limit_response(body.message)
                        if s.spend.exceeded()
                        else s.pipeline.answer(
                            body.message, history, sink=Sink(), session_id=session_id
                        )
                    )
                _charge_retrieval(s, response)
                final = _store(s, session_id, body.message, response)
                emit("done", final.model_dump())
            except Exception:
                log.exception("stream failed")
                emit("error", {"message": "Something went wrong. Please try again.", "status": 500})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=work, daemon=True).start()

        async def events() -> AsyncIterator[str]:
            while (item := await queue.get()) is not None:
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
        )

    # ---- sessions ----

    @app.get("/api/v1/sessions/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        session = svc().sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "This chat no longer exists.")
        return session

    @app.delete("/api/v1/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str) -> Response:
        if not svc().sessions.delete(session_id):
            raise HTTPException(404, "This chat no longer exists.")
        return Response(status_code=204)

    # ---- evidence ----

    @app.get("/api/v1/chunks/{chunk_id}")
    def get_chunk(chunk_id: str) -> dict[str, Any]:
        for index in svc().indexes.current():
            chunk: Chunk | None = index.chunk(chunk_id)
            if chunk is not None:
                return chunk.model_dump(exclude={"text"})
        raise HTTPException(404, "No such excerpt.")

    @app.get("/api/v1/pages/{pdf_page}/image")
    def page_image(pdf_page: int, doc_id: str | None = None) -> Response:
        manifest = _manifest(svc(), doc_id)
        key = f"parsed/{manifest.doc_id}/{manifest.doc_version}/pages/{pdf_page:03d}.jpg"
        return _image(svc(), key, "image/jpeg")

    @app.get("/api/v1/figures/{figure_id}/image")
    def figure_image(figure_id: str, doc_id: str | None = None, n: int = 0) -> Response:
        manifest = _manifest(svc(), doc_id)
        keys = _figure_keys(svc(), manifest.doc_id, manifest.doc_version).get(figure_id)
        if not keys or not 0 <= n < len(keys):
            raise HTTPException(404, "No such figure.")
        return _image(svc(), keys[n], "image/png")

    # ---- admin ----

    @app.post("/api/v1/admin/reload")
    def reload(x_admin_token: str = Header(default="")) -> dict[str, Any]:
        expected = svc().settings.admin_token
        if not expected or not hmac.compare_digest(x_admin_token, expected.get_secret_value()):
            raise HTTPException(401, "Not allowed.")
        changed = svc().indexes.refresh()
        return {"changed": changed, "indexes": [i.index_version for i in svc().indexes.current()]}

    # ---- solution overview, readable without the repository (spec §7) ----

    overview = Overview(site_dir)

    @app.get("/overview", response_class=HTMLResponse, include_in_schema=False)
    def overview_page() -> HTMLResponse:
        if not overview.available():
            raise HTTPException(404, "The solution overview isn't included in this build.")
        return HTMLResponse(overview.page())

    @app.get("/overview/files/{path:path}", include_in_schema=False)
    def overview_file(path: str) -> Response:
        if image := overview.image(path):
            return FileResponse(image)
        page = overview.file(path)
        if page is None:
            raise HTTPException(404, "Not a file linked from the solution overview.")
        return HTMLResponse(page)

    # Mounted last so API routes take precedence over static files.
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app


# --------------------------------------------------------------------------- helpers


def _build_services() -> Services:
    from answer_engine.index_loader import IndexLoader
    from answer_engine.pipeline import pipeline_from_settings

    settings = load_settings()
    limits = settings.limits
    spend = SpendMeter(settings.app_db, limits.daily_spend_usd, limits.prices)
    loader = IndexLoader(settings)
    loader.refresh()
    return Services(
        settings=settings,
        pipeline=pipeline_from_settings(settings, loader, spend),
        indexes=loader,
        sessions=SessionStore(settings.app_db),
        limiter=RateLimiter(limits.requests_per_minute, limits.requests_per_day),
        spend=spend,
        store=make_object_store(settings),
    )


def _warm_up(s: Services) -> None:
    """Open the connections to Claude and Cohere before the first question (spec §6.3)."""
    pipeline = s.pipeline
    try:
        client = pipeline.guards.input_classifier.client  # type: ignore[attr-defined]
        client.models.retrieve(s.settings.models.answer)
        pipeline.retriever.embedder.embed_query("warm up")  # type: ignore[attr-defined]
    except Exception:
        log.info("warm-up skipped", exc_info=True)


def _client_ip(request: Request) -> str:
    return request.headers.get("fly-client-ip") or (request.client.host if request.client else "")


def _check_rate(s: Services, request: Request) -> None:
    allowed, wait = s.limiter.allow(_client_ip(request))
    if not allowed:
        raise HTTPException(
            429,
            "Too many questions. Please wait a minute and try again.",
            headers={"retry-after": str(wait)},
        )


def _limit_response(question: str) -> AnswerResponse:
    return AnswerResponse(
        question=question,
        answer=LIMIT_REPLY,
        supporting_chunks=[],
        answerable=False,
        confidence=Confidence(score=0.0, label="low", explanation="Daily usage limit reached."),
        uncertainty=None,
        blocked_reason="daily_limit",
        trace_id=uuid.uuid4().hex,
    )


def _charge_retrieval(s: Services, response: AnswerResponse) -> None:
    """Cohere doesn't report usage per call here; charge the configured estimate."""
    if response.blocked_reason is None:
        s.spend.add("cohere", s.settings.limits.cohere_usd_per_request)


def _session(s: Services, body: ChatRequest) -> tuple[str, list[ChatTurn]]:
    if body.session_id is None:
        return s.sessions.create(body.message), []
    if not s.sessions.exists(body.session_id):
        raise HTTPException(404, "This chat no longer exists. Please start a new one.")
    turns = s.settings.rewrite.history_turns
    return body.session_id, s.sessions.history(body.session_id, turns)


def _store(s: Services, session_id: str, question: str, response: AnswerResponse) -> ChatResponse:
    message_id = s.sessions.add_exchange(session_id, question, response.model_dump())
    return ChatResponse(**response.model_dump(), session_id=session_id, message_id=message_id)


def _manifest(s: Services, doc_id: str | None) -> Any:
    live = s.indexes.current()
    chosen = [i for i in live if doc_id in (None, i.doc_id)]
    if not chosen or (doc_id is None and len(live) > 1):
        raise HTTPException(404, "Say which document (doc_id)." if live else "No index loaded.")
    return chosen[0].manifest


_FIGURE_KEYS: dict[tuple[str, str], dict[str, list[str]]] = {}


def _figure_keys(s: Services, doc_id: str, doc_version: str) -> dict[str, list[str]]:
    key = (doc_id, doc_version)
    if key not in _FIGURE_KEYS:
        document = CleanDocument.model_validate_json(
            s.store.get_bytes(f"parsed/{doc_id}/{doc_version}/document.json")
        )
        _FIGURE_KEYS[key] = {f.figure_id: f.image_keys for f in document.figures}
    return _FIGURE_KEYS[key]


def _image(s: Services, key: str, media_type: str) -> Response:
    try:
        data = s.store.get_bytes(key)
    except (ObjectNotFoundError, FileNotFoundError):
        raise HTTPException(404, "No such image.") from None
    return Response(data, media_type=media_type, headers={"cache-control": "max-age=86400"})


def _record_metric(s: Services, request_id: str, request: Request, status: int, ms: int) -> None:
    from datetime import UTC, datetime

    try:
        with connect(s.settings.app_db, METRICS_DDL) as conn:
            conn.execute(
                "INSERT INTO request_metrics VALUES (?,?,?,?,?,?,?)",
                (
                    request_id,
                    datetime.now(UTC).isoformat(),
                    request.method,
                    request.url.path,
                    status,
                    ms,
                    None,
                ),
            )
    except Exception:
        log.warning("could not record request metrics", exc_info=True)

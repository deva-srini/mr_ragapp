"""The HTTP API (spec §6.9, §6.10) with a fake answer pipeline and fake indexes: no paid APIs."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from answer_engine.api import LIMIT_REPLY, Services, create_app
from answer_engine.limits import RateLimiter, SpendMeter
from answer_engine.pipeline import AnswerResponse, Confidence, SupportingChunk
from answer_engine.rewrite import ChatTurn
from answer_engine.sessions import SessionStore
from core.config import Settings
from core.models import Chunk, CleanDocument, Figure
from core.storage.object_store import LocalObjectStore
from core.storage.snapshot import Manifest

DOC = "principles_of_public_health"
CHUNK = Chunk(
    chunk_id="p008_x_01_P",
    doc_id=DOC,
    doc_version="v1",
    strategy="hierarchical",
    chunk_type="text",
    chunk_level="parent",
    body="There are three principal ways…",
    pdf_page_start=8,
    pdf_page_end=9,
    printed_pages=["2"],
    section_kind="chapter",
    heading_path="Chapter 1",
    content_hash="h",
)
MANIFEST = Manifest(
    index_version=f"{DOC}--hierarchical-1",
    doc_id=DOC,
    doc_version="v1",
    strategy="hierarchical",
    embed_model="m",
    chunk_count=1,
    chromadb_version="x",
    sha256="s",
    run_id="1",
    created_at="now",
)


class FakeIndex:
    manifest = MANIFEST
    doc_id = DOC
    index_version = MANIFEST.index_version

    def chunk(self, chunk_id: str) -> Chunk | None:
        return CHUNK if chunk_id == CHUNK.chunk_id else None


class FakeIndexes:
    def __init__(self, loaded: bool = True) -> None:
        self.loaded = loaded
        self.refreshed = 0

    def current(self) -> list[Any]:
        return [FakeIndex()] if self.loaded else []

    def refresh(self) -> list[str]:
        self.refreshed += 1
        return []


class FakePipeline:
    def __init__(self) -> None:
        self.histories: list[list[ChatTurn]] = []

    def answer(
        self, question, history=(), memory=None, sink=None, session_id=None
    ) -> AnswerResponse:
        self.histories.append(list(history))
        if sink:
            sink.status("searching")
            sink.text("Three ")
            sink.text("ways.")
        return AnswerResponse(
            question=question,
            answer="Three ways.",
            supporting_chunks=[
                SupportingChunk(
                    chunk_id=CHUNK.chunk_id,
                    page=8,
                    printed_page="2",
                    quote="three principal ways",
                    relevance=0.9,
                    heading_path="Chapter 1",
                )
            ],
            answerable=True,
            confidence=Confidence(score=0.9, label="high", explanation="e"),
            uncertainty=None,
            trace_id="t",
        )


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[tuple[TestClient, Services]]:
    settings = Settings(data_dir=tmp_path, admin_token="secret")  # type: ignore[arg-type]
    store = LocalObjectStore(tmp_path / "bucket")
    store.put_bytes(f"parsed/{DOC}/v1/pages/008.jpg", b"\xff\xd8jpeg")
    store.put_bytes(f"parsed/{DOC}/v1/pictures/008_0.png", b"\x89PNG")
    figure = Figure(
        figure_id="fig1",
        numbers=[1],
        caption="FIG. 1.",
        pdf_page=8,
        printed_pages=[],
        chapter=1,
        section_kind="chapter",
        heading_path="Chapter 1",
        image_keys=[f"parsed/{DOC}/v1/pictures/008_0.png"],
        linked_block_id=None,
    )
    document = CleanDocument(doc_id=DOC, doc_version="v1", chapters=[], blocks=[], figures=[figure])
    store.put_bytes(f"parsed/{DOC}/v1/document.json", document.model_dump_json().encode())
    services = Services(
        settings=settings,
        pipeline=FakePipeline(),
        indexes=FakeIndexes(),
        sessions=SessionStore(tmp_path / "app.db"),
        limiter=RateLimiter(per_minute=20, per_day=200),
        spend=SpendMeter(tmp_path / "app.db", cap_usd=5.0, prices={"m": (1.0, 1.0)}),
        store=store,
    )
    app = create_app(services=services, start_background=False)
    with TestClient(app) as client:
        yield client, services


CORE = {"question", "answer", "supporting_chunks"}


def test_ask_returns_a_superset_of_the_core_format(setup) -> None:
    client, _ = setup
    body = client.post("/api/v1/ask", json={"question": "Ways to fight germs?"}).json()

    assert body.keys() >= CORE
    assert {"chunk_id", "page"} <= body["supporting_chunks"][0].keys()


def test_chat_keeps_history_within_a_session(setup) -> None:
    client, services = setup
    first = client.post("/api/v1/chat", json={"message": "Ways to fight germs?"}).json()
    second = client.post(
        "/api/v1/chat", json={"session_id": first["session_id"], "message": "And flies?"}
    ).json()

    assert second["session_id"] == first["session_id"]
    assert [t.role for t in services.pipeline.histories[1]] == ["user", "assistant"]  # type: ignore[attr-defined]
    session = client.get(f"/api/v1/sessions/{first['session_id']}").json()
    assert session["title"] == "Ways to fight germs?"
    assert [m["role"] for m in session["messages"]] == ["user", "assistant"] * 2
    assert session["messages"][1]["supporting_chunks"][0]["chunk_id"] == CHUNK.chunk_id


def test_unknown_or_deleted_session_is_404(setup) -> None:
    client, _ = setup
    created = client.post("/api/v1/chat", json={"message": "Hi"}).json()["session_id"]

    assert client.delete(f"/api/v1/sessions/{created}").status_code == 204
    assert client.get(f"/api/v1/sessions/{created}").status_code == 404
    assert (
        client.post("/api/v1/chat", json={"session_id": created, "message": "x"}).status_code == 404
    )


def test_stream_sends_status_deltas_and_a_final_done(setup) -> None:
    client, _ = setup
    with client.stream("POST", "/api/v1/chat/stream", json={"message": "Ways?"}) as response:
        raw = "".join(response.iter_text())

    events = [
        (block.split("\n")[0].removeprefix("event: "), json.loads(block.split("\n")[1][6:]))
        for block in raw.strip().split("\n\n")
    ]
    assert [e for e, _ in events] == ["status", "delta", "delta", "done"]
    assert "".join(d["text"] for e, d in events if e == "delta") == "Three ways."
    assert events[-1][1]["session_id"] and events[-1][1]["answer"] == "Three ways."


def test_the_21st_request_in_a_minute_is_429(setup) -> None:
    client, _ = setup
    codes = [client.post("/api/v1/ask", json={"question": "q"}).status_code for _ in range(21)]

    assert codes[:20] == [200] * 20 and codes[20] == 429


def test_spend_cap_returns_the_friendly_limit_reply(setup) -> None:
    client, services = setup
    services.spend.add("claude", 5.0)

    body = client.post("/api/v1/ask", json={"question": "q"}).json()
    assert body["answer"] == LIMIT_REPLY and body["blocked_reason"] == "daily_limit"


def test_body_over_4_kb_is_refused(setup) -> None:
    client, _ = setup
    response = client.post("/api/v1/ask", json={"question": "x" * 5000})
    assert response.status_code == 413


def test_readyz_is_503_until_an_index_is_loaded(setup) -> None:
    client, services = setup
    assert client.get("/readyz").status_code == 200
    services.indexes.loaded = False  # type: ignore[attr-defined]
    assert client.get("/readyz").status_code == 503


def test_chunk_page_and_figure_endpoints(setup) -> None:
    client, _ = setup
    chunk = client.get(f"/api/v1/chunks/{CHUNK.chunk_id}").json()
    assert chunk["body"].startswith("There are three") and "text" not in chunk
    assert client.get("/api/v1/chunks/nope").status_code == 404

    page = client.get("/api/v1/pages/8/image")
    assert page.status_code == 200 and page.headers["content-type"] == "image/jpeg"
    assert client.get("/api/v1/pages/9/image").status_code == 404
    assert client.get("/api/v1/figures/fig1/image").content == b"\x89PNG"


def test_admin_reload_needs_the_token(setup) -> None:
    client, services = setup
    assert client.post("/api/v1/admin/reload").status_code == 401
    ok = client.post("/api/v1/admin/reload", headers={"x-admin-token": "secret"})
    assert ok.status_code == 200 and services.indexes.refreshed == 1  # type: ignore[attr-defined]


def test_responses_carry_a_request_id(setup) -> None:
    client, _ = setup
    response = client.post("/api/v1/ask", json={"question": "q"}, headers={"x-request-id": "abc"})
    assert response.headers["x-request-id"] == "abc"


# ---- solution overview (spec §7) ----


def test_the_overview_and_its_linked_files_are_served(setup) -> None:
    client, _ = setup

    overview = client.get("/overview")
    assert overview.status_code == 200
    assert 'href="/overview/files/docs/spec/SPEC.md"' in overview.text
    spec = client.get("/overview/files/docs/spec/SPEC.md")
    assert spec.status_code == 200 and "<h1>" in spec.text
    assert client.get("/overview/files/.env").status_code == 404
    assert client.get("/overview/files/src/core/config.py").status_code == 404  # not linked
    image = client.get("/overview/files/docs/images/langfuse-trace-tree.png")
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"


def test_the_chat_ui_links_to_the_overview(setup) -> None:
    client, _ = setup

    assert 'href="/overview"' in client.get("/").text

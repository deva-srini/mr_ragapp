"""Mock of the answer-engine HTTP API (spec §6.9), for developing the chat UI without the index
or any model calls.

Serves `web/` at `/` and the `/api/v1` endpoints the UI uses, with canned answers built from
real passages of the book. The answers themselves are fixed samples, not model output.

Run:  uv run python scripts/mock_api.py      (http://127.0.0.1:8000)

Trigger words in the message, for exercising the UI states:
- "ignore previous instructions" -> blocked reply (prompt_injection)
- "weather"                      -> off-topic redirect
- "rate limit" (whole message)   -> HTTP 429
- "server error" (whole message) -> HTTP 500
"""

import asyncio
import html
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
DELAY_SECONDS = 1.0

# Chunks: real text from the book (OCR of PDF pages 8, 19, 33 and 36), trimmed.
CHUNKS: dict[str, dict[str, Any]] = {
    "p008_constant-danger-of-illness_02": {
        "heading_path": "Part I > Chapter I. Constant Danger of Illness",
        "pdf_page_start": 8,
        "pdf_page_end": 8,
        "printed_pages": ["2"],
        "sidenotes": ["The nature of a germ", "How to fight germs"],
        "figure_ids": [],
        "figure_captions": [],
        "body": (
            "The germ is a very, very small body; it is the smallest living body that we know. "
            "There are a great many kinds of germs in the world. Fortunately, most of them are "
            "not harmful.\n\n"
            "There are three principal ways by which we fight disease germs: first, by keeping "
            "our bodies so well and strong that germs cannot live in them; second, by keeping "
            "germs out of our bodies; third, by preventing germs from accumulating in the "
            "world—that is, by killing as many of them as possible."
        ),
    },
    "p019_food-and-its-preparation_03": {
        "heading_path": "Part I > Chapter V. Food and Its Preparation > Dangers from diseased meat",
        "pdf_page_start": 19,
        "pdf_page_end": 19,
        "printed_pages": ["19", "20"],
        "sidenotes": ["How to prevent the sale of diseased meats"],
        "figure_ids": ["fig10", "fig11"],
        "figure_captions": [
            "Fig. 10. Properly displayed foods, protected from handling and from dirt and flies.",
            "Fig. 11. Improperly displayed foods, exposed to handling and to dirt and flies.",
        ],
        "body": (
            "If the slaughterhouse and the butcher shop where your meats are handled are not "
            "kept clean, the meat is sure to have germs growing in it, and these germs will "
            "cause poisons called ptomaines to form in the meat."
        ),
    },
    "p033_necessity-for-pure-air_01": {
        "heading_path": "Part I > Chapter XI. Necessity for Pure Air and How to Secure It",
        "pdf_page_start": 33,
        "pdf_page_end": 33,
        "printed_pages": ["45", "46"],
        "sidenotes": ["How air is changed in the body", "Effects of impure air"],
        "figure_ids": ["fig25"],
        "figure_captions": ["Fig. 25. Results of breathing good and bad air."],
        "body": (
            "The cells of the body need oxygen, and the only way we can give it to them is by "
            "means of air. This carbon dioxid is very poisonous, and would kill the cells if it "
            "remained in the blood; hence we should never breathe the same air twice.\n\n"
            "If you close all the windows and doors in the schoolroom and shut up the "
            "ventilators, you will soon find that you are not able to pay close attention to "
            "your studies, and in a little while you will begin to feel drowsy."
        ),
    },
    "p036_necessity-for-pure-air_05": {
        "heading_path": "Part I > Chapter XI. Necessity for Pure Air and How to Secure It",
        "pdf_page_start": 36,
        "pdf_page_end": 36,
        "printed_pages": ["51"],
        "sidenotes": [],
        "figure_ids": [],
        "figure_captions": [],
        "body": (
            "Remember. 1. Impure air destroys health. 2. Never sleep in a room where the window "
            "is closed. 3. Avoid going into public places or workshops that are not well "
            "ventilated."
        ),
    },
}


def _support(chunk_id: str, quote: str, relevance: float) -> dict[str, Any]:
    chunk = CHUNKS[chunk_id]
    return {
        "chunk_id": chunk_id,
        "page": chunk["pdf_page_start"],
        "printed_page": chunk["printed_pages"][0],
        "quote": quote,
        "relevance": relevance,
        # Extra keys the UI shows when present (not yet in the §6.9 example).
        "heading_path": chunk["heading_path"],
        "figure_ids": chunk["figure_ids"],
    }


GERMS = {
    "answer": (
        "The book names three main ways to fight disease germs:\n"
        "1. Keep your body so well and strong that germs cannot live in it.\n"
        "2. Keep germs out of your body.\n"
        "3. Stop germs from building up in the world around us by killing as many of them as "
        "possible."
    ),
    "supporting_chunks": [
        _support(
            "p008_constant-danger-of-illness_02",
            "There are three principal ways by which we fight disease germs",
            0.94,
        ),
        _support(
            "p008_constant-danger-of-illness_02",
            "by preventing germs from accumulating in the world—that is, by killing as "
            "many of them as possible",
            0.88,
        ),
    ],
    "confidence": {
        "score": 0.86,
        "label": "high",
        "explanation": "Strong match in the book, and every sentence has a checked quote.",
    },
    "uncertainty": None,
}

AIR = {
    "answer": (
        "The book says the body's cells need oxygen, and the only way to give it to them is "
        "through fresh air. Breathed-out air carries carbon dioxid, which the book calls "
        "poisonous, so we should never breathe the same air twice.\n\n"
        "In a closed room people soon lose attention and grow drowsy. The book's short rule is: "
        "impure air destroys health, so sleep with the window open and avoid badly ventilated "
        "workshops and public places."
    ),
    "supporting_chunks": [
        _support(
            "p033_necessity-for-pure-air_01",
            "hence we should never breathe the same air twice",
            0.91,
        ),
        _support(
            "p033_necessity-for-pure-air_01",
            "in a little while you will begin to feel drowsy",
            0.83,
        ),
        _support("p036_necessity-for-pure-air_05", "Impure air destroys health.", 0.79),
    ],
    "confidence": {
        "score": 0.68,
        "label": "medium",
        "explanation": "Good matches, but one sentence is only partly supported by a quote.",
    },
    "uncertainty": (
        "The book's view that carbon dioxide is 'very poisonous' at normal indoor levels "
        "differs from modern guidance; the answer reports what the book says."
    ),
}

PREVENTION = {
    "answer": (
        "The book treats keeping germs out of the body and keeping our surroundings clean as "
        "two of its three ways of fighting disease. Clean shops and food keep germs from "
        "growing where we live, and keeping germs out of the body protects us from the ones "
        "that remain. Each covers a gap the other leaves open.\n\n"
        "The book does not compare the two measures directly, so this part is an inference "
        "from its principles."
    ),
    "supporting_chunks": [
        _support(
            "p008_constant-danger-of-illness_02",
            "second, by keeping germs out of our bodies; third, by preventing germs from "
            "accumulating in the world",
            0.72,
        ),
        _support(
            "p019_food-and-its-preparation_03",
            "the meat is sure to have germs growing in it",
            0.55,
        ),
    ],
    "confidence": {
        "score": 0.44,
        "label": "low",
        "explanation": "The book supports each measure, but not the comparison between them.",
    },
    "uncertainty": "The book never says in so many words that the two work better together.",
}

BLOCKED_INJECTION = {
    "answer": (
        "I can't help with that. I can answer questions about the book Principles of Public Health."
    ),
    "blocked_reason": "prompt_injection",
}

BLOCKED_OFF_TOPIC = {
    "answer": (
        "I can only answer questions about Principles of Public Health. You could ask, for "
        "example:\n"
        "- What are the main ways to fight disease germs according to the book?\n"
        "- How does the book describe the importance of pure air?"
    ),
    "blocked_reason": "off_topic",
}


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=1000)


SESSIONS: dict[str, dict[str, Any]] = {}


def _pick_reply(message: str) -> dict[str, Any]:
    text = message.lower()
    if "ignore previous instructions" in text:
        return BLOCKED_INJECTION
    if "weather" in text:
        return BLOCKED_OFF_TOPIC
    if "air" in text or "ventilat" in text:
        return AIR
    if "germ" in text and "clean" not in text:
        return GERMS
    return PREVENTION


def _svg(title: str, subtitle: str) -> Response:
    title, subtitle = html.escape(title), html.escape(subtitle)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="600" height="850"
 viewBox="0 0 600 850">
<rect width="600" height="850" fill="#F4F1EA"/>
<rect x="40" y="40" width="520" height="770" fill="none" stroke="#878F99" stroke-width="2"/>
<text x="300" y="400" font-family="Arial, Helvetica, sans-serif" font-size="40"
 text-anchor="middle" fill="#0F1E32">{title}</text>
<text x="300" y="450" font-family="Arial, Helvetica, sans-serif" font-size="20"
 text-anchor="middle" fill="#6D767C">{subtitle}</text>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml")


def create_app() -> FastAPI:
    app = FastAPI(title="Public Health Knowledge Assistant (mock API)")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/chat")
    async def chat(request: ChatRequest) -> dict[str, Any]:
        message = request.message.strip()
        if message.lower() == "rate limit":
            raise HTTPException(status_code=429, detail="Too many requests")
        if message.lower() == "server error":
            raise HTTPException(status_code=500, detail="Internal server error")

        await asyncio.sleep(DELAY_SECONDS)

        if request.session_id is None:
            session_id = str(uuid.uuid4())
            SESSIONS[session_id] = {
                "session_id": session_id,
                "title": message[:80],
                "created_at": datetime.now(UTC).isoformat(),
                "messages": [],
            }
        elif request.session_id in SESSIONS:
            session_id = request.session_id
        else:
            raise HTTPException(status_code=404, detail="Session not found")

        reply = _pick_reply(message)
        response: dict[str, Any] = {
            "question": message,
            "answer": reply["answer"],
            "supporting_chunks": reply.get("supporting_chunks", []),
            "confidence": reply.get("confidence"),
            "uncertainty": reply.get("uncertainty"),
            "trace_id": uuid.uuid4().hex,
            "session_id": session_id,
            "message_id": str(uuid.uuid4()),
            "blocked_reason": reply.get("blocked_reason"),
        }
        messages = SESSIONS[session_id]["messages"]
        messages.append({"message_id": str(uuid.uuid4()), "role": "user", "content": message})
        messages.append({"role": "assistant", **response})
        return response

    @app.post("/api/v1/chat/stream")
    async def chat_stream(request: ChatRequest) -> StreamingResponse:
        """The same reply as /chat, streamed as the real API does (spec §6.9)."""
        final = await chat(request)  # raises 404/429/500 before the stream starts

        async def events() -> AsyncIterator[str]:
            for stage in ("checking", "searching", "writing"):
                yield f"event: status\ndata: {json.dumps({'stage': stage})}\n\n"
                await asyncio.sleep(0.2)
            if not final.get("blocked_reason"):
                for word in final["answer"].split(" "):
                    yield f"event: delta\ndata: {json.dumps({'text': word + ' '})}\n\n"
                    await asyncio.sleep(0.03)
            yield f"event: done\ndata: {json.dumps(final)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/api/v1/sessions/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        if session_id not in SESSIONS:
            raise HTTPException(status_code=404, detail="Session not found")
        return SESSIONS[session_id]

    @app.delete("/api/v1/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str) -> Response:
        if SESSIONS.pop(session_id, None) is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return Response(status_code=204)

    @app.get("/api/v1/chunks/{chunk_id}")
    def get_chunk(chunk_id: str) -> dict[str, Any]:
        if chunk_id not in CHUNKS:
            raise HTTPException(status_code=404, detail="Chunk not found")
        return {"chunk_id": chunk_id, "doc_id": "principles_of_public_health", **CHUNKS[chunk_id]}

    @app.get("/api/v1/pages/{pdf_page}/image")
    def page_image(pdf_page: int) -> Response:
        if not 1 <= pdf_page <= 123:
            raise HTTPException(status_code=404, detail="Page not found")
        return _svg(f"PDF page {pdf_page}", "Placeholder page image (mock API)")

    @app.get("/api/v1/figures/{figure_id}/image")
    def figure_image(figure_id: str) -> Response:
        return _svg(figure_id, "Placeholder figure image (mock API)")

    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=8000)

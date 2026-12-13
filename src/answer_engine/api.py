"""HTTP API. The chat UI in `web/` is served from the same app."""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

WEB_DIR = Path(os.environ.get("RAGAPP_WEB_DIR", "web"))


def create_app(web_dir: Path = WEB_DIR) -> FastAPI:
    app = FastAPI(title="Public Health Knowledge Assistant")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # Mounted last so API routes take precedence over static files.
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app

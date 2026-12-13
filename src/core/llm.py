"""Shared Claude client setup, used by ingestion and the answer engine."""

from collections.abc import Callable

import anthropic
import httpx

from core.config import Settings

# Server-side refusal fallback: if a safety classifier declines, the API retries on a fallback
# model inside the same call instead of failing the request.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def client_from_settings(
    settings: Settings, on_response: Callable[[httpx.Response], None] | None = None
) -> anthropic.Anthropic:
    """`on_response` sees every HTTP response (used to meter spend from reported usage)."""
    key = settings.anthropic_api_key
    http_client = (
        anthropic.DefaultHttpxClient(event_hooks={"response": [on_response]})
        if on_response
        else None
    )
    return anthropic.Anthropic(
        api_key=key.get_secret_value() if key else None, http_client=http_client
    )

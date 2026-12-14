"""Langfuse tracing (spec §9.4): one trace per answered message, grouped by chat session.

Each step of the request pipeline is an observation with a stable, verb-first name, and each
model call is a `generation` (Claude) or `embedding` (Cohere) carrying the model actually used
and its token usage, so Langfuse can price it. Names are part of the contract with Langfuse
dashboards and evaluators: change them only deliberately.

    answer-question                      span: user message in, answer out; session = chat
    ├─ understand-question               span: classify-input ∥ rewrite-query (generations)
    ├─ retrieve-context                  retriever: embed-query (embedding), rerank-passages
    ├─ write-answer                      span: generate-answer (one generation per attempt),
    │                                          verify-citations (guardrail)
    └─ check-output                      guardrail: classify-output (generation)

Without Langfuse keys (tests, CI) every helper here is a cheap no-op. Thread pools copy the
caller's context (`answer_engine.concurrency.submit`), so calls run in parallel still nest under
the step that started them. E-mail addresses and phone numbers are masked before export.
"""

import os
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from langfuse import Langfuse, propagate_attributes
from langfuse.span_filter import is_default_export_span
from langfuse.types import MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch

from core.config import Settings

_client: Langfuse | None = None

# The Anthropic SDK emits its own OpenTelemetry spans for every call. This module already
# records each call as a named generation with the same model, usage and cost, so exporting
# both would count every Claude call twice.
DUPLICATE_SCOPES = frozenset({"com.anthropic.sdk.python"})

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
PHONE = re.compile(r"(?<![\w-])\+?\d(?:[ ().-]?\d){8,}(?![\w-])")  # 9+ digits, e.g. +49 89 123456


def configure(settings: Settings) -> Langfuse:
    """Create the process's Langfuse client from the settings (idempotent)."""
    global _client
    if _client is not None:
        return _client
    secret = settings.langfuse_secret_key
    enabled = bool(
        settings.tracing.enabled
        and settings.langfuse_public_key
        and secret
        and settings.langfuse_base_url
    )
    os.environ.setdefault("OTEL_SERVICE_NAME", "ragapp")
    _client = Langfuse(
        public_key=settings.langfuse_public_key or "",
        secret_key=secret.get_secret_value() if secret else "",
        base_url=settings.langfuse_base_url,
        tracing_enabled=enabled,
        environment=settings.env,
        release=os.environ.get("FLY_IMAGE_REF"),  # the deployed image, set by Fly
        sample_rate=settings.tracing.sample_rate,
        mask_otel_spans=mask_otel_spans,
        should_export_span=should_export_span,
    )
    return _client


def should_export_span(span: Any) -> bool:
    scope = span.instrumentation_scope
    return is_default_export_span(span) and (scope is None or scope.name not in DUPLICATE_SCOPES)


def client() -> Langfuse:
    """The configured client, or a disabled one if `configure` was never called."""
    global _client
    if _client is None:
        _client = Langfuse(public_key="", secret_key="", tracing_enabled=False)
    return _client


def reset() -> None:
    """Forget the client (tests)."""
    global _client
    _client = None


def flush() -> None:
    if _client is not None:
        _client.flush()


def shutdown() -> None:
    if _client is not None:
        _client.shutdown()


def mask(text: str) -> str:
    return PHONE.sub("[PHONE]", EMAIL.sub("[EMAIL]", text))


def mask_otel_spans(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult | None:
    """Mask e-mail addresses and phone numbers in every string attribute before export."""
    patches = {}
    for identifier, span in params.spans.items():
        changed = {
            key: masked
            for key, value in span.attributes.items()
            if isinstance(value, str) and (masked := mask(value)) != value
        }
        if changed:
            patches[identifier] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches) if patches else None


@contextmanager
def observation(name: str, as_type: Any = "span", **fields: Any) -> Iterator[Any]:
    """A child of the current observation (or a new trace's root, with `trace_id=`)."""
    trace_id = fields.pop("trace_id", None)
    context = {"trace_context": {"trace_id": trace_id}} if trace_id else {}
    with client().start_as_current_observation(
        name=name, as_type=as_type, **context, **fields
    ) as current:
        yield current


@contextmanager
def attributes(**values: Any) -> Iterator[None]:
    """Session id, metadata, tags or environment for every observation started inside."""
    values = {k: v for k, v in values.items() if v is not None}
    with propagate_attributes(**values):
        yield


# ---- Claude -----------------------------------------------------------------------------------


def claude_messages(request: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The request as role-labelled messages, so Langfuse renders it as a conversation."""
    system = request.get("system")
    head = [{"role": "system", "content": system}] if system else []
    return head + list(request.get("messages", []))


@contextmanager
def claude_generation(
    name: str, request: Mapping[str, Any], prompt: str | None = None, **fields: Any
) -> Iterator[Any]:
    """A `generation` for one Claude call; finish it with `record_claude`. `prompt` is the
    prompt file and version (e.g. "answer.v3"), kept in the metadata to compare versions."""
    if prompt:
        fields["metadata"] = {"prompt": prompt, **(fields.get("metadata") or {})}
    parameters = {"max_tokens": request.get("max_tokens")}
    if effort := (request.get("output_config") or {}).get("effort"):
        parameters["effort"] = effort
    with observation(
        name,
        as_type="generation",
        model=request.get("model"),
        model_parameters=parameters,
        input=claude_messages(request),
        **fields,
    ) as generation:
        yield generation


def record_claude(generation: Any, message: Any) -> None:
    """Model actually used (fallbacks may change it), usage, output and stop reason."""
    usage = getattr(message, "usage", None)
    details = {
        key: value
        for key, value in {
            "input": getattr(usage, "input_tokens", None),
            "output": getattr(usage, "output_tokens", None),
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", None),
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", None),
        }.items()
        if isinstance(value, int)
    }
    parsed = getattr(message, "parsed_output", None)
    stop = getattr(message, "stop_reason", None)
    generation.update(
        model=getattr(message, "model", None),
        usage_details=details or None,
        output=parsed.model_dump() if parsed is not None else _text(message),
        metadata={"stop_reason": stop},
        level="WARNING" if stop in ("refusal", "max_tokens") or parsed is None else None,
    )


def mark_first_token(generation: Any) -> None:
    """Time to first token, for streamed generations."""
    generation.update(completion_start_time=datetime.now(UTC))


def _text(message: Any) -> str:
    return "".join(getattr(b, "text", "") for b in getattr(message, "content", None) or [])

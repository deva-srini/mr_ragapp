# API + chat UI image. The `ingest` extra (Docling, PyTorch) is not installed: ingestion runs
# elsewhere and ships its index as a snapshot through the bucket (spec §5.7).

# Build stage: resolve and install dependencies with uv into /app/.venv.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# Runtime stage: the virtualenv plus everything the API reads at runtime, by relative path from
# /app: config/ (settings, document profiles), prompts/ (versioned prompts) and web/ (chat UI).
# The code stays root-owned and read-only for the app user; only /data is writable.
FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY config ./config
COPY prompts ./prompts
COPY web ./web
# The solution overview and the project files it links to, served read-only at /overview.
COPY README.md ai-development-log.md ./site/
COPY docs ./site/docs
COPY skills ./site/skills
COPY eval ./site/eval
COPY outputs/acceptance_answers.json ./site/outputs/
COPY .github/workflows ./site/.github/workflows
COPY src ./site/src
COPY config ./site/config
COPY prompts ./site/prompts
COPY --chmod=0755 deploy/entrypoint.sh /usr/local/bin/entrypoint.sh
ENV PATH="/app/.venv/bin:$PATH" \
    ENV=prod \
    DATA_DIR=/data \
    RAGAPP_SITE_DIR=/app/site \
    HOME=/home/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
# No `USER app` here: the entrypoint starts as root only to hand /data to app (Fly volumes are
# root-owned), then drops to app before the server starts. See deploy/entrypoint.sh.
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["ragapp", "serve", "--host", "0.0.0.0", "--port", "8080"]

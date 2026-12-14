# Deployment and CI

How the Public Health Knowledge Assistant is built, configured and deployed to Fly.io, and what
the GitHub Actions pipelines check before a change goes live. Design background: spec §5.7
(index snapshots) and §11 (deploy).

## What runs where

| Piece | Where | Notes |
|---|---|---|
| API + chat UI | Fly app `ragapp-api`, region `fra`, one `shared-cpu-2x` / 1 GB machine | `deploy/fly.api.toml`; one machine always running |
| Data volume `ragapp_data` | mounted at `/data` on the API machine | `app.db` (sessions, spend, request metrics) and downloaded index snapshots |
| Object store | Tigris bucket (S3 API), name in `BUCKET_NAME` | index snapshots `indexes/<index_version>.tar.gz` + manifests, one pointer per document `state/active/<doc_id>.json` |
| Ingestion | the author's machine for now | builds and reviews an index, then publishes the snapshot to the bucket |

The API never builds an index. At start-up and every 60 seconds it reads the pointers in the
bucket, downloads any snapshot it does not have into `/data/chroma/<index_version>/`, checks it
against the manifest's sha256 and swaps it in. Switching the live index is therefore a change to
a pointer, not a deploy.

## The image

One `Dockerfile`, two stages, built with `uv` from `uv.lock`:

- **Contents.** The virtualenv with the base dependencies only, plus the folders the API reads
  at runtime by relative path from `/app`: `config/` (settings and document profiles),
  `prompts/` (versioned prompts) and `web/` (chat UI). The `ingest` extra (Docling, PyTorch) is
  left out, which keeps the image small (about 54 MB of application layers on top of the Python
  base image). The application files are root-owned, so the server cannot modify its own code.
- **Non-root server, writable volume.** Fly creates volumes owned by root and has no option to
  mount them for another user. The container therefore starts as root and runs
  `deploy/entrypoint.sh`, which hands anything under `/data` not already owned by `app`
  (uid 1000) to `app`, then drops to `app` with `setpriv` and starts `ragapp serve`. After the
  `exec`, PID 1 is the server, running as `app` with no capabilities. The root part is two
  commands long, does not follow symlinks, and stays on the volume's filesystem.

  Alternatives considered: a one-off `chown` over SSH (lost whenever the volume is recreated or
  restored from a snapshot), and running the server as root (avoids the problem by giving up
  the protection).

## Production configuration

`ENV=prod` (set in the image and in `fly.api.toml`) selects `config/prod.yaml` on top of
`config/default.yaml`:

| Key | Value | Why |
|---|---|---|
| `data_dir` | `/data` | the Fly volume |
| `storage_backend` | `tigris` | read pointers and snapshots from the bucket |

Everything else (models, retrieval, limits, guardrails) comes from `config/default.yaml`.
Any key can be overridden with an environment variable, nested keys joined with `__`
(e.g. `LIMITS__DAILY_SPEND_USD=10`).

### Fly secrets on `ragapp-api`

| Secret | Set by | Used for |
|---|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `BUCKET_NAME` | `fly storage create` | reading the bucket (boto3 reads the `AWS_*` variables; `BUCKET_NAME` fills `bucket_name`) |
| `ANTHROPIC_API_KEY` | `fly secrets import` | answers, guardrails, query rewrite |
| `COHERE_API_KEY` | `fly secrets import` | query embeddings, reranking |
| `ADMIN_TOKEN` | `fly secrets import` | `POST /api/v1/admin/reload` (header `X-Admin-Token`) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | `fly secrets import` | Langfuse tracing (optional: without them tracing is off) |

### Health checks

| Path | Meaning | How it is used |
|---|---|---|
| `/healthz` | the process serves HTTP | Fly's routing check (`[[http_service.checks]]`) |
| `/readyz` | at least one document's index is loaded (200), or none is (503) | a machine check (`[checks.index_ready]`), and the deploy workflow waits for it on the public URL |

`/readyz` is deliberately not the routing check: if the bucket is briefly unreachable and no
index can be loaded, the chat UI should stay reachable and say so, rather than disappear.

## CI and deploy pipelines

### `.github/workflows/ci.yml` (pull requests, pushes to branches other than `main`)

- **Lint, types, tests:** `uv sync --all-extras`, `ruff check`, `ruff format --check`,
  `pyright`, `pytest -q`. Tests marked `live` (real Claude, Cohere or Tigris calls) are
  excluded by the pytest configuration, so this job needs no secrets.
- **API image builds and starts:** builds the image, starts it the way Fly does (as root, with a
  root-owned `/data`) against an empty local object store and dummy keys, and checks that
  `/healthz` answers, `/readyz` reports no index, the server runs as `app` and `/data` now
  belongs to `app`.

Trade-off on the `ingest` extra: without it, pyright cannot resolve the Docling, pypdf and
RapidOCR imports in `src/ingestion/`, and several ingestion test modules fail at import, so the
job installs it. On Linux, `pyproject.toml` takes PyTorch and torchvision from the CPU-only wheel
index (the runners have no GPU), which keeps the install to a few hundred MB instead of several GB
of CUDA libraries; macOS keeps the regular wheels.

### `.github/workflows/deploy.yml` (pushes to `main`, or run on demand)

1. **checks**: the CI jobs above, reused through `workflow_call`.
2. **smoke eval**: `uv run ragapp eval golden --suite smoke` against the live index in the bucket,
   with real model calls. It exits non-zero when the suite fails; the report is kept as a
   workflow artifact.
3. **deploy**: `flyctl deploy . --config deploy/fly.api.toml --dockerfile Dockerfile
   --remote-only`, then polls `https://ragapp-api.fly.dev/readyz` for up to 3 minutes.

Failing checks always stop the run. A failing smoke eval stops it only when the repository
variable `SMOKE_EVAL_BLOCKING` is `true`; while it is `false` or unset (the current setting), a
failed gate is a warning, the report is published on the run's summary page and the deploy goes
ahead. Errors in the eval itself (a crash, an unknown suite) stop the run either way.

```bash
gh variable set SMOKE_EVAL_BLOCKING --body true    # block deploys on a failing smoke eval
gh variable set SMOKE_EVAL_BLOCKING --body false   # report only
```

Deploys never run concurrently; a newer push waits for the running one. The smoke eval spends
real API credit on every push to `main`.

### Repository secrets

| Secret | Used by | Value |
|---|---|---|
| `ANTHROPIC_API_KEY` | smoke eval | same as the Fly secret (a separate key with its own spend limit is better) |
| `COHERE_API_KEY` | smoke eval | same as the Fly secret |
| `AWS_ACCESS_KEY_ID` | smoke eval | Tigris key; read-only access to the bucket is enough |
| `AWS_SECRET_ACCESS_KEY` | smoke eval | Tigris secret for that key |
| `AWS_ENDPOINT_URL_S3` | smoke eval | `https://fly.storage.tigris.dev` |
| `BUCKET_NAME` | smoke eval | the bucket name |
| `FLY_API_TOKEN` | deploy | a deploy token limited to `ragapp-api`: `fly tokens create deploy -a ragapp-api` |

Deploys are automatic: a push to `main` runs the checks, then the smoke evaluation, then the
deploy. Failing checks stop the run; a failing smoke eval stops it only when
`SMOKE_EVAL_BLOCKING` is `true` (see above), otherwise it is reported. Pushes that change only documentation (`docs/`, `skills/`, Markdown files) skip the
pipeline. **Run workflow** in the Actions tab runs it on demand, e.g. to redeploy.

## First deployment

Run from the repo root, in a terminal where secrets are not echoed. No command below prints a
secret value, except `fly storage create`, whose output is written to a private file.

```bash
# 0. Logged in, the app and its volume exist
fly auth whoami
fly volumes list -a ragapp-api

# 1. Tigris bucket. Sets AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_ENDPOINT_URL_S3,
#    AWS_REGION and BUCKET_NAME as secrets on ragapp-api. The output contains the secret key:
#    keep it in a private file, copy the values into .env by hand, then delete the file.
#    Bucket names are global across Tigris, so pick a distinctive one.
( umask 077; fly storage create -a ragapp-api -n <bucket-name> --yes > ~/ragapp-tigris.txt 2>&1 )

# 2. The remaining Fly secrets, piped from .env (values never on screen).
#    --stage: applied with the next deploy instead of restarting the machine now.
grep -E '^(ANTHROPIC_API_KEY|COHERE_API_KEY|ADMIN_TOKEN|LANGFUSE_[A-Z_]+)=' .env \
  | fly secrets import -a ragapp-api --stage
fly secrets list -a ragapp-api          # names and digests only

# 3. Publish the approved index to the bucket and point the document at it.
#    set -a exports .env so boto3 sees the AWS_* variables.
set -a; . ./.env; set +a
uv run ragapp ingest runs               # pick the approved run's index_version
uv run python scripts/publish_index.py <index_version>
STORAGE_BACKEND=tigris uv run ragapp ingest activate principles_of_public_health \
  --index-version <index_version>

# 4. Deploy. The entrypoint gives /data to the app user on start-up; nothing manual is needed.
fly deploy . -c deploy/fly.api.toml --dockerfile Dockerfile --remote-only

# 5. Verify
curl -fsS https://ragapp-api.fly.dev/healthz
curl -fsS https://ragapp-api.fly.dev/readyz        # 200 with the index_version
fly ssh console -a ragapp-api -C "stat -c '%U %a' /data /proc/1"   # app ... / app ...
fly checks list -a ragapp-api
#    Then ask the three acceptance questions in the chat UI and check the cited pages.

# 6. GitHub repository secrets, piped (values never on screen).
gh secret set -f <(grep -E '^(ANTHROPIC_API_KEY|COHERE_API_KEY|AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_ENDPOINT_URL_S3|BUCKET_NAME)=' .env)
fly tokens create deploy -a ragapp-api --expiry 720h | gh secret set FLY_API_TOKEN
gh secret list
```

## Switching the live index

A new index goes live without a deploy:

```bash
set -a; . ./.env; set +a
uv run ragapp ingest run principles_of_public_health    # locally; stops in awaiting_review
uv run ragapp ingest runs                               # review the run and its report
uv run python scripts/publish_index.py <index_version>  # snapshot + manifest to the bucket
STORAGE_BACKEND=tigris uv run ragapp ingest approve <run_id>
```

`approve` with `STORAGE_BACKEND=tigris` writes the document's pointer in the bucket (and marks
the run approved in the local `ingestion.db`). The API picks it up at its next poll, within 60
seconds; to switch at once:

```bash
curl -fsS -X POST -H "X-Admin-Token: $ADMIN_TOKEN" https://ragapp-api.fly.dev/api/v1/admin/reload
curl -fsS https://ragapp-api.fly.dev/readyz             # shows the new index_version
```

`publish_index.py` only uploads; it never moves a pointer, so an unreviewed index cannot go
live through it.

## Rollback

- **Index:** `STORAGE_BACKEND=tigris uv run ragapp ingest activate <doc_id> --index-version <older>`
  (only versions that were approved before). The API switches within 60 seconds.
- **Code:** `fly releases -a ragapp-api --image` lists the deployed images;
  `fly deploy -c deploy/fly.api.toml --image <image ref>` redeploys one.

## Known limitations

- Ingestion runs on the author's machine; the local `data/bucket/state/active/` pointer and the
  bucket's pointer are separate, so local development can use a different index than production.
  The `ragapp-jobs` app (spec §11.2) would move ingestion next to the bucket.
- One API machine. Sessions and spend live in that machine's SQLite file, so scaling out would
  need a shared store first.
- The smoke eval reads the live index, not the index a change might introduce; index changes are
  checked at review time, before `approve`.

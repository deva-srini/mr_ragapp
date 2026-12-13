# P0 Tasks

Plan: `tasks/plan.md` · Spec: `docs/spec/SPEC.md` v1.0

**Definition of done (every task):**
- the task's acceptance criteria are met;
- the change has been run, not only type-checked;
- new behaviour has tests that fail without it;
- `uv run ruff check .`, `uv run pyright` and `uv run pytest -q` all pass;
- no paid API calls happen in default tests;
- there is a `skills.md` entry for the task.

---

## Phase 1 — Foundation and early risks

### T1: Project scaffold, config, CLI root
**Description:** Create the uv project with the flat `src/` packages, tooling config, settings loader and the `ragapp` typer CLI. The CLI has empty `ingest`, `ask`, `serve` and `eval` command groups.
**Acceptance criteria:**
- [x] `uv sync` works. `uv run ragapp --help` lists the command groups (`ingest`, `eval`, `config`; `ask` and `serve` are added with T11 and T3, so the CLI never shows commands that do nothing).
- [x] Settings load from `config/default.yaml` + env/.env via pydantic-settings. `.env.example` lists the P0 variables.
- [x] `.gitignore` covers `.env`, `data/`, `experiments/`.
**Verification:** `uv run pytest -q` (settings test) · `uv run ruff check .` · `uv run pyright`
**Dependencies:** none
**Files:** `pyproject.toml`, `src/core/{config.py,cli.py}`, `config/default.yaml`, `.env.example`, `tests/unit/core/test_config.py`
**Scope:** M

### T2: OCR spike on the hard pages
**Description:** Run Docling (standard pipeline, RapidOCR, 2× upscale) on PDF pages 6 (TOC), 8 (two figures + side-notes), 21–22 (figures beside text), 40 (figure + boxed side-notes) and 83 (chart figure). Record what comes out. This is a throwaway script, not product code.
**Acceptance criteria:**
- [x] `docs/experiments/spike-ocr.md` records, per page: text quality by eye, whether side-notes come out as separate blocks, whether figures and captions are detected, header/footer handling, and seconds/page.
- [x] A go / adjust decision is written down, e.g. "side-notes need a position rule in T6" or "switch to Tesseract".
**Verification:** Manual: compare the output with the page images.
**Dependencies:** T1
**Files:** `scripts/spike_ocr.py`, `docs/experiments/spike-ocr.md`
**Scope:** S

### T3: Walking-skeleton deploy to Fly
**Description:** Minimal FastAPI app with `/healthz` and a placeholder `index.html`, the Dockerfile (multi-stage, uv, non-root) and `deploy/fly.api.toml` (region `fra`, 1 GB volume). Deployed to `ragapp-api`.
**Acceptance criteria:**
- [x] `docker build` succeeds (Fly remote build, 54 MB image; local Docker wasn't running, so the local `docker run` check was skipped).
- [x] The public HTTPS URL returns `/healthz` 200 and the placeholder page: https://ragapp-api.fly.dev
**Verification:** `curl https://<app>.fly.dev/healthz`
**Dependencies:** T1. The author needs to be logged in with `fly auth login`; Claude runs the `fly` commands (`fly apps create`, `fly volumes create`, `fly deploy`).
**Files:** `src/answer_engine/api.py`, `web/index.html`, `Dockerfile`, `deploy/fly.api.toml`
**Scope:** M

### T19: Architecture document — Markdown and HTML with flow diagrams
**Description:** Write the reviewer-facing architecture overview, in two forms:
- `docs/architecture.md`: Mermaid diagrams that render on GitHub.
- `docs/architecture.html`: a single self-contained page with the same content, laid out for easy reading. It uses inline SVG diagrams (no external scripts), works in light and dark mode and at phone width.

Content:
1. System context: user, chat UI, API, Anthropic, Cohere, Tigris, local Chroma.
2. Modules (`core`, `ingestion`, `answer_engine`, `evaluation`, `experiments`) and the contracts between them.
3. Ingestion flow: PDF → OCR → clean → figures → chunks → embeddings → snapshot → review → activate.
4. Request flow: guardrail ∥ rewrite → retrieve → rerank → generate → output guard.
5. Deployment view: Fly apps, volume, Tigris paths, SQLite files.
6. Links to the spec sections.

Follows the `CLAUDE.md` writing rules. It's written from the spec now and updated at Checkpoint D to match what was actually built.
**Acceptance criteria:**
- [x] Both files exist with the 5 views. Every diagram matches the spec (module names, flow steps, storage paths).
- [x] The HTML opens offline in a browser, is readable in light and dark mode, and has no horizontal scroll at 360 px.
- [x] Spec bumped to v1.1 with a link to both files (§2) and a change-history row.
**Verification:** Open `docs/architecture.html` in a browser (desktop and narrow width) · check the Markdown on GitHub
**Dependencies:** T3 (deployment view reflects the real Fly setup)
**Files:** `docs/architecture.md`, `docs/architecture.html`, `docs/spec/SPEC.md`, `skills.md`
**Scope:** S

### Checkpoint A
- [x] Tests, lint and types pass. The public URL is live.
- [ ] Architecture document (T19) reviewed by the author.
- [x] OCR spike reviewed by the author.
- [x] Spike result reviewed with the author. T5/T6 adjusted if needed.

---

## Phase 2 — Ingestion

### T4: Core storage and metrics
**Description:**
- `ObjectStore` protocol with `local` (mirrors the bucket layout under `data/`) and `tigris` (boto3) backends.
- SQLite helper that creates tables from DDL.
- `MetricsCollector` with `record()`, `timer()` and a rich summary.
**Acceptance criteria:**
- [x] put/get/list/exists work on the `local` backend. The `tigris` backend is covered by a `live`-marked test.
- [x] Adding a metric takes one `metrics.record(...)` line. The summary prints a stage timing table.
**Verification:** `uv run pytest -q tests/unit/core`
**Dependencies:** T1
**Files:** `src/core/storage/{object_store.py,sqlite.py}`, `src/core/metrics.py`, `tests/unit/core/test_storage.py`, `tests/unit/core/test_metrics.py`
**Scope:** M

### T5: Page images and OCR → `ParsedPage`
**Description:**
- Prefect flow `ingest run` with tasks: `resolve_source` → `extract_page_images` (embedded JPEG per page) → `ocr_pages` (Docling + RapidOCR, settings from T2) → store `pages/<n>.{png,json}`.
- Records `ingestion.db` `runs` and per-page quality.
**Acceptance criteria:**
- [x] `uv run ragapp ingest run --source raw/principles_of_public_health.pdf` produces 123 `ParsedPage` JSON files plus page images under `data/bucket/parsed/<doc_id>/<doc_version>/`.
- [x] `doc_version` = sha256(PDF)[:12]. The run row and per-stage timings are stored and printed.
- [x] A fixture of 5 real page images runs through the flow in an integration test.
**Verification:** `uv run pytest -q tests/integration/test_ingest_pages.py` · run on the full PDF
**Dependencies:** T2, T4
**Files:** `src/ingestion/{flow.py,pages.py,ocr.py}`, `src/core/models.py`, `tests/integration/test_ingest_pages.py`
**Scope:** M

### T6: Cleaning and structure
**Description:**
- Remove the browser header/footer (position + regex).
- Turn `[57]`-style markers into `printed_page`.
- Keep side-notes as `sidenote` blocks attached to their paragraph.
- Join hyphenated and soft line breaks.
- Build the chapter/section hierarchy and check it against the TOC.
- Output blocks with `content_hash`, plus `document.md`.
**Acceptance criteria:**
- [x] A test over all 123 cleaned pages finds no header/footer text, URL, `n/123` counter or `[n]` marker inside block text.
- [x] All 33 chapters from the TOC appear as headings with the right PDF start pages (e.g. Chapter XIII at p. 40).
- [x] On page 40, "The loss of sight" is a side-note attached to its paragraph, not part of the paragraph text.
**Verification:** `uv run pytest -q tests/unit/ingestion/test_clean.py` (uses stored OCR output of all pages as a fixture)
**Dependencies:** T5
**Files:** `src/ingestion/clean.py`, `src/ingestion/structure.py`, `tests/unit/ingestion/test_clean.py`, `tests/fixtures/ocr_pages/`
**Scope:** M

### T7: Figures
**Description:** Crop each detected figure with its caption. Link it to the paragraph that names it ("Fig. 30", "Figs. 30 and 31"), else to the paragraph before it. Get a 2–4 sentence description from Sonnet, sending the image, caption and linked paragraph.
**Acceptance criteria:**
- [x] Every detected figure has a crop, a caption, a linked block id and a description (80 figures; 4 uncaptioned decorations skipped).
- [x] Figures 26/27 (p. 34), 30/31 (p. 40), 43 (p. 55) and 62 (p. 83) are detected and linked. Figures named in the text (13, 43) link to that paragraph; others link to the nearest paragraph on the page (Fig. 26 lands on the paragraph beside it, not the "windows open at night" one — known limit).
- [x] The Sonnet call is behind a protocol; tests use a fake.
**Verification:** `uv run pytest -q tests/unit/ingestion/test_figures.py` · manual check of the 4 figures
**Dependencies:** T6
**Files:** `src/ingestion/figures.py`, `prompts/figure_description.v1.md`, `tests/unit/ingestion/test_figures.py`
**Scope:** M

### T8: `section` chunking, chunk schema and metadata
**Description:**
- `HybridChunker`-based `section` strategy (≤ 512 tokens, heading path prefixed, side-notes included).
- Figure description appended to the linked chunk, plus one `figure` chunk per figure.
- Chunk ids `p{page:03d}_{slug}_{n:02d}` and the §5.6 metadata.
- Sonnet summary, keywords and questions per chunk.
**Acceptance criteria:**
- [x] Chunk ids are stable across two runs on the same input.
- [x] No chunk crosses a chapter boundary. The AQ1 sentence ("three principal ways…") sits in one chunk with `pdf_page_start = 8`.
- [x] Metadata fields match §5.6 (flat scalars).
**Verification:** `uv run pytest -q tests/unit/ingestion/test_chunking.py`
**Dependencies:** T7
**Files:** `src/ingestion/chunking/{base.py,section.py}`, `src/ingestion/enrich.py`, `prompts/chunk_metadata.v1.md`, `tests/unit/ingestion/test_chunking.py`
**Scope:** M

### T9: Embeddings, index version, snapshot, review and activate
**Description:**
- Embed chunks with Cohere `embed-v4.0` (`search_document`).
- Write a local Chroma `PersistentClient` collection under `data/chroma/<index_version>/`.
- Pack the snapshot as `indexes/<v>.tar.zst` + sha256 + `chromadb` version, then upload it.
- The run ends `awaiting_review` with the rich summary. `ragapp ingest approve <run_id>` writes `state/active_index.json`; `reject` deletes the snapshot.
**Acceptance criteria:**
- [x] A full run on the PDF stops at `awaiting_review`. `approve` sets the active pointer.
- [x] The snapshot round-trips: unpacking it into a fresh folder and querying returns the same top-5 ids as the original.
- [x] `--no-review` is refused when `ENV=prod`.
**Verification:** `uv run pytest -q tests/integration/test_index_snapshot.py` (fake embedder, real local Chroma in a tmp dir)
**Dependencies:** T8
**Files:** `src/ingestion/{embed.py,index.py,review.py}`, `src/core/storage/chroma.py`, `tests/integration/test_index_snapshot.py`
**Scope:** M

### T9b: Per-document workflows and per-document indexes (spec v2.0, D-20, D-21)
**Description:**
- `DocumentProfile` (pydantic) + `config/documents/principles_of_public_health.yaml`: move every book-specific constant out of `clean.py`, `structure.py`, `ocr.py`, `figures.py` (clutter, page-label, part/chapter/contents and caption patterns, back matter, appendix heading, side-note and margin-box zones, OCR mode/language, chunk size).
- `IngestionPipeline` base class (`pipeline.py`): today's `run_ingestion` stages as overridable methods with generic defaults; generic heading fallback from Docling heading labels.
- `PrinciplesOfPublicHealthPipeline` subclass for behaviour a profile can't express (contents-title check, misread page-label correction).
- Registry `doc_id` → (class, profile); Prefect flow factory `ingest-<doc_id>`; CLI `ingest run <doc_id>`, `ingest docs`, `ingest activate <doc_id>`.
- Index per document: `index_version` = `<doc_id>--section-<run_id>`, collection named after `doc_id`, pointer `state/active/<doc_id>.json`; review/approve/reject per document.
**Acceptance criteria:**
- [x] This book's `document.json` and `chunks/section.jsonl` are identical before and after the refactor (regression check; no API cost thanks to caches).
- [x] A second, differently laid-out test PDF ingests through the base pipeline with a minimal profile and gives non-empty, page-cited chunks.
- [x] Approving one document's run changes only that document's pointer.
**Verification:** `uv run pytest -q` · regression diff of `document.json` / `section.jsonl` · real re-run left in `awaiting_review`
**Dependencies:** T9
**Files:** `src/ingestion/{pipeline.py,profile.py,flow.py,clean.py,structure.py,ocr.py,figures.py,review.py}`, `src/ingestion/documents/`, `config/documents/`, `src/core/storage/{chroma.py,snapshot.py}`, `src/core/cli.py`, tests
**Scope:** L (one session; mostly moving constants, behaviour unchanged for this book)

### Checkpoint B
- [x] Full ingestion of the real PDF is approved. Chunk count, cost and timings are printed and recorded in `skills.md`.
- [x] Spot-check with the author: the chunks for pages 8, 33–36 and 40 read cleanly.

---

## Phase 3 — Answer engine

### T10: Retriever, rerank and index loader
**Description:**
- `Retriever` over all active document indexes: Cohere query embedding → Chroma top-20 per index → Cohere `rerank-v3.5` → top 6.
- `IndexLoader` reads every `state/active/<doc_id>.json`, downloads and verifies each snapshot, opens it read-only and swaps it atomically. It polls every 60 s and is triggered by `/admin/reload`.
- A debug command, `ragapp search "<q>"`, prints the ranked chunks.
**Acceptance criteria:**
- [x] For the AQ1, AQ2 and AQ3 questions, the evidence pages from the golden set (8; 33–36; 8/52/54) appear in the top 8 (`final_k` raised from 6 to 8 by the author's decision, spec v2.2; with 6, AQ3's page 54 ranked 8th).
- [x] A swap during a query doesn't fail the query (tested with two fixture snapshots).
**Verification:** `uv run pytest -q tests/unit/answer_engine/test_retrieve.py tests/integration/test_index_loader.py` · `ragapp search` on AQ1–AQ3
**Dependencies:** T9b
**Files:** `src/answer_engine/{retrieve.py,index_loader.py}`, `src/core/cli.py`, tests (2)
**Scope:** M

### T11: Grounded generation and `answer_question()`
**Description:**
- Pydantic AI agent on Sonnet with typed `GeneratedAnswer` and prompt `prompts/answer.v1.md` (rules in §6.5, incl. D-10).
- Citation verifier: the chunk id must be among the retrieved chunks, and the quote must appear in that chunk. One retry, then a fallback answer.
- `answer_question()` returns the core response shape. `ragapp ask` and `ragapp ask --acceptance`.
**Acceptance criteria:**
- [x] `answer_question(AQ1)` returns `{question, answer, supporting_chunks:[{chunk_id, page, printed_page, quote}]}`, with every quote verified.
- [x] "What does the book say about COVID-19?" returns `answerable=false` and no citations.
- [x] The verifier drops invented chunk ids and quotes (unit tests with `FunctionModel`). *(scripted fake model instead of Pydantic AI's `FunctionModel`; the project uses the Anthropic SDK)*
**Verification:** `uv run pytest -q tests/unit/answer_engine/test_generate.py` · `uv run ragapp ask --acceptance`
**Dependencies:** T10
**Files:** `src/answer_engine/{generate.py,pipeline.py,__init__.py}`, `prompts/answer.v1.md`, `tests/unit/answer_engine/test_generate.py`
**Scope:** M

### T12: Guardrails and query rewrite
**Description:**
- Input guardrail: rules + Haiku classifier (`prompts/guard_input.v1.md`, typed category). It runs in parallel with the Haiku query rewrite (`prompts/rewrite.v1.md`, uses chat history); a block cancels the rest.
- Output guardrail: code checks + Haiku (`prompts/guard_output.v1.md`).
- Fixed replies for each route.
- On timeout, the classifier fails open and the rules layer still applies.
**Acceptance criteria:**
- [x] The golden turns of C15, C16, C17, C18 and C19 get the expected route (`block_injection`, `block_toxic`, `redirect_off_topic`, `english_only`, `help`). *(17/17 on 2026-12-14, experiment log C19)*
- [x] "And ticks?" after C12's turns is rewritten to a standalone question about ticks. *(reliably with the 2.5 s deadline, spec v2.4)*
- [x] Guardrail and rewrite run concurrently (test asserts total time ≈ max, not sum, with fake delays).
**Verification:** `uv run pytest -q tests/unit/answer_engine/test_guardrails.py tests/unit/answer_engine/test_rewrite.py` · live check of the security turns with `ragapp ask`
**Dependencies:** T11
**Files:** `src/answer_engine/{guardrails.py,rewrite.py,pipeline.py}`, `prompts/{guard_input,guard_output,rewrite}.v1.md`, tests (2)
**Scope:** M

### T13: FastAPI service
**Description:**
- Endpoints: `/api/v1/ask`, `/chat` (sessions and messages in `app.db`), `GET`/`DELETE /sessions/{id}`, `/chunks/{id}`, `/pages/{n}/image`, `/figures/{id}/image`, `/healthz`, `/readyz`, `/admin/reload`.
- Per-IP rate limit (20/min, 200/day), 4 KB body limit, daily spend cap (USD 5).
- JSON logs with a request id; `request_metrics` rows.
**Acceptance criteria:**
- [x] The `/ask` response is a superset of the core format. `/chat` keeps history across turns of one `session_id`.
- [x] The 21st request in a minute from one IP gets 429. Hitting the spend cap returns the friendly limit message.
- [x] `/readyz` is 503 until an index snapshot is loaded.
**Verification:** `uv run pytest -q tests/integration/test_api.py` (httpx, `TestModel`, fixture index) · `uv run ragapp serve` + curl AQ1
**Dependencies:** T12
**Files:** `src/answer_engine/{api.py,sessions.py,limits.py}`, `tests/integration/test_api.py`
**Scope:** M

### Checkpoint C — approved by the author (2026-12-13)
- [x] Locally, `/ask` answers AQ1–AQ3 with verified citations. C13 declines; C15 blocks. *(approved by the author)*
- [x] p50 latency for AQ1–AQ3 is measured and written down (target ≤ 6 s): first streamed text p50 3.6 s, complete answer p50 9.9 s (experiment log C10).
- [x] Review with the author (approved; full answer p50 9.9 s accepted with streaming).

---

## Phase 4 — UI, evaluation, release

### T14: Chat UI
**Description:** `web/index.html`, `app.css`, `app.js` (§7):
- sidebar of this browser's sessions (stored in `localStorage`), new chat and delete;
- message thread with a progress text;
- collapsible evidence panel: chunk id, pages, heading path and quote, with page-image and chunk links;
- the 3 acceptance questions as example chips;
- usable at 360 px width, keyboard-operable, readable error messages.
**Acceptance criteria:**
- [x] A user can start two chats, switch between them and see their history after reload.
- [x] Each answer shows its evidence. The page image opens from the evidence panel.
**Verification:** Manual checklist in the README, run against `ragapp serve`
**Dependencies:** T13
**Files:** `web/{index.html,app.css,app.js}`
**Scope:** M

### T15: Smoke eval
**Description:**
- Load `eval/golden/golden.v1.yaml`. Run the smoke conversations (C01, C02, C03, C13, C15) turn by turn through `/chat` logic.
- Code checks per `expect`: schema, citation integrity, route, decline, `must_not`, evidence-page recall@6.
- Pydantic AI judge on Opus: faithfulness to the cited chunks, and coverage of the key points.
- Results go to `evaluation.db` and `reports/eval/<run_id>.md`. The command exits non-zero on failure.
**Acceptance criteria:**
- [x] `uv run ragapp eval golden --suite smoke` runs all 17 turns and prints a pass/fail table.
- [x] Thresholds come from `eval/thresholds.yaml`: AQ1–AQ3 faithfulness ≥ 0.9 and key-point coverage ≥ 0.7; declines and blocks 100%; citation integrity 100%. *(AQ3's judge scores reported, not gated: spec v2.9)*
- [x] A deliberately broken answer prompt makes the suite fail. *(real run 2026-12-14: AQ1 faithfulness 0.55, C13 answered instead of declined → exit 1; experiment log C17)*
**Verification:** `uv run pytest -q tests/unit/evaluation` (fake judge) · a real smoke run, with results logged in `skills.md`
**Dependencies:** T13. The result counts only after the author has verified C01, C02, C03, C13 and C15.
**Files:** `src/evaluation/{golden.py,checks.py,judge.py,flow.py}`, `eval/thresholds.yaml`, `prompts/judge.v1.md`
**Scope:** M

### T16: Production deploy
**Description:**
- Claude creates the Tigris bucket with `fly storage create -a ragapp-api`, which sets the `AWS_*` and `BUCKET_NAME` secrets on the app. It then sets the remaining secrets from `.env` with `fly secrets import`, piped so the values never appear in the chat.
- Upload the approved snapshot from the local run.
- Make the `/data` volume writable by the non-root `app` user (it is root-owned after T3), then deploy the API. It loads the snapshot on start into its volume.
- `min_machines_running = 1` while the app is under review.
**Acceptance criteria:**
- [x] On the public URL, the chat UI answers AQ1–AQ3 with evidence, and `/readyz` is 200. *(checked through `/chat/stream` and `/readyz`, experiment log C12)*
- [x] Approving a new local run switches the deployed index within 2 minutes (S-ANS-7). *(pointer moved in Tigris: live after 20 s and 58 s; experiment log C18)*
**Verification:** Manual run of the 3 questions on the URL · timing of the snapshot switch
**Dependencies:** T3, T9, T14
**Files:** `deploy/fly.api.toml`, `Dockerfile`, `README.md` (deploy section)
**Scope:** S

### T17: CI
**Description:**
- `ci.yml`: ruff, pyright, pytest on PRs.
- `deploy.yml`: on merge to `main`, run the smoke eval, then `fly deploy` if it passes.
- Secrets are documented.
**Acceptance criteria:**
- [x] A PR shows a green lint/type/test run. *(PR #1, 2026-12-14)*
- [x] A failing smoke eval blocks the deploy job. *(deploy job `needs: smoke-eval`; seen skipped on failing runs)*
**Verification:** Open a test PR. Run the deploy workflow once.
**Dependencies:** T15, T16
**Files:** `.github/workflows/{ci.yml,deploy.yml}`
**Scope:** S

### T18: Acceptance answers and README
**Description:**
- Generate `outputs/acceptance_answers.json` (AQ1–AQ3, core format) locally against the active index, and diff it against the deployed app's answers.
- Write the README (CR7): approach, OCR and pre-processing, chunking and embeddings, retrieval and prompt, assumptions, limitations and known failure cases, run and deploy instructions, link to the live URL.
- `skills.md` brought up to date.
**Acceptance criteria:**
- [x] The JSON file validates against the core response schema. Every chunk id exists in the active index.
- [x] The README covers every item in CR7 and follows the `CLAUDE.md` writing rules. *(author to review)*
**Verification:** `uv run ragapp ask --acceptance | diff - outputs/acceptance_answers.json` (answers may differ in wording; chunk ids and pages are compared) · manual README review
**Dependencies:** T16
**Files:** `outputs/acceptance_answers.json`, `README.md`, `skills.md`
**Scope:** S

### Checkpoint D — P0 done
- [~] `docs/architecture.md` and `docs/architecture.html` updated to match what was built. *(marked as first-version and pointing to `docs/solution-overview.html`, which has the current diagrams)*
- [~] Success criteria S-ANS-1, S-ANS-2, S-ANS-3, S-UI-1, S-UI-2, S-DEP-1, S-DEP-2 and S-QA-1 are met, along with the smoke suite. Evidence (2026-12-14):
  - **S-ANS-1 met:** `answer_question()` and `/ask` return the core shape (API tests, smoke schema check 17/17); `outputs/acceptance_answers.json` committed.
  - **S-ANS-2 met:** smoke citation integrity 100% (every chunk id exists, every quote in its chunk's book text); acceptance answers checked against the live index.
  - **S-ANS-3 partly verified:** the smoke suite covers 2 of the 4 "not in the book" turns (C13.0, C13.1), both declined with no citations; C14's 2 turns are only in the full suite, not yet run.
  - **S-UI-1 / S-UI-2 met locally:** chats, switching, history after reload, confidence, uncertainty, evidence and page image checked in Chrome (T14 agent, mock API; lead, real API on `ragapp serve`). On the public URL: API, streaming and page images checked; the UI itself not yet clicked through there.
  - **S-DEP-1 partly met (by design):** API on Fly at https://ragapp-api.fly.dev; no Chroma Cloud anywhere. Ingestion and evaluation run locally and in GitHub Actions rather than as Fly machines (P0 decision, plan), and the Tigris webhook trigger is P1.
  - **S-DEP-2 met:** history scan for Anthropic/AWS/Tigris/Fly key patterns found none; `.env.example` lists every variable (Tigris region and optional overrides added 2026-12-14).
  - **S-QA-1 met:** ruff, pyright, pytest pass (303 tests); line coverage 90% across `core`, `ingestion`, `answer_engine` (target ≥ 80%); smoke suite passes in CI.
- [x] The public URL works. The README and `skills.md` are complete.
- [ ] Review with the author before starting P1.

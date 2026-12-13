# Implementation Plan: Public Health Knowledge Assistant — P0

Source spec: `docs/spec/SPEC.md` v1.0 (locked). Scope: the P0 slice in §20.
Tasks and checkpoints: `tasks/todo.md`.

## Overview

P0 delivers the first public release, end to end:
1. Ingest the 123-page scanned PDF with Docling + RapidOCR, using the `section` chunking strategy.
2. Index it in local Chroma.
3. Answer questions through `answer_question()`, `/ask` and `/chat`: Haiku guardrails and query rewrite, Cohere retrieval and rerank, Sonnet answers with verified citations.
4. Serve the static chat UI.
5. Deploy the API and the index snapshot on Fly.io.
6. Pass the 5-conversation smoke eval.
7. Commit `outputs/acceptance_answers.json`, the README and `skills.md`.

Everything else in the spec is P1 or later:
- the full eval gate
- experiments E1–E5
- incremental updates and the HTML change report
- the reflection loop and memory condensation
- confidence and uncertainty scores
- Langfuse
- the Tigris webhook trigger
- live evaluation

## Architecture decisions for P0 (all from the spec; restated where P0 narrows them)

- **One codebase, flat `src/` packages:** `core`, `ingestion`, `answer_engine`, `evaluation`, `experiments` (§12). In P0 `experiments` is only an empty package.
- **OCR defaults:** RapidOCR, with page images upscaled 2×, until experiment E1 runs (D-13). Spike task 2 confirms the setup works on the hard pages before the full pipeline is built on it.
- **Chunking:** `section` (Docling `HybridChunker`) is the only strategy in P0. The others come with experiment E2.
- **Ingestion runs on the developer machine in P0.** It uploads the index snapshot to Tigris and the deployed API downloads it (§5.7). Running ingestion on a Fly machine, and the webhook trigger, are P1.
- **Review gate (Q9) in minimal form:** a run ends `awaiting_review` and prints a rich summary; `ragapp ingest approve` activates it. The HTML change report is P1.
- **Retrieval is a single pass:** top-k 20, rerank, keep 6. The sufficiency/reflection loop (§6.4) is P1.
- **Answers carry no `confidence` field in P0.** It is an extra key, and the core response format doesn't need it (§6.7 is P1).
- **Observability in P0:** JSON-line logs with a request id, plus `request_metrics` in `app.db`. Langfuse is P1.
- **The P0 smoke judge is our own Pydantic AI judge on Claude Opus.** It scores faithfulness and key-point coverage. RAGAS metrics come with the full gate in P1 (open question 1).
- **One Docker image (D-8).** The API process never imports Docling, so API cold start stays fast even though the image is large.

## Dependency graph

```
T1 scaffold ─┬─ T2 OCR spike ─┐
             ├─ T3 deploy skeleton ───────────────────────────────┐
             └─ T4 core storage ─┬────────────────────────────────┤
                                 └─ T5 OCR pages ─ T6 clean/structure ─ T7 figures ─ T8 chunk+enrich ─ T9 embed+index+snapshot
                                                                                                          │
                              T10 retrieval ─ T11 generation ─ T12 guardrails+rewrite ─ T13 API ──────────┤
                                                                                         ├─ T14 chat UI   │
                                                                                         ├─ T15 smoke eval│
                                                                                         └────────────────┴─ T16 deploy ─ T17 CI ─ T18 outputs + README
```

**Can run in parallel:**
- T2 and T3 (both need only T1).
- T14 and T15 (both need only T13).
- T10 against a small fixture index while T5–T9 run on the full book.

## Task list (details in `tasks/todo.md`)

### Phase 1 — Foundation and early risks
- [x] T1 Project scaffold, config, CLI root
- [x] T2 OCR spike on the hard pages (go / adjust decision)
- [x] T3 Walking-skeleton deploy to Fly (`/healthz` + placeholder page)
- [x] T19 Architecture document: `docs/architecture.md` + visual `docs/architecture.html` with flow diagrams
- [ ] **Checkpoint A**

### Phase 2 — Ingestion (PDF → local Chroma)
- [x] T4 Core storage: ObjectStore (local, tigris), SQLite helper, metrics collector
- [x] T5 Page images + OCR → `ParsedPage` per page (Prefect flow skeleton)
- [x] T6 Cleaning and structure → `document.md` / blocks
- [x] T7 Figures: crop, caption, link, Sonnet description
- [x] T8 `section` chunking + chunk schema + Sonnet metadata
- [x] T9 Embeddings, index version, snapshot, review + activate
- [x] T9b Per-document workflows (base pipeline + profile + subclass) and per-document indexes — spec v2.0
- [x] **Checkpoint B**

### Phase 3 — Answer engine
- [x] T10 Retriever + rerank + index loader
- [x] T11 Grounded generation, citation verifier, `answer_question()`, `ragapp ask`
- [x] T12 Input/output guardrails + query rewrite (Haiku, parallel)
- [x] T13 FastAPI: `/ask`, `/chat`, sessions, evidence endpoints, rate limit + spend cap
- [ ] **Checkpoint C**

### Phase 4 — UI, evaluation, release
- [~] T14 Chat UI (built against a mock API; re-check against T13)
- [ ] T15 Smoke eval (`ragapp eval golden --suite smoke`)
- [ ] T16 Production deploy: API + Tigris snapshot on Fly
- [ ] T17 CI: GitHub Actions
- [ ] T18 `outputs/acceptance_answers.json` + README
- [ ] **Checkpoint D — P0 done**

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Docling layout mis-handles the browser-printout pages: side-notes merged into paragraphs, figures missed, header/footer treated as text | High | T2 spike on pages 6, 8, 21–22, 40, 83 before building on it; position/regex fallbacks in T6; unit tests over all 123 pages |
| OCR quality at ≈120 DPI | Med | 2× upscale; Tesseract as fallback engine via config; E1 in P1 decides properly |
| Large image (Docling + models) makes Fly deploys slow or fail | Med | T3 deploys early; API never imports Docling; multi-stage build with model caching |
| Embedded Chroma snapshot written by one version and read by another | Med | Same image and pinned `chromadb` for ingest and API; snapshot metadata records the `chromadb` version and the API refuses a mismatch |
| Latency over 6 s p50 (guardrail ∥ rewrite + Sonnet + output guard) | Med | Run guardrail and rewrite in parallel; output guard on Haiku with a short prompt; measure in T13/T16; streaming is the V2 answer |
| Golden reference answers not yet verified by the author | Med | T15 can be built on the draft, but the smoke eval only counts as passed after the author marks C01, C02, C03, C13, C15 verified |
| Public endpoint without auth spends API credits | Med | Rate limit + daily spend cap in T13, before T16 makes the URL public for real |
| No Langfuse in P0 makes answer debugging harder | Low | Request id in every log line; `ragapp ask --debug` prints retrieved chunks and prompts |
| Missing API keys / accounts block progress | High | Listed as prerequisites; T3 needs Fly; T5 needs none; T7–T9 need Anthropic + Cohere |

## Prerequisites (author)

- `ANTHROPIC_API_KEY` and `COHERE_API_KEY` are in `.env` (done). Run `fly auth login` (the session has expired); Claude runs the `fly` commands from there.
- Accounts and keys: Anthropic, Cohere, Fly.io (plus a Tigris bucket via `fly storage create`). Langfuse and OpenAI are not needed until P1.
- GitHub repo secrets for CI (T17).
- Verify golden conversations C01, C02, C03, C13, C15 before T15's result counts.

## Resolved questions

1. P0 smoke judge: own Pydantic AI judge on Claude Opus (faithfulness + key-point coverage); RAGAS in P1. Approved.
2. P0 ingestion runs on the developer machine; ingestion on Fly machines in P1. Approved.
3. Figure descriptions and Sonnet chunk metadata stay in P0. Approved.

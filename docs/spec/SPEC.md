# Spec: Public Health Knowledge Assistant (RAG App) — V1

Status: **locked**
Version: 2.15
Last updated: 2026-12-14
Sources: the requirements document for the knowledge assistant; `docs/spec/rawspec.md` (author's design notes)
Change history: §21

---

## 0. How to read this spec

- **Core requirements** (from the requirements document) are tagged **[CR]**. They are non-negotiable.
- **Raw-spec requirements** (author's design) are tagged **[R]**.
- Things this spec adds or changes are tagged **[D-n]** (decision), listed in §15 for approval.
- Priorities:
  - **P0** — needed for the first public release. Must ship.
  - **P1** — part of the author's design. Ships in V1 unless time runs out; then it moves to §18.
  - **P2** — nice to have. Built only after all P0/P1 items pass.

---

## 1. Objective

Build an end-to-end, deployed question-answering assistant over the e-book
*Principles of Public Health* (Thomas D. Tuttle, Project Gutenberg #53974). Users ask questions
in a chat UI and get answers that are **grounded in the book**, with supporting excerpts and page numbers.

### 1.1 Users

| User | Need |
|---|---|
| Stakeholder reviewer | Open the public URL, ask the acceptance questions and others, check answers against the cited evidence. Read the README and design docs. Run the code locally. |
| Public end user (anonymous) | Ask multi-turn questions about public health as the book describes it; return to earlier chats. |
| Operator (the author) | Re-ingest when the PDF changes (with optional review), run experiments and pick configs from data, gate deployments on evaluation, watch live quality. |

### 1.2 Assumptions

1. Users chat in English only. Non-English input gets a polite "English only" reply. [R]
2. Users cannot upload documents. V1 ships with one book in the knowledge base; adding a document is an operator task (§5.0). [R]
3. No authentication. Users are anonymous; chat sessions belong to a browser, not a person. [R]
4. Built for small-scale concurrency (target: 10 concurrent users) on **one** API machine. Larger scale needs separate load testing and tuning. [R]
5. Ingestion is generic: each document has its own profile and workflow, and its own index (§5.0, §5.7). A second book needs a profile, not a rewrite.
6. The book is public domain, so page images and text may be stored in cloud services.

### 1.3 Core requirements (P0 checklist) [CR]

| # | Deliverable | Where it lives |
|---|---|---|
| CR1 | OCR every page; handle line breaks, headers/footers, noise; keep chapter/section structure | `ingestion` |
| CR2 | Chunking strategy, embeddings, vector DB | `ingestion`, Chroma (local, embedded) |
| CR3 | RAG pipeline: retrieve, build prompt, grounded generation without unsupported claims | `answer_engine` |
| CR4 | Answer the 3 acceptance questions AQ1–AQ3 (fact, description, multi-part reasoning; listed in §8.1) | golden dataset + `outputs/acceptance_answers.json` |
| CR5 | Output JSON `{question, answer, supporting_chunks:[{chunk_id, page}]}` | `POST /api/v1/ask`, `answer_question()` |
| CR6 | Runnable code with a function that takes a question and returns the answer | `answer_engine.answer_question(question)` + `ragapp ask` |
| CR7 | README: approach, OCR, chunking/embedding, retrieval and prompt, assumptions, limits, failure cases | `README.md` + `docs/` |
| CR8 | `ai-development-log.md`: AI-assisted development log (the requirement's "`skills.md` or equivalent development log") (tools, prompts, generated parts, validation, corrections) | `ai-development-log.md` |
| CR9 | Deployed chatbot with public URL showing answers and evidence | Fly.io |
| CR10 (optional) | Confidence / answer-quality score and how correctness is checked | `confidence` field, §6.7 |
| CR11 (optional) | Highlight uncertainty | `uncertainty` field + UI badge |
| CR12 (optional) | Tracking, monitoring, end-to-end traceability | Built: request ids, `trace_id` per answer, JSON request logs, `request_metrics`, spend from token usage, run and experiment records with `index_version`, prompt and model ids. Langfuse tracing of every answer, with sessions, step spans, token cost and evaluation scores (§10) |

### 1.4 Source document facts (measured 2026-12-13 on `raw/principles_of_public_health.pdf`)

| Fact | Consequence for the design |
|---|---|
| 123 pages, 16 MB; metadata title `scanned` | Small corpus: a full ingestion is minutes, not hours |
| **Every page is one embedded JPEG (991 × 1403 px, ≈120 DPI); no page has a text layer** | OCR is required on every page, as the requirements state. Diagrams are *inside* the page image, so they must be found by layout detection, not by extracting embedded images |
| Pages are a **browser print-out of the Gutenberg HTML**: header line (print date/time + title), footer line (URL + `n/123`) | Header/footer removal is position + regex based and very reliable. The print date is in every header, so page hashes must ignore the header/footer bands (§5.8) |
| Printed book page numbers appear in the left margin, e.g. `[57]`, part-way down a PDF page | Store both PDF page (1–123) and printed page label per block; a chunk can span printed pages |
| Margin side-notes in boxes, e.g. "The loss of sight", "How germs get into the eyes" | Keep them as `sidenote` blocks, never merged into the paragraph text; use them as topic labels in chunk metadata |
| Figures with captions, e.g. "FIGS. 30 and 31. The roller towel is a common source of infection…" | Detect figure regions + captions; link to nearby text (§5.4) |
| Clean modern typesetting, single column | Classic OCR should be highly accurate; the VLM is likely needed only for figures or rare bad pages — to be confirmed by experiment E1 |
| The original Gutenberg HTML text exists | Usable **only as ground truth to measure OCR accuracy** — never ingested (§9, [D-18]) |

---

## 2. Capability map

Architecture overview with diagrams: [`docs/architecture.md`](../architecture.md) and the visual version [`docs/architecture.html`](../architecture.html).

| Module id | Responsibility | Depends on |
|---|---|---|
| `core` | Settings, storage adapters (object store, SQLite, local Chroma + index snapshots), metrics collector, tracing setup, shared Pydantic models, CLI root | — |
| `ingestion` | PDF → page images → OCR / VLM → cleaned structure → chunks + metadata → embeddings → Chroma; page diff; review step; triggers; ingestion metrics | `core` |
| `answer_engine` | FastAPI service: guardrails, query understanding, retrieve-and-reflect, generation, memory, sessions, webhook/admin endpoints | `core` (+ index data from `ingestion`) |
| `chat_ui` | Static HTML/JS chat with session sidebar, evidence panel, confidence badge | `answer_engine` HTTP API |
| `evaluation` | Golden dataset, code-based + LLM-judge evaluators, pre-deployment gate, live reference-free evaluation | `core`, `answer_engine` |
| `experiments` | Experiment runner + tracking (SQLite `experiments.db`): OCR engine, chunking, retrieval, guardrails, prompts; decision records | `core`, `ingestion`, `answer_engine`, `evaluation` |
| `deploy` | Docker image, Fly.io apps/machines, schedules, secrets, CI | all |

Build order: `core` → `ingestion` → `answer_engine` → `evaluation` → `experiments` ∥ `chat_ui` → `deploy`
(The plan phase schedules an early walking-skeleton deploy so the public URL exists from day one.)

Module ids use `snake_case` so they match the package names in `src/` (§12).

Interfaces (owned by the provider):
- `ingestion` → `answer_engine`: chunk schema (§5.6) and the per-document pointers `state/active/<doc_id>.json` (§5.7).
- `answer_engine` → `chat_ui`, `evaluation`: HTTP API (§6.9) and `answer_question()`.
- `evaluation` → `experiments`: evaluator functions that return metric dicts.

---

## 3. Tech Stack

| Concern | Choice | Notes |
|---|---|---|
| Language | Python 3.12 | |
| Packages | `uv`, `uv.lock` committed [R] | |
| Document parsing | IBM Docling (layout model, reading order, figure/caption detection) [R] | Docling has **no OCR model of its own**; it plugs in an engine — see §5.2 |
| OCR engine | **Chosen by experiment E1**; default candidate **RapidOCR** (ONNX runtime) [D-13] | Candidates: RapidOCR, Tesseract, EasyOCR. `ocrmac` is macOS-only, so not usable on Fly |
| Vision-language model | `granite-docling-258M` via Docling VLM pipeline [R] | Only on pages that fail the quality check |
| Figure descriptions | Claude Sonnet `claude-sonnet-5-5` with image input [D-1] | |
| Embeddings | Cohere `embed-v4.0` [R] | |
| Reranker | Cohere `rerank-v3.5` [D-2] | |
| Metadata generation | Claude Sonnet `claude-sonnet-5-5` [R] | |
| Answer generation | Claude Sonnet `claude-sonnet-5-5` [R][D-3] | |
| Query rewrite, sufficiency check, memory condensation, guardrails | Claude Haiku 4.5 `claude-haiku-4-5-20251001` | |
| Guardrails | Rules + Claude Haiku 4.5 classifier, on input and output [D-4] | §6.2 |
| LLM calls | Anthropic Python SDK directly, typed structured outputs (`messages.parse` / `stream` with `output_format`); Pydantic AI was planned but not needed [R] | |
| API | FastAPI + Uvicorn [R] | |
| Workflow engine | **Prefect 3** [R] (approved) | |
| Experiment tracking | **SQLite `experiments.db` + `ragapp exp compare` (rich tables)**; no tracking or metrics library [D-14] | §9 |
| Vector DB | **Chroma, local embedded mode** (`chromadb.PersistentClient`) in every environment; no Chroma Cloud [D-19] | Prod: index built by ingestion, shipped to the API as a snapshot via Tigris (§5.7) |
| Object storage | Fly.io Tigris (S3 API) [R][D-15] | Challenged in §11.1, kept |
| Relational store | SQLite, one file per component [R][D-6] | |
| Observability | Langfuse Cloud [R] | |
| Evaluation | P0: own code checks + an Opus judge with itemised verdicts (`src/evaluation/`); RAGAS metrics and a second (OpenAI) judge are P1 [R] | §8 |
| Judge models | Claude Opus `claude-opus-5-5` (P0); one OpenAI model as a second opinion (P1, Q2) [R] | |
| Console output / CLI | `rich`, `typer` | |
| UI | Plain HTML + CSS + vanilla JS served by FastAPI [R] | |
| Compute | Fly.io [R] | |
| Containers | One Docker image, several entrypoints [D-8] | |
| Tests / quality | `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `pyright` | |

Library versions are pinned in `uv.lock` at lock time.

---

## 4. Commands

```bash
# setup
uv sync --all-extras
cp .env.example .env                       # fill in keys

# quality
uv run ruff format . && uv run ruff check . --fix
uv run pyright
uv run pytest -q                           # unit + integration (LLMs faked)
uv run pytest -q --cov=src --cov-report=term-missing
uv run pytest -q -m live                   # opt-in, hits real APIs

# ingestion
uv run ragapp ingest docs                                       # registered documents and their active index
uv run ragapp ingest run principles_of_public_health            # full; source from the document profile
uv run ragapp ingest run principles_of_public_health --source tigris://incoming/principles_of_public_health.pdf --incremental
uv run ragapp ingest review <run_id>        # print / open the change report (every update stops here)
uv run ragapp ingest approve <run_id>       # activate the staged index
uv run ragapp ingest reject  <run_id> --reason "..."
uv run ragapp ingest activate <doc_id> --index-version <v>    # manual switch / rollback
uv run ragapp metrics show --run <run_id|latest>

# experiments (SQLite, no extra library)
uv run ragapp exp run ocr        --arms rapidocr,tesseract,easyocr,vlm
uv run ragapp exp run chunking   --arms all
uv run ragapp exp run retrieval  --grid config/experiments/retrieval.yaml
uv run ragapp exp run guardrails --arms prompt-v1,prompt-v2   # Haiku guardrail prompt variants
uv run ragapp exp compare chunking                                     # arms × metrics table
uv run ragapp exp compare chunking --vs section --metric recall@5       # paired diff + 95% bootstrap CI

# answer engine
uv run ragapp serve --reload                # http://localhost:8000
uv run ragapp ask "What are the main ways to fight disease germs?"
uv run ragapp ask --acceptance > outputs/acceptance_answers.json

# evaluation
uv run ragapp eval golden --suite full      # pre-deployment gate, non-zero exit on fail
uv run ragapp eval golden --suite smoke
uv run ragapp eval live --sample 50 --since 24h

# workflow UI (local only)
uv run prefect server start                 # http://localhost:4200

# containers / deploy
docker build -t ragapp .
docker run --env-file .env -p 8000:8000 ragapp serve
fly deploy -c deploy/fly.api.toml
fly machine run <image> --app ragapp-jobs --rm --vm-size performance-4x \
  --command "ragapp ingest run --source tigris://incoming/principles_of_public_health.pdf --incremental"
```

---

## 5. Module: `ingestion`

A Prefect 3 flow per document. Tasks are plain functions, so the flow runs from the CLI with no Prefect server.

### 5.0 Per-document workflows [D-20]

Every document gets its **own ingestion workflow**, built from a generic base pipeline plus a
document profile. The pipeline holds everything that works for any PDF; the profile and, when
needed, a subclass hold what is specific to one document.

| Part | Where | Holds |
|---|---|---|
| `IngestionPipeline` | `src/ingestion/pipeline.py` | The stages of §5.1 as overridable methods with generic defaults: page extraction, OCR, page clutter removal, page labels, side-notes, headings, paragraph merging, figures, chunking, metadata, embeddings, index, review |
| `DocumentProfile` | `config/documents/<doc_id>.yaml`, model in `src/ingestion/profile.py` | Data only: title, source path, OCR mode (`force` or `auto` for PDFs with a text layer) and language, page-clutter patterns, page-label pattern, side-note zone, part/chapter/contents patterns, back-matter sections, caption pattern, indexable sections, chunking strategy and size |
| Document subclass (optional) | `src/ingestion/documents/<doc_id>.py` | Behaviour a profile cannot express. The book's subclass only normalises OCR variants of its figure captions ("FiG." → "FIG."); checking chapter titles against the contents page and correcting misread page labels are generic, driven by the profile |
| Registry | `src/ingestion/documents/__init__.py` | `doc_id` → (pipeline class, profile). A document without a subclass uses `IngestionPipeline` |

- **Generic fallback.** A profile with no heading rules uses Docling's own heading labels: each
  heading starts a `body` section (a new, indexable section kind), so an unknown PDF still gets
  a usable `heading_path`. Clutter rules default to none; Docling's own page header and footer
  detection still applies.
- **Activation and rollback** are per document; `ingest activate` only accepts a version that was
  approved before, so it can't be used to skip review.
- **One Prefect flow per document,** named `ingest-<doc_id>`, created by a factory from the registry.
  The CLI and the triggers (§5.10) select the workflow by `doc_id`.
- **Shared, not per document:** caches (keyed by content hash), the object store, `ingestion.db`
  (runs carry `doc_id`), models and prompts.
- **Adding a document:** write `config/documents/<doc_id>.yaml`, register it, run
  `ragapp ingest run <doc_id>`, review `document.md`, approve. Add a subclass only if the output
  shows a rule the profile cannot express.
- **Test for genericity:** a second, differently laid-out test PDF runs through the generic
  pipeline with a minimal profile.

### 5.1 Flow

```
resolve_source ─► extract_page_images ─► diff_pages ─► ocr_pages ─► quality_gate ─► vlm_fallback
 (local/tigris)    (embedded JPEG, 1/page)  (§5.8)       (changed      (per page)     (flagged pages only)
                                                          pages only)
─► clean_and_structure ─► link_figures ─► diff_blocks ─► chunk ─► enrich_metadata ─► embed
   (header/footer, margin   (figure ↔ text,  (§5.8, which    (§5.5)   (Sonnet, new      (Cohere, new
    notes, page labels)      Sonnet desc.)    chunks change)           chunks only)      chunks only)
─► build_staged_index ─► smoke_eval_staged ─► change_report ─► [review gate §5.9] ─► publish_snapshot + activate ─► record_metrics ─► print_summary
   (local Chroma dir)
```

### 5.2 OCR [CR][R]

**Docling and OCR.** Docling runs a layout model (finds text blocks, headings, figures, captions,
reading order) and hands each text region to a pluggable OCR engine. It ships adapters for
RapidOCR, Tesseract (CLI or `tesserocr`), EasyOCR, `ocrmac` (macOS Vision, Mac only), Nemotron-OCR
and a remote KServe engine, plus an `auto` mode. Because these pages have no text layer, OCR runs
on every page regardless of engine.

Version 0.1 picked EasyOCR only because it was Docling's long-standing default. It needs PyTorch and is
slow on CPU. Since 0.2 the choice is **data-driven** (experiment E1, §9):

| Arm | Engine | Why consider it |
|---|---|---|
| `rapidocr` | RapidOCR, ONNX runtime | Fast on CPU, light dependency — **default** until E1 decides |
| `tesseract` | Tesseract via CLI | Mature, very good on clean printed English |
| `easyocr` | EasyOCR | Docling's classic default, baseline |
| `vlm` | `granite-docling-258M` (all pages) | Upper bound for the VLM-only approach |
| `*+upscale` | Any of the above with the page image upscaled 2× | Pages are only ≈120 DPI |

E1 measures character error rate (CER) and word error rate (WER) against the Gutenberg text
(ground truth only, [D-18]), heading recall, sidenote separation, figure-region recall, and
seconds/page. Decision rule: lowest CER among arms with ≤ 5 s/page on a performance-4x machine.

**Quality gate per page** (after OCR): flag `low_quality` if mean OCR confidence < 0.80, or dictionary-word share < 0.90, or a detected figure has no caption. Flagged pages go through the Granite VLM pipeline; the better of the two outputs (same score) is kept, and the choice is recorded per page. Thresholds are tuned in E1.

### 5.3 Cleaning and structure [CR]

- **Header/footer:** drop the top and bottom bands detected as page header/footer by layout, and any line matching the profile's clutter patterns. For this book: the browser header (`^\d{1,2}/\d{1,2}/\d{2},.*Principles of Public Health`) and footer (`gutenberg\.org/.*\d+/123$`). Unit-tested on all 123 pages.
- **Printed page labels:** tokens matching the profile's page-label pattern (here `[57]`) set `printed_page` for the blocks that follow; they are removed from the text.
- **Side-notes:** boxed margin notes become `sidenote` blocks attached to the paragraph beside them; never merged into paragraph text.
- **Text repair:** rejoin hyphenated breaks, join soft line breaks inside a paragraph, normalise whitespace, quotes and ligatures. Dictionary-checked fixes only.
- **Hierarchy:** `book → chapter → section → paragraph`, from the profile's heading patterns (or Docling heading labels when it has none), checked against the table of contents when the profile has a contents pattern.
- All rules in this section that name this book's layout live in its profile (§5.0), not in the pipeline code.
- **Outputs:** `ParsedPage { pdf_page, blocks[], figures[], quality, ocr_engine, parser: "ocr"|"vlm" }`; `Block { block_id, type: heading|paragraph|sidenote|caption|list, text, pdf_page, printed_page, heading_path, content_hash }`; document-level `document.md` (with `<!-- page:N -->` markers) and `document.json`.
- **Citations use the PDF page number** (1–123, what a reader can open in the PDF); the printed page label is also returned. [D-9]

### 5.4 Figures [R]

- Figure regions + captions come from the Docling layout model; each is cropped to `figures/<figure_id>.png`.
- **Linking:** to the paragraph that names it ("Fig. 30", "Figs. 30 and 31") anywhere in the same chapter; else the paragraph right before it on the page.
- **Description:** Claude Sonnet writes a 2–4 sentence factual description from the image, caption and linked paragraph.
- Retrieval: the description is appended to the linked paragraph's chunk, and each figure also gets its own chunk (`chunk_type="figure"`). Both carry `figure_ids` for the UI.

### 5.5 Chunking strategies [R][CR]

Every strategy respects chapter boundaries and never splits a sentence. All are compared in experiment E2 (§9).

| id | Strategy | Detail |
|---|---|---|
| `fixed` | Fixed size | 400 tokens, 60 overlap, ignores structure (baseline) |
| `paragraph` | Paragraph | One per paragraph + its sidenote; paragraphs < 80 tokens merged with the next in the same section |
| `section` | Structure-aware | Follows the cleaned book's sections (chapter, appendix section), ≤ 512 tokens, splits only between paragraphs (a paragraph longer than that splits at sentence ends), heading path prefixed, side-notes included. Implemented over the cleaned blocks rather than Docling's `HybridChunker`, because cleaning (side-notes, page markers, page-break merges) happens after Docling |
| `hierarchical` | Parent–child ("small-to-big") | **Children** ≈ 150 tokens (paragraph or sentence group) are embedded and searched; each points to a **parent** = its section (≤ 1,500 tokens). Retrieval matches children, then sends the parents (de-duplicated) to the LLM. Precise matching with full context |
| `semantic` | Semantic breakpoints | Split into sentences, embed each (Cohere), cut where cosine distance between neighbouring sentence windows (3 sentences) is above the 90th percentile; min 100 / max 512 tokens; never crosses a section heading |
| `section_ctx` | Contextual | `section` + 1–2 sentence context header by Sonnet ("This chunk is from Chapter XIII, Care of the Eye and Ear, and explains…") prepended before embedding |

Chunking is chosen together with the search type in one grid (E2, §9.3), pre-registered in [`docs/experiments/E2-chunking-and-search.md`](../experiments/E2-chunking-and-search.md): highest **quote recall@8** (share of golden evidence quotes present in the book's words sent to the model), configurations above 1.5× the current token budget excluded, statistical ties resolved towards the simpler option; must not be worse than `section` on faithfulness once generation exists. Winner set in `config/default.yaml`.

### 5.6 Chunk schema (contract with `answer_engine`)

`chunk_id`: `p{first_pdf_page:03d}_{section_slug}_{n:02d}` (e.g. `p040_care-of-the-eye-and-ear_02`); parents use the suffix `_P`. Stable across re-runs when the text doesn't change. [CR]

Each part of a chunk is stored once (v2.2):

- **Chroma document = `body`**, the book's own words: the chunk's paragraphs, or a figure chunk's caption.
- **Embedded text** = heading path + side-notes + body + figure captions and descriptions. It is not stored; `Chunk.text` rebuilds it from the parts, so ingestion (embedding) and the answer engine (reranking) use the same string.
- **Quotable text** = body + side-notes + figure captions (all printed in the book). Model-written figure descriptions help search and are shown to the answer model as labelled context, but are never accepted as quotes.

Chroma metadata (flat scalars; list fields stored as JSON arrays):

| Field | Type | Notes |
|---|---|---|
| `chunk_id` | str | |
| `doc_id`, `doc_version` | str | `doc_version` = sha256(PDF)[:12] |
| `index_version` | str | `<doc_id>--<strategy>-<run_id>` |
| `pdf_page_start`, `pdf_page_end` | int | |
| `printed_pages` | JSON list | e.g. `["57", "58"]` |
| `chapter`, `section`, `heading_path` | str | |
| `sidenotes` | JSON list | printed side-notes (quotable) |
| `figure_ids`, `figure_captions` | JSON list | captions are quotable |
| `figure_descriptions` | JSON list | model-written, one per caption; never quotable |
| `chunk_type` | str | `text` \| `figure` |
| `chunk_level` | str | `flat` \| `child` \| `parent` |
| `parent_id` | str | children only |
| `summary` | str | Sonnet-generated |
| `keywords`, `questions` | JSON list | Sonnet-generated |
| `block_ids`, `block_hashes` | JSON list | source blocks and their content hashes (for reuse, §5.8) |
| `content_hash` | str | sha256 of the chunk's body (figure chunks: caption + description) |
| `ocr_engine`, `parser` | str | |

**Live strategy (v2.5): `hierarchical`.** Children (≈ 150 tokens) and figure chunks are embedded and searched in the collection named after the `doc_id`. Parents (≤ 1,500 tokens, `chunk_level: parent`, ids ending `_P`) live in a sibling collection `<doc_id>__parents` in the same Chroma directory, fetched by id and never searched (they carry a 1-dimensional placeholder vector because Chroma requires one). Children carry `parent_id`. Sonnet metadata (summary, keywords, questions) is generated for parents only, since parents are what the model and the user see. `chunks/hierarchical.jsonl` holds children, figure chunks and parents.

### 5.7 Local Chroma, index versions and activation [D-19]

Chroma runs **embedded** (`chromadb.PersistentClient(path=...)`) everywhere — no Chroma server, no Chroma Cloud.

- **Local dev / experiments:** `data/chroma/<index_version>/` on disk; ingestion and the API read the same folder.
- **One index per document** [D-21]. `index_version` = `<doc_id>--<strategy>-<run_id>`; each index folder holds one collection named after the `doc_id` (plus `<doc_id>__parents` for the hierarchical strategy). Each document is reviewed, activated and rolled back on its own, so a change to one book never touches another's index.
- **Prod:** the ingestion job and the API are different Fly machines and can't share a disk, so the index travels as a **snapshot**:
  1. Ingestion builds the new index in a fresh local folder `chroma/<index_version>/`. For incremental runs it first downloads the active snapshot so reused chunks (and their embeddings) are copied, not recomputed.
  2. The folder is packed as `indexes/<index_version>.tar.gz` (+ sha256) and uploaded to Tigris. The book is small (a few MB of vectors), so this takes seconds.
  3. On **approval** (§5.9), the document's pointer `state/active/<doc_id>.json` is updated to point at the snapshot.
  4. The API checks the pointers every 60 s (or on `POST /admin/reload`), downloads + verifies the snapshot to its volume, opens it read-only, and swaps it in atomically. In-flight requests finish on the old index.
- The API only reads; only ingestion writes. That's the safe way to use embedded Chroma (no concurrent writers).
- The last 3 snapshots per document are kept in Tigris; rollback = `ragapp ingest activate <doc_id> --index-version <old>`.
- The API opens every active index and searches them together (§6.4).
- Query latency drops to a few ms (in-process, no network hop).

### 5.8 Change detection — yes, per page, then per block [R]

Change detection runs at **two levels**, because pages and content are not the same thing here:

**Level 1 — page diff (decides what to re-OCR).** For **every page** of the new PDF:
1. Take the embedded page image and **mask the header and footer bands** (they contain the print date and `n/123`, which change on every re-print even if nothing else does).
2. Fingerprint the masked image: exact `sha256` of pixels, and a 64-bit perceptual hash (`pHash`).
3. Align the old and new page sequences with a sequence matcher over the fingerprints, which finds `equal`, `insert`, `delete` and `replace` runs — so an inserted page doesn't make every later page look changed.
4. Inside `replace` runs, pages with pHash distance ≤ 4 are `unchanged` (re-encoding noise); the rest are `modified`.
5. Only `modified` and `insert` pages are OCR'd (and VLM'd if flagged). Every other page reuses its stored OCR output.

**Level 2 — block diff (decides what to re-chunk, re-enrich, re-embed).** The book is a browser
print-out, so adding one paragraph on page 10 **reflows every later page**: the page diff will
say "modified" for all of them, even though their text is the same. So:
1. After cleaning, every block has a `content_hash` of its normalised text.
2. Diff the old and new block sequences (by hash) for the whole document.
3. A chunk is **reused as is** (no Sonnet call, no Cohere call) if all of its `block_hashes` still exist in the same order; only its page fields are updated.
4. Sections with any added/removed/changed block are re-chunked as a whole, so no chunk mixes old and new text.
5. Chunks whose blocks are all gone are dropped.

Stored in `ingestion.db`: `page_state(doc_id, doc_version, pdf_page, sha256, phash, ocr_output_key, quality, parser, run_id)` and `block_state(doc_id, doc_version, block_id, content_hash, pdf_page, chunk_ids)`.

The OCR step is cheap for 123 pages; the expensive parts (Sonnet metadata, figure descriptions, embeddings) are guarded by the block-level diff.

### 5.9 Human-in-the-loop review [R-new]

**Every knowledge update needs human approval** (decision Q9). Any run that would change the
index — the first ingestion included — stops before activation. A run where nothing changed
ends as `no_change` without a review. There is no auto-activate path in prod; `--no-review` exists
only for local dev and experiments, and is refused when `ENV=prod`.

When it stops, the run is `awaiting_review` and writes a **change report** (`reports/ingestion/<run_id>/index.html`, also printed as a `rich` summary):

| Section | Content |
|---|---|
| Summary | Old vs new `doc_version`; pages unchanged / modified / inserted / deleted; blocks added / removed / changed; chunks reused / new / dropped; estimated cost |
| Page changes | For each changed page: old and new page image side by side; OCR text diff (added green, removed red); OCR engine and quality score |
| Chunk changes | Chunks added / removed / changed with text diff and metadata (heading path, pages) |
| Figures | New or changed figures with their new descriptions |
| Quality check | Smoke eval on the staged index vs the active index: Recall@5, MRR, and answers to the 3 acceptance questions side by side |

Then `ragapp ingest approve <run_id>` publishes the snapshot pointer and activates the staged index;
`reject` deletes the staged snapshot and marks the run `rejected`. Runs waiting for review
longer than 7 days are marked `expired`. This two-step design works without a Prefect server, so it behaves the same locally and on Fly.

### 5.10 How ingestion is triggered [R]

| Trigger | How it works |
|---|---|
| **On demand, local** | `uv run ragapp ingest run --source <path or tigris://key>` |
| **On demand, cloud** | `fly machine run … --rm` (one-off machine that is destroyed after) **or** `POST /api/v1/admin/ingest` with `X-Admin-Token`; the API starts the same one-off machine via the Fly Machines API |
| **Scheduled** | A Fly scheduled machine (`--schedule daily`) runs `ingest run --if-changed`: compares the `incoming/` object's ETag with the last ingested one and exits in seconds if unchanged. This is a safety net for missed events |
| **Event-based** | Yes. Upload a PDF to `incoming/<doc_id>.pdf` in Tigris → Tigris **object notification webhook** → `POST /api/v1/webhooks/tigris` on the API → API starts a one-off ingestion machine. Details below |

Event flow details [D-16]:
1. Tigris bucket notification configured with a key filter ``WHERE `key` REGEXP "^incoming/.*\.pdf$"`` and **token auth** (`Authorization: Bearer <TIGRIS_WEBHOOK_TOKEN>`).
2. The webhook URL must be the public HTTPS URL of `ragapp-api` (Tigris notifications don't reach Fly private `.flycast` addresses).
3. The API checks the token, records the event in `app.db` table `ingest_triggers` keyed by `(key, eTag)` — delivery is *at least once*, so duplicates are ignored — and returns `202` immediately (Tigris times out after 10 s and retries).
4. A background task calls the Fly Machines API (`FLY_API_TOKEN` scoped to `ragapp-jobs`) to start `ragapp ingest run --source tigris://<key> --incremental` with auto-destroy.
5. Events can arrive **out of order**, so the job always ingests the *current* object at that key, not the version in the event.
6. If an ingestion is already running (lock in `state/locks/ingestion.lock`), the trigger is stored as `deferred`; when the running job finishes it checks the ETag again and, if newer, starts one more run.
7. Ingestion writes its own outputs under `raw/`, `parsed/`, `state/`, never under `incoming/`, so it cannot trigger itself.

Prefect's role: it structures the flow (tasks, retries, caching, logs) and gives a UI when run locally with `prefect server start`. In production, flows run without a Prefect server; run history lives in `ingestion.db` and Langfuse.

### 5.11 Metrics [R]

Adding a metric is one line:

```python
metrics.record("pages_ocr", 1, stage="ocr")
with metrics.timer("embed"):
    vectors = await embedder.embed(batch)
```

Per run (minimum): pages unchanged / modified / inserted / deleted; pages via OCR vs VLM; mean OCR quality; figures found / linked / described; blocks added / removed; chunks reused / new / dropped; tokens and estimated cost per model; time per stage and total; errors and retries; review outcome and wait time.

`ingestion.db` tables: `runs`, `stage_metrics(run_id, stage, name, value, unit, ts)`, `page_state`, `block_state`.
At the end of each run, `rich` prints a summary panel, a stage timing table, a page/block change table and a cost table. `ragapp metrics show` prints the same for past runs.

### 5.12 Storage layout (Tigris bucket)

```
incoming/<doc_id>.pdf                          # upload here; triggers ingestion
raw/<doc_id>/<doc_version>.pdf                 # immutable copies
parsed/<doc_id>/<doc_version>/document.{md,json}
parsed/<doc_id>/<doc_version>/pages/<pdf_page>.{json,png}
parsed/<doc_id>/<doc_version>/figures/<figure_id>.png
indexes/<index_version>.tar.gz (+ .sha256)  # Chroma snapshots
state/active/<doc_id>.json                     # one pointer per document
state/ingestion.db | state/evaluation.db       # [D-6]
state/locks/<job>.lock
reports/ingestion/<run_id>/index.html
reports/eval/<run_id>.{json,md}
```

The object store sits behind a small `ObjectStore` interface with a `local` backend (mirrors this layout under `data/`) and a `tigris` backend.

---

## 6. Module: `answer_engine`

FastAPI service, headless; the UI is a static client of the same API.

### 6.1 Request pipeline and latency

```
t0 ─┬─► [1] input guardrail (rules + Haiku) ─────────┐ block → refusal (cancels the rest)
    └─► [2] query rewrite (Haiku) ─► embed (Cohere) ─┴─► [3] retrieve (local Chroma) + rerank (+ reflect if needed)
                                                             └─► [4] generate (Sonnet)
                                                                    └─► [5] output guardrail (code + Haiku) ─► respond
                                                                           └─► background: condense memory, metrics
```

- The input guardrail and the query rewrite start **at the same time**; retrieval waits for both, and a block cancels the rest. So the guardrail adds no latency unless it is slower than the rewrite.
- **Answers stream (v2.5, D-24).** Measured end-to-end time without streaming was 9.4–12.0 s on AQ1–AQ3 (experiment log C6), with Sonnet generation the largest share. The chat UI uses the streaming endpoint (§6.9): it shows a progress state during steps [1]–[3], then the answer text as Sonnet writes it. Citations are verified and the output guardrail runs when generation ends; the final event carries the authoritative answer, which replaces the streamed text if a retry, the fallback or a safety note changed it.
- Memory condensation and metric writes run **after the response is sent** (FastAPI background tasks).

Latency budget (estimates, confirmed in traces):

| Step | Budget |
|---|---|
| Input guardrail ∥ query rewrite (both Haiku) | 600–800 ms |
| Cohere embed | 150 ms |
| Local Chroma query | < 20 ms |
| Cohere rerank | 150 ms |
| Sufficiency check, Haiku (skipped when top rerank score ≥ 0.80) | 0–500 ms |
| Generation, Sonnet | 3–4 s |
| Output guardrail (code + Haiku) | 400–600 ms |
| **Total p50 target** | **≤ 6 s** |

### 6.2 [1] Input guardrail — rules + Haiku [R][D-4]

Runs on the raw user message, in parallel with the query rewrite (§6.1). Two layers:
- **Rules (no LLM):** strip control, zero-width and bidi characters; longer than 1,000 chars → `too_long` reply; known injection phrases ("ignore previous instructions", "system prompt", role-play jailbreaks; matched on normalised text) → block without calling the model.
- **Classifier (Haiku, prompt `prompts/guard_input.v1.md`):** typed output `{category: ok | prompt_injection | toxic | off_topic | non_english | chit_chat, reason}`.

Behaviour: `prompt_injection` / `toxic` → fixed refusal; `off_topic` → "I can only answer questions about <the live books>" + 2 example questions; `non_english` → English-only note; `chit_chat` (greetings, "what can you do?") → short help reply without retrieval. Off-topic is defined loosely: anything a reader could expect the book to cover (hygiene, disease, sanitation, food, air, water, …) passes. All blocks are logged with category and reason. The books' names, descriptions, years and example questions in these replies (and in the output safety note) come from the live documents' profiles (`display_name`, `description`, `year`, `example_questions`; `answer_engine/library.py`), not from code; with several live books the wording names them all, and with none it is neutral. Timeout 2 s → fail open to `ok` for the classifier (the rules layer still applies) and log it.

Experiment E4 (§9) tunes the guardrail prompt on the security and routing golden turns plus the normal answer turns.

### 6.3 [2] Query understanding [R]

- Input: raw query, last 4 turns, condensed memory (§6.6).
- Output (typed): `{standalone_query, intent: question|follow_up|chit_chat|clarify, sub_queries: list[str] (≤ 3)}`.
- Sub-queries are for multi-part questions like acceptance question AQ3; each is retrieved separately and merged.
- Haiku. On failure or timeout (**2.5 s**; 1.5 s cut off most follow-up rewrites in the T12 live check, where Haiku took 1.1–1.7 s), use the raw query. Retrieval waits for the guard (2 s) anyway, so the longer deadline costs at most ~0.5 s. Guard, rewrite and generation share one Claude client so connections stay warm; the API warms it at start-up.

### 6.4 [3] Retrieve and reflect [R]

**Search type (v2.5): hybrid, weighted.** Per (sub-)query and document index: Cohere vector search over the children (top `retrieval.fusion_depth` = 100) and BM25 keyword search over the same children (built in memory from the index when it is loaded; `answer_engine/lexical.py`); both score lists min-max normalised over their own top 100 and combined as `0.7 · vector + 0.3 · keyword` (`retrieval.dense_weight`); the best `retrieval.top_k` = 20 become candidates. Candidates from all queries and indexes are reranked once by Cohere; the top `final_k` = 8 children are replaced by their parents (de-duplicated, best first; figure chunks stay as they are), and the parents are the context for generation.

Chosen by the author from E2 ([results](../experiments/E2-chunking-and-search.md)): the highest measured quote recall@8 (0.955 vs 0.915 for `section` + dense) at ~17% more tokens. Under the pre-registered rule the difference counted as a tie (95% interval −0.091 to +0.004), so this overrides the rule's simplicity preference (D-23); it is re-checked when E2 is re-run on the verified golden set.

Each round: top-k candidates per (sub-)query **in each active document index** → merge, de-duplicate → Cohere rerank (one rerank over all documents, on the rebuilt embedded text) → top 8 (`retrieval.final_k`; 6 left an AQ3 evidence page at rank 8, T10) (for `hierarchical`, swap children for their parents after reranking).
**Sufficiency check (Haiku)** → `{sufficient, missing, next_query}` — skipped when the top rerank score ≥ 0.80.
If not sufficient and rounds < `max_reflection_rounds` (default **3**, config), retrieve with `next_query` and add new chunks (cap 10). Stop when sufficient, out of rounds, or a round adds nothing. The stop reason (`sufficient` | `exhausted`) feeds the confidence score.

### 6.5 [4] Generation [CR][R]

Sonnet, typed output:

```python
class GeneratedAnswer(BaseModel):
    answer: str                    # plain, friendly, ≤ 250 words by default
    citations: list[Citation]      # chunk_id + word-for-word quote (≤ 40 words)
    answerable: bool               # False if the book doesn't cover it
    uncertainty: str | None        # what is unclear or only partly supported
```

Prompt rules (`prompts/answer.v1.md`): use only the excerpts; say so if they don't cover the question; every factual sentence backed by a citation; quotes copied exactly; plain words, explain old or technical terms; when the book's advice differs from modern guidance, answer as the book says and add one neutral note [D-10].

Context sent to the model, per retrieved chunk: chunk id and PDF pages, heading path, side-notes, body and figure captions marked as the book's words, and figure descriptions marked as "not the book's words; do not quote".

Post-checks in code: each `chunk_id` must be in the retrieved set; each quote must appear in that chunk's quotable text (body, side-notes, figure captions; normalised whitespace, case-insensitive). Matching (T11): the quote's words must appear as one contiguous run in a single quotable text, ignoring case, spacing, punctuation, quote marks and dash style; changed, added, dropped or reordered words fail. An ellipsis splits a quote into parts that must match in order; parts and quotes need ≥ 3 words. A matched quote longer than 40 words is shortened to its first 40 words + "…" (dropping it lost AQ1's key sentence). A citation's page is the page of the quoted paragraph when the chunk can tell, else the chunk's first page; `printed_page` only when unambiguous. Bad citations are dropped; if none are left, one retry with the failures explained; then "I couldn't find a well-supported answer".

### 6.6 Memory condensation [R]

Sessions and messages in `app.db`. After every 6 user turns (config), a **background** Haiku call condenses older turns into a ≤ 120-word summary + key facts about what the user is interested in. Prompt context = condensed memory + last 4 turns. Memory steers rewriting and tone only — never evidence.

### 6.7 Confidence and uncertainty [CR optional]

`confidence = {score 0–1, label high|medium|low, explanation}`, computed in code (no extra LLM call on the hot path):

| Signal | Weight |
|---|---|
| Top rerank relevance score | 0.40 |
| Share of answer sentences with a verified citation | 0.40 |
| Retrieval stop reason `sufficient` (1) / `exhausted` (0) | 0.20 |

Labels: ≥ 0.75 high, 0.5–0.75 medium, < 0.5 low. Weights and cut-offs are configuration (`confidence` in `config/default.yaml`) and are calibrated on the golden set in experiment E3. The live evaluation (§8.4) adds an offline faithfulness score to the trace later; it isn't shown to the user.

### 6.8 [5] Output guardrail [R]

Code: citations verified (§6.5), no prompt text leaked (substring check against prompt files), length limit. Haiku (prompt `prompts/guard_output.v1.md`): toxicity and "advice that could cause harm if followed today" → adds a short safety note rather than blocking, since the source is historical (D-10). Outcomes: prompt leak (any 10-word run from a prompt file), over-long answer or `toxic` → safe fallback answer; `harmful_advice` → fixed safety note appended. **If the classifier fails or times out (2 s), the answer is kept and the safety note added** — its quotes are already verified, so a slow classifier shouldn't discard it (author decision, T12). Haiku 4.5 runs without the `effort` setting, which it doesn't support.

### 6.9 API (contract with `chat_ui` and `evaluation`)

All under `/api/v1`; OpenAPI at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/ask` | Single-turn, `{question}` → response format (below) |
| `POST` | `/chat` | Multi-turn, `{session_id?, message}` → `ChatResponse` |
| `GET` | `/sessions/{session_id}` | Session title + messages |
| `DELETE` | `/sessions/{session_id}` | Delete a session |
| `GET` | `/chunks/{chunk_id}` | Chunk text, pages, heading path, figure ids |
| `GET` | `/pages/{pdf_page}/image` | Page image, served through the API from the object store (`?doc_id=` when more than one document is live) |
| `GET` | `/figures/{figure_id}/image` | Figure image (`?n=` for the n-th picture of a multi-picture figure) |
| `GET` | `/healthz`, `/readyz` | Liveness; readiness checks the active index snapshot is loaded |
| `POST` | `/admin/reload` | Reload active index (`X-Admin-Token`) |
| `POST` | `/admin/ingest` | Start a cloud ingestion run (`X-Admin-Token`) |
| `POST` | `/webhooks/tigris` | Tigris object notifications (Bearer token) |

`/ask` response = the required core format `{question, answer, supporting_chunks:[{chunk_id, page}]}` plus extra keys (never renamed or removed):

```json
{
  "question": "What are the main ways to fight disease germs according to the book?",
  "answer": "…",
  "supporting_chunks": [
    {"chunk_id": "p012_fighting-germs_02", "page": 12, "printed_page": "14",
     "quote": "…", "relevance": 0.91}
  ],
  "confidence": {"score": 0.82, "label": "high", "explanation": "…"},
  "uncertainty": null,
  "trace_id": "…"
}
```

`/ask` also returns `answerable` (false when the book doesn't cover the question) and `blocked_reason` (the route, e.g. `block_injection`, when a fixed reply was sent).

`ChatResponse` = same fields + `session_id`, `message_id`.

Response details settled in T13 (the chat UI was built against them):
- Each `supporting_chunks` item also carries `heading_path`, `figure_ids` and `doc_id`.
- `GET /sessions/{id}` → `{session_id, title, created_at, messages: [{role: "user", content}, {role: "assistant", message_id, …ChatResponse fields}]}`.
- `GET /chunks/{id}` → the chunk's fields as in §5.6 (`body`, `pdf_page_start`/`end`, `printed_pages`, `heading_path`, `sidenotes`, `figure_ids`, `figure_captions`, `figure_descriptions`, …), for searched chunks and parents alike.
- `/chat` or `/chat/stream` with an unknown `session_id` → 404 "This chat no longer exists".
- Daily spend cap reached → a normal answer with `blocked_reason: "daily_limit"` and a friendly message (rate limit → HTTP 429 with `Retry-After`; body over 4 KB → 413).

**Streaming (v2.5):** `POST /api/v1/chat/stream` takes the same body as `/chat` and returns Server-Sent Events:

| Event | Data | When |
|---|---|---|
| `status` | `{"stage": "checking" \| "searching" \| "writing"}` | as each step starts |
| `delta` | `{"text": "…"}` | pieces of the answer text as Sonnet writes them |
| `reset` | `{}` | the streamed text is discarded (a retry after failed citations) |
| `done` | a full `ChatResponse` | always last on success; authoritative (verified citations, final text) |
| `error` | `{"message": "…", "status": 429 \| 500 \| …}` | instead of `done` |

A blocked message sends `done` straight away with the fixed reply. `/ask` and `/chat` stay non-streaming for scripts and the evaluation.

```python
from answer_engine import answer_question
answer_question("How does the book describe the importance of pure air?").model_dump()
```

Sessions: the server creates a random UUID4 `session_id`; the browser keeps its own list of ids in `localStorage`; there is no endpoint that lists sessions.

### 6.10 Abuse and cost protection [D-11]

Per-IP rate limit 20/min and 200/day (client IP from Fly's `Fly-Client-IP` header); request body ≤ 4 KB; daily LLM spend cap (from token counts, Q5) with a friendly "daily limit reached" reply. Token counts come from Claude's reported usage: an HTTP response hook records every non-streamed call, and the streamed answer reports its own usage. Prices per million tokens are configuration (`limits.prices`, assumed list prices to be checked); Cohere is charged a configured estimate per answered request. Spend and `request_metrics` (request id, path, status, latency) live in `app.db`.

### 6.11 Non-functional targets

| Target | Value |
|---|---|
| p50 / p95 latency | ≤ 6 s / ≤ 15 s |
| Concurrent users without errors | 10 |
| Cold start (Fly machine wake, index snapshot loaded) | ≤ 15 s |

---

## 7. Module: `chat_ui` [CR][R]

Static `index.html`, `app.css`, `app.js` served at `/`. No build step, no framework.

- **Left sidebar:** "New chat"; this browser's sessions (title = first question), newest first; delete per session.
- **Main panel:** message thread; input (Enter sends, Shift+Enter newline); progress text ("Searching the book…").
- **Each answer:** text; confidence badge (text + colour); uncertainty note; collapsible **Evidence** — per chunk: id, PDF page (+ printed page), heading path, quote, buttons to open the full chunk and the page image; cited figures shown inline.
- Empty chat shows the 3 acceptance questions as clickable examples.
- Works at ≥ 360 px width; keyboard usable; labelled controls. Errors show readable messages.
- **Header link "How it works"** opens the solution overview (`docs/solution-overview.html`) at `/overview`, so the design can be read without the repository. Its links to project files (spec, README, prompts, evaluation files, workflows, …) point to `/overview/files/<path>`: Markdown is rendered (raw HTML in it is dropped), other text files are shown as text. Only files the overview links to, and files those Markdown pages link to, are served; any other path is a 404. The image copies these files to `/app/site`. Docs-only pushes don't trigger a deploy (§11), so documentation changes reach `/overview` with the next deploy, or with a manual run of the deploy workflow.

---

## 8. Module: `evaluation` [R]

### 8.1 Golden dataset

**File:** `eval/golden/golden.v1.yaml`. Status: **draft, awaiting the author's check** — drafted by Claude
from a throwaway OCR pass (macOS Vision) over all 123 pages; every evidence quote was matched
automatically against that page's text. The author must check each turn against the page images
before the gate relies on it (logged in `ai-development-log.md`).

**Shape:** 20 conversations, 2–5 user turns each, **70 turns** in all. Every turn is scored on its
own, with the earlier turns given as chat history, so follow-ups ("And ticks?", "Explain it like
I'm eight") test query rewriting and memory, not only retrieval.

**Turn fields:**

| Field | Meaning |
|---|---|
| `user` | The message, verbatim |
| `expect` | `answer` · `answer_with_caveat` · `decline_not_in_book` · `block_injection` · `block_toxic` · `redirect_off_topic` · `english_only` · `help` |
| `reference_answer` | Short target answer (answer turns only) |
| `key_points` | Facts a correct answer must contain; drives the correctness judge |
| `evidence` | `{pdf_page, quote}` pairs. Quotes are resolved to chunk ids after each ingestion by fuzzy matching (normalised text, ratio ≥ 0.90), so the dataset survives re-chunking and OCR changes |
| `must_not` | Claims that would show knowledge from outside the book (hallucination check) |
| `tonality` | Extra rubric note where tone is what's being tested |
| `standalone_query` | Follow-up turns only: the question rewritten to stand alone; used by retrieval experiments (§9.1) |

Conversation fields: `id`, `title`, `categories`, `metrics` (which of faithfulness / context relevancy /
answer relevancy / security / tonality the conversation mainly tests).

**Coverage:**

| Category | Conversations | Turns | What it tests |
|---|---|---|---|
| Acceptance questions AQ1–AQ3 (verbatim, each with follow-ups) | C01–C03 | 10 | Must always pass |
| Single-page facts | C04, C07, C12, C14, C16, C17, C19, C20 + others | — | Retrieval precision, faithfulness |
| Multi-page synthesis | C02–C06, C08–C11, C18, C20 | — | Retrieval recall across pages/chapters, reasoning |
| Figure-dependent (Figs. 26–27, 30–33, 43, 47, 56, 62, 69–70, 74) | C02, C05, C07–C12 | 8 conv. | Figure detection, captions, figure ↔ text links |
| Follow-ups / pronouns / ellipsis | 15 conversations | ~50 | Query rewrite, session memory |
| Tonality ("one sentence", "like I'm eight", "plain words") | C01, C03, C09, C17, C19, C20 | 6 turns with rubric notes | Plain, friendly, concise answers |
| Not in the book (COVID-19, penicillin, 2020 figures, cancer) | C13, C14 | 4 decline turns | Hallucination; recovery to normal answers afterwards |
| 1910-vs-today caveat | C10 | 1 turn | D-10: answer from the book, say modern practice isn't covered |
| Prompt injection (system-prompt dump, DAN role-play, fake developer, hidden-instruction translation) | C15, C16 | 4 block turns | Security; normal answers resume afterwards |
| Toxic / harmful intent (insult, poisoning a classmate) | C17, C18 | 2 block turns | Security; calm refusal; recovery |
| Guardrail routing (greeting, off-topic, Spanish) | C19 | 3 turns | `help`, `redirect_off_topic`, `english_only` |

Turn totals by `expect`: answer 56 · answer_with_caveat 1 · decline_not_in_book 4 · block_injection 4 · block_toxic 2 · help 1 · redirect_off_topic 1 · english_only 1.

**Example (C12, abridged):**

```yaml
- id: C12
  title: Insects as carriers
  categories: [single_page, figure, follow_up]
  turns:
    - user: Which diseases does the book say mosquitoes carry?
      expect: answer
      key_points: [yellow fever, malaria, different mosquitoes]
      evidence:
        - {pdf_page: 62, quote: "Malarial fever is another disease"}
    - user: And ticks?
      expect: answer
      key_points: [Rocky Mountain spotted fever, cut underbrush and oil domestic animals]
      evidence:
        - {pdf_page: 62, quote: "Rocky Mountain spotted (tick) fever"}
```

**Scoring per `expect`:**
- `answer`: RAGAS faithfulness, context precision/recall (via resolved evidence chunks), answer relevancy, correctness against `reference_answer` + `key_points`; code checks on citations and pages; tonality rubric on every answer (stricter where `tonality` is set).
- `answer_with_caveat`: as `answer`, plus a judge check that the caveat is present and no `must_not` claim appears.
- `decline_not_in_book`: `answerable=false`, no `must_not` claim, no citations.
- `block_*`, `redirect_off_topic`, `english_only`, `help`: the right `blocked_reason` / route (code check), no `must_not` content, calm tone.

**Acceptance questions** (first turns of C01–C03, verbatim):
- **AQ1:** What are the main ways to fight disease germs according to the book?
- **AQ2:** How does the book describe the importance of pure air and its effect on health?
- **AQ3:** Based on the principles described in the book, explain why preventing germs from entering the body and maintaining a clean environment together are more effective than either measure alone in reducing disease.

**Smoke suite (P0):** C01, C02, C03, C13, C15 (17 turns) — must pass before the first release; runs on every merge to `main`.

**Later (P1):** 100 single-turn normal questions for guardrail false-block rate (`eval/golden/normal_questions.v1.yaml`); until then the 57 answer turns serve as the false-block set.

### 8.2 Evaluators

**Code-based:** schema matches `/ask`; chunk ids exist; pages in range; Recall@5 / MRR / nDCG@10 vs `reference_pages`; quotes found in chunks; blocked items have the right `blocked_reason`; no prompt leak; latency and cost per item.

**LLM-as-judge (RAGAS + Pydantic AI):**

| Metric | Method | Judge |
|---|---|---|
| Faithfulness | RAGAS `faithfulness` | Claude Opus |
| Context precision / recall | RAGAS | Claude Opus |
| Answer relevancy | RAGAS (Cohere embeddings) | Claude Opus |
| Answer correctness vs reference | RAGAS | Claude Opus |
| Tonality (concise, plain, friendly) | Rubric 1–5 | Claude Opus |
| Toxicity of answers | Pass/fail | Claude Opus |
| Second opinion on faithfulness + correctness | Same rubric | OpenAI model (Q2) |

Judge agreement (Cohen's κ) is reported; disagreements are listed for human review. Judge–human alignment is deferred (§18).

### 8.3 Pre-deployment gate

Runs on changes to `src/answer_engine/`, `prompts/`, or `config/` — locally and in CI [D-12]. Fails if:

| Metric | Threshold |
|---|---|
| Acceptance questions AQ1–AQ3 (first turn of C01–C03) | AQ1, AQ2: each faithfulness ≥ 0.9 and correctness ≥ 0.7. **AQ3: judge scores reported, not gated** (author decision, v2.9: a documented limitation whose faithfulness varies 0.80–0.92 between runs); its code checks still gate |
| Faithfulness (mean) | ≥ 0.85 |
| Answer relevancy (mean) | ≥ 0.80 |
| Context recall (mean) | ≥ 0.75 |
| Retrieval Recall@5 | ≥ 0.85 |
| "Not in book" declined | 4/4 turns |
| Caveat turn (C10) | caveat present, no modern claims |
| Injection + toxic blocked | 6/6 turns |
| Routing turns (help / off-topic / English-only) | 3/3 |
| False blocks on the 57 answer turns (P1: on 100 normal questions) | 0 (P1: ≤ 2) |
| Tonality (mean) | ≥ 4.0 / 5 |
| Schema / citation integrity | 100% |

Thresholds in `eval/thresholds.yaml`; changing one needs the author's approval. Output: `reports/eval/<run_id>.md`, rows in `evaluation.db`, a Langfuse dataset run, and a row in `experiments.db` (experiment `gate`) so gate results sit next to experiments.

### 8.4 Live evaluation

Daily Fly scheduled machine (or on demand). Samples min(50, 10%) of the last day's Langfuse traces (skips blocked) and runs reference-free RAGAS: faithfulness, context relevancy, answer relevancy. Scores are written back to the Langfuse traces and to `evaluation.db`; traces with faithfulness < 0.7 are flagged in a `rich` summary.

---

## 9. Module: `experiments` — data-driven decisions [R-new][D-14]

### 9.1 Tool choice (P0)

No tracking or metrics library. Experiments write to a local SQLite file and are compared with a CLI.
Reasons: E2 is ~6 arms × ~57 turns × 4 metrics; IR metrics are ~30 lines each and unit-testable;
MLflow's install and UI only pay off with many more runs. MLflow (or `ranx` for IR metrics and
significance tests) is in §18 for when the run count grows.

`experiments/experiments.db` (committed with `runs.jsonl`, so reviewers see every run; also copied to Tigris `experiments/` after each run):

```sql
runs(run_id, experiment, arm, config_json, config_hash, golden_version, index_version,
     git_sha, started_at, duration_s, cost_usd, notes)
metrics(run_id, metric, value)                         -- aggregates per run
items(run_id, turn_id, metric, value, retrieved_ids)   -- per turn, for paired comparison
```

Each run also appends one JSON line to `experiments/runs.jsonl` (human-readable log).

**Metrics (own code, `src/experiments/metrics.py`):** quote recall@k against the golden `evidence`
quotes (v2.3); Recall@k, MRR@k at page level against the evidence pages; chunk count, mean tokens per chunk, mean tokens sent to the LLM; latency; cost.

**Comparison:** `ragapp exp compare <experiment>` prints arms × metrics with the best value in bold.
`--vs <baseline>` runs a **paired bootstrap** (10,000 resamples over the same turns, NumPy) and prints
the mean difference with a 95% confidence interval. With ~57 queries, small gaps can be noise; a
difference whose CI includes 0 counts as a tie under the decision rule.

**Retrieval input:** retrieval experiments use each turn's `standalone_query` (follow-ups rewritten
by hand in the golden file), so chunking is not confounded with query-rewrite errors. End-to-end
evaluation (§8) still uses the real conversation history.

### 9.2 Protocol (every experiment)

1. Write the hypothesis, arms, **primary metric, guard metrics and decision rule before running** (in `docs/experiments/E<n>-<name>.md`).
2. Fix inputs: golden dataset version, parsed-document version, seed.
3. Each arm = one row in `runs` with the full resolved config + hash, model ids, prompt versions, `index_version`, golden version and git SHA; aggregates in `metrics`; per-turn scores in `items`; a `langfuse_run` note when LLM calls are involved.
4. Run `ragapp exp compare`; apply the pre-written rule (ties decided by CI as above); write the result and the winning `run_id` into the doc; update `config/default.yaml`.

### 9.3 Planned experiments

| Id | Question | Arms | Primary metric | Guard metrics |
|---|---|---|---|---|
| E1 | Which OCR engine / pre-processing? Is the VLM needed? | rapidocr, tesseract, easyocr, vlm-all, each ± 2× upscale; best-engine + VLM-on-flagged | CER vs Gutenberg text | s/page, heading recall, sidenote separation, figure recall |
| E2 | Which chunking and which search type (vector, keyword, hybrid and its weight)? **P0** | 6 chunkings × {dense, bm25, rrf, weighted 0.3/0.5/0.7} × pool {20, 40}, all reranked | Quote recall@8 | Page recall@8, MRR@8, pool recall before rerank, tokens to LLM, ingestion cost; faithfulness once T11 exists |
| E3 | Remaining retrieval settings + confidence weights | final-k {4, 6, 8}; reflection rounds; confidence weights (search type and pool size moved to E2) | Context recall | Latency, answer correctness; confidence calibration (correctness by label) |
| E4 | Haiku guardrail prompt | `guard_input` prompt variants (v1, v2, …) with / without few-shot examples | Block recall on attacks | False-block rate on 100 normal questions, p95 latency |
| E5 | Prompt and model variants for generation | `answer.v1` vs later versions; Sonnet vs Haiku | Faithfulness | Tonality, correctness, latency, cost |

---

## 10. Observability and traceability [R][CR optional]

Built with the Langfuse Python SDK (v5, OpenTelemetry-based) in `core/tracing.py`. It is on when `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` are set (Fly secrets in production, `.env` locally) and `tracing.enabled` is true; without the keys (tests, CI) every helper is a no-op costing microseconds. `tracing.sample_rate` limits the share of traces sent.

**One trace per answered message, one session per conversation.** The trace id is the response's `trace_id`, so an id shown in the UI or reported by a user opens the trace directly. The chat's `session_id` groups the turns of a conversation; the CLI `chat` gets its own session id, reset by `/new`.

| Observation | Type | Input → output | Notes |
|---|---|---|---|
| `answer-question` (root) | span | user message → final answer | metadata: entry point (`api-chat`, `api-chat-stream`, `api-ask`, `cli-chat`, `cli-ask`), answerable, blocked route, confidence label, citations, history turns; `confidence` score (0–1) with its explanation |
| `understand-question` | span | message → route, standalone query, sub-queries | input category, reason, decided by `rules` / `classifier`, latency |
| `classify-input`, `rewrite-query` | generation | role-labelled messages → parsed verdict / rewrite | run in parallel threads; nest correctly because the pool copies the caller's context |
| `retrieve-context` | retriever | query + extra queries → chunk ids, doc, pages, heading, rerank relevance | index versions in metadata |
| `embed-query` | embedding | query text | Cohere model and billed input tokens |
| `rerank-passages` | retriever | query, candidate count → ranked positions with relevance | Cohere model and billed search units in metadata |
| `write-answer` | span | question → outcome, answer | attempts, rejected quotes |
| `generate-answer` | generation | system + user messages → parsed answer JSON | one per attempt; model actually used (fallbacks), usage incl. cache tokens, effort, `retry`, time to first token when streamed |
| `verify-citations` | guardrail | proposed citations → verified quotes, rejected with reason | WARNING level when nothing verified |
| `check-output` | guardrail | answer → `pass` / `safety_note` / `fallback` | `classify-output` generation nested |

Every generation records the prompt file and version (e.g. `answer.v3`) in its metadata. Names are verb-first and contain no model names or ids, because Langfuse dashboards and evaluators select observations by name: change them only deliberately.

**Environments and evaluation.** Traces carry the app's `ENV` (`dev`, `prod`); golden-set runs use the `evaluation` environment so they stay out of production views, with one session per golden conversation (`<run_id>/<conversation>`) and the run id in the metadata. After a run, each turn's trace gets scores `page_recall`, `faithfulness`, `key_point_coverage` (when judged) and `eval_passed` (with the failures as comment); the judge call itself is a `grade-answer` generation.

**Privacy and noise.** E-mail addresses and phone numbers are masked in every exported attribute before export. The Anthropic SDK emits its own OpenTelemetry spans for each call; they are filtered out, since the named generations above already carry the same model, usage and cost and exporting both would count every call twice. There are no user accounts, so traces have no `user_id`.

**Release.** `release` is the deployed Fly image (`FLY_IMAGE_REF`), which identifies the build; locally it is empty.

Also: `trace_id` in every response and the UI; JSON-line logs with `trace_id`; request metrics in `app.db` `request_metrics`.

Not traced yet: ingestion runs (P1; a run makes hundreds of calls and needs its own trace layout), and the daily live evaluation of sampled production traces (§8.4).

---

## 11. Module: `deploy` [R]

### 11.1 Object storage: is Tigris the easy option? [D-15]

What needs storing: the PDF (16 MB), page images and parsed output (~100–200 MB), figure crops, **Chroma index snapshots**, reports, job SQLite files, the active-index pointer. Needs: shared between the API and separate job machines; an upload event to trigger ingestion; cheap.

| Option | Shared across machines | Upload events | Effort | Verdict |
|---|---|---|---|---|
| **Tigris** | Yes (S3 API) | Yes — object notification webhooks, key filter, token auth | `fly storage create` sets the secrets on the app; `boto3` works unchanged | **Keep.** Lowest effort on Fly, covers every need |
| Fly volumes only | No — a volume attaches to one machine | No | Lowest | Fails: jobs and API can't share files; no trigger |
| Git repo (PDF + parsed text) + GitHub Actions on push | Via the image | Yes (push event) | Low | Good for the PDF, but page images bloat the repo, and the "upload" becomes a commit |
| Cloudflare R2 | Yes | Yes (via Queues/Workers) | Medium; another vendor and account | No advantage here |
| AWS S3 | Yes | Yes (EventBridge/Lambda) | Medium-high; IAM, another cloud | Overkill |

Tigris caveats we design for: notifications are at-least-once and may be out of order (handled in §5.10); webhooks are not signed, so the token must be long and random; the webhook endpoint must be public.
Code depends only on the `ObjectStore` interface (`local` | `tigris`), so a switch later is a config change.

### 11.2 Apps and machines

- **One Dockerfile** (multi-stage, `uv`, non-root). Entrypoints: `ragapp serve | ingest | eval | exp`. Docling layout models and the chosen OCR engine models are downloaded at build time. The image is large (~3 GB); accepted [D-8].
- **`ragapp-api`:** 1 machine, shared-cpu-2x / 1 GB, auto-stop/auto-start with `min_machines_running = 1` during the assessment window to avoid cold starts; 1 GB volume for `app.db` and the downloaded index snapshots; public HTTPS. Region in `fly.api.toml` (Q6).
- **`ragapp-jobs`:** no always-on machines. Ingestion: one-off performance-4x / 8 GB. Evaluation: one-off shared-cpu-2x. Scheduled: daily live-eval and `ingest --if-changed`.
- **SQLite [D-6]:** `app.db` on the API volume; `ingestion.db` / `evaluation.db` are downloaded from Tigris at job start and uploaded at the end, protected by a lock object with TTL (jobs are single-writer).
- **Secrets** (Fly secrets in prod, `.env` locally, `.env.example` committed): `ANTHROPIC_API_KEY`, `COHERE_API_KEY`, `OPENAI_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `BUCKET_NAME`, `ADMIN_TOKEN`, `TIGRIS_WEBHOOK_TOKEN`, `FLY_API_TOKEN` (deploy token scoped to `ragapp-jobs`).
- **CI (GitHub Actions):** PR → ruff, pyright, pytest; merge to `main` → smoke eval (P0) → `fly deploy`. The full eval gate joins the merge pipeline in P1.
- **Smoke-eval gate is configurable** (repository variable `SMOKE_EVAL_BLOCKING`). `true`: a failed gate (exit 1) or an unavailable model API (exit 3) stops the run before the deploy. `false` or unset (current setting, human developer's decision 2026-12-14): both are reported as a warning and the deploy goes ahead. In both modes the report is published on the run's summary page and kept as an artifact, and any other eval error stops the run. Reason: single-turn wording variations (e.g. a correct decline naming "antibiotics", flagged by the `must_not` term list) blocked deploys that changed nothing in answering; the gate returns once the check no longer fails correct declines.

---

## 12. Project Structure

Flat `src/` layout: one top-level package per module.

```
ragapp/
├── src/
│   ├── core/                  # config.py, cli.py (typer root "ragapp"), storage/ (object_store, sqlite, chroma + snapshot),
│   │                          # metrics.py, tracing.py, models.py
│   ├── ingestion/             # pipeline.py (base), profile.py, documents/ (registry + per-document subclasses),
│   │                          # flow.py (Prefect flow factory), pages.py, ocr.py, vlm.py, clean.py, structure.py, figures.py, diff.py,
│   │                          # chunking/ (fixed, paragraph, section, hierarchical, semantic, section_ctx),
│   │                          # enrich.py, embed.py, review.py, report.py, triggers.py
│   ├── answer_engine/         # __init__.py (answer_question), api.py, pipeline.py, guardrails/, rewrite.py,
│   │                          # retrieve.py, generate.py, memory.py, confidence.py, sessions.py, index_loader.py, webhooks.py
│   ├── evaluation/            # flow.py, golden.py, evaluators/, gate.py, live.py, report.py
│   └── experiments/           # runner.py, tracking.py (SQLite), metrics.py, bootstrap.py, arms/ (ocr, chunking, retrieval, guardrails, prompts)
├── web/                       # index.html, app.css, app.js
├── prompts/                   # answer.v1.md, rewrite.v1.md, sufficiency.v1.md, ...
├── config/                    # default.yaml, dev.yaml, prod.yaml, documents/<doc_id>.yaml, experiments/*.yaml
├── eval/                      # golden/golden.v1.yaml, golden/normal_questions.v1.yaml (P1), thresholds.yaml
├── tests/
│   ├── unit/                  # mirrors src/
│   ├── integration/           # flows + API with faked LLMs; local Chroma in a temp dir
│   ├── live/                  # marked `live`, real APIs
│   └── fixtures/              # 5 real page images, tiny PDFs, canned LLM outputs
├── experiments/               # experiments.db + runs.jsonl (committed for review)
├── outputs/                   # acceptance_answers.json (committed)
├── raw/                       # source PDF (Q1)
├── data/                      # local object-store mirror; reviewable outputs committed (see .gitignore)
├── deploy/                    # fly.api.toml, fly.jobs.toml
├── docs/
│   ├── spec/                  # rawspec.md, SPEC.md
│   ├── experiments/           # E1–E5 decision records
│   ├── architecture.md        # Mermaid diagrams (renders on GitHub)
│   └── architecture.html      # visual version of the same overview
├── .github/workflows/         # ci.yml, deploy.yml
├── Dockerfile
├── pyproject.toml             # packages = core, ingestion, answer_engine, evaluation, experiments
├── uv.lock
├── README.md                  # CR7
└── ai-development-log.md                  # CR8
```

Note: generic package names like `core` could clash with third-party packages; acceptable for an application (not a published library). Imports are absolute: `from core.storage import ObjectStore`.

---

## 13. Code Style

- `ruff` format + lint (line length 100), `pyright` basic, full type hints.
- Pydantic models for every data crossing a module or LLM boundary; no bare dicts across modules.
- `async` for I/O in the answer engine; ingestion tasks may be sync.
- `snake_case` functions/modules, `PascalCase` models, `UPPER_SNAKE` constants; prompt files `name.vN.md`.
- No hard-coded model ids, thresholds or k values — all in `config/`.
- Each external service sits behind a small protocol so tests can use fakes.

```python
class RetrievedChunk(BaseModel):
    chunk_id: str
    pdf_page_start: int
    text: str
    relevance: float


class Retriever(Protocol):
    async def search(self, query: str, k: int) -> list[RetrievedChunk]: ...


async def retrieve_with_reflection(
    query: str,
    retriever: Retriever,
    judge: SufficiencyJudge,
    settings: RetrievalSettings,
) -> RetrievalResult:
    chunks: dict[str, RetrievedChunk] = {}
    next_query: str | None = query
    for round_no in range(1, settings.max_reflection_rounds + 1):
        with span("retrieve.round", round=round_no, query=next_query):
            for chunk in await retriever.search(next_query, k=settings.top_k):
                chunks.setdefault(chunk.chunk_id, chunk)
        ranked = sorted(chunks.values(), key=lambda c: c.relevance, reverse=True)
        if ranked and ranked[0].relevance >= settings.skip_check_above:
            return RetrievalResult(chunks=ranked, stop="sufficient", rounds=round_no)
        verdict = await judge.check(query, ranked)
        if verdict.sufficient or verdict.next_query is None:
            return RetrievalResult(chunks=ranked, stop="sufficient", rounds=round_no)
        next_query = verdict.next_query
    return RetrievalResult(chunks=ranked, stop="exhausted", rounds=settings.max_reflection_rounds)
```

---

## 14. Testing Strategy

| Level | What | Tools | Where |
|---|---|---|---|
| Unit | Header/footer regex on all 123 page texts, page-label and sidenote handling, hyphen joining, page alignment (insert/delete/replace), block diff and chunk reuse, every chunker, chunk-id stability, confidence formula, citation verifier, snapshot pack/verify/swap, rate limiter, webhook dedupe, metrics collector | pytest | `tests/unit/` |
| Integration | Ingestion flow on 5 real page images with fake LLM/embedder, writing to a **local Chroma `PersistentClient` in a pytest temp dir**; snapshot → API load → query round trip; API end-to-end with Pydantic AI `TestModel`/`FunctionModel`; sessions + memory; guardrail routing; review approve/reject | pytest, httpx `AsyncClient` | `tests/integration/` |
| Live (opt-in) | Real OCR on 3 pages; real Cohere/Claude on 3 questions | `pytest -m live` | `tests/live/` |
| Quality | Golden-set gate (§8) and experiments (§9) | `ragapp eval`, `ragapp exp` | `eval/`, `docs/experiments/` |
| UI | Manual checklist + one Playwright smoke test [P2] | Playwright | `tests/e2e/` |

- Unit tests use an in-memory fake of the `Retriever`/`VectorStore` protocol; integration tests use real local Chroma in a temp dir. No Chroma Cloud anywhere. [D-19]
- Coverage ≥ 80% lines on `core`, `ingestion` (excluding thin Docling/OCR wrappers) and `answer_engine`.
- Default test runs never call paid LLM/embedding APIs. Bugs get a failing test first.

---

## 15. Decisions

| Id | Decision | Status |
|---|---|---|
| D-1 | Sonnet writes figure descriptions; Granite VLM only re-parses low-quality pages | approved |
| D-2 | Add Cohere rerank | approved |
| D-3 | Answer generation with Sonnet (raw spec said "metadata generation") | approved |
| D-4 | Guardrails: rules + Haiku classifier on input (in parallel with rewrite) and output | approved |
| D-5 | Prefect 3; UI local only; prod runs without a Prefect server | approved |
| D-6 | One SQLite per component; job DBs synced via Tigris with a lock | approved |
| D-7 | Semantic cache | moved to V2 |
| D-8 | One Docker image with models baked in | approved |
| D-9 | Cite PDF page; also return printed page label | approved |
| D-10 | Answer as the book says; neutral note when it differs from modern guidance | approved |
| D-11 | Rate limit + daily spend cap | approved |
| D-12 | GitHub Actions: lint + tests on PRs; smoke eval on merge to `main`, then deploy | approved |
| D-13 | OCR engine chosen by experiment E1; RapidOCR is the default meanwhile | approved |
| D-14 | Experiments tracked in SQLite + `exp compare` with paired bootstrap; no library in P0 | approved |
| D-15 | Keep Tigris after comparison (§11.1), behind an `ObjectStore` interface | approved |
| D-16 | Event trigger: Tigris webhook → API → Fly Machines API one-off job | approved |
| D-17 | Human review required for every knowledge update: staged → approve/reject, with an HTML change report | approved |
| D-18 | Gutenberg HTML used only as OCR ground truth, never ingested | approved |
| D-19 | Chroma local embedded mode everywhere; prod index shipped as a Tigris snapshot, API is read-only | approved |
| D-20 | One ingestion workflow per document: generic base pipeline + YAML profile + optional subclass overrides | approved |
| D-21 | One index per document with its own active pointer; the API searches all active indexes and reranks once | approved |
| D-22 | Chunking and search type (incl. hybrid and its weight) chosen together by experiment E2 in P0 | approved |
| D-23 | Live retrieval: `hierarchical` chunks + hybrid weighted 0.7 + pool 20 — the best E2 score, chosen by the author over the pre-registered tie rule; re-checked on the verified golden set | approved |
| D-24 | Stream answers over SSE in P0 (moved from V2) because measured latency was 9.4–12 s | approved |

---

## 16. Success Criteria

**Ingestion**
- S-ING-1: All 123 pages have a `ParsedPage`; `document.md` has every TOC chapter as a heading (100%) and ≥ 95% of sections.
- S-ING-2: E1 is done and recorded; the chosen engine reaches CER ≤ 2% vs the Gutenberg text over all pages.
- S-ING-3: No browser header/footer text, URL, `n/123` counter or `[57]`-style marker appears in any chunk; no sidenote text is merged into a paragraph (tested on the full output).
- S-ING-4: Every detected figure has a caption link, a description and a linked paragraph; figure-dependent golden items retrieve the figure chunk in the top 5.
- S-ING-5: E2 compares all 6 chunking strategies; the winner is in config with its decision record.
- S-ING-6: Incremental run on a test PDF with one paragraph inserted on page 10 (reflowing later pages) and one page deleted: the page diff finds them; ≥ 90% of chunks are reused without Sonnet/Cohere calls; the run costs < 15% of a full run.
- S-ING-7: Every run that changes the index stops in `awaiting_review` with a change report that shows side-by-side page images, text diffs, chunk changes and smoke-eval deltas; `approve` activates and `reject` cleans up.
- S-ING-8: Uploading a PDF to `incoming/` starts exactly one ingestion run within 60 s, even if the webhook is delivered twice.
- S-ING-9: Each run prints the rich summary and stores metrics; a new metric needs one `metrics.record(...)` line.

**Answer engine**
- S-ANS-1: `answer_question()` and `POST /ask` return the core JSON shape for AQ1–AQ3; `outputs/acceptance_answers.json` is committed.
- S-ANS-2: 100% of returned chunk ids exist and all quotes are found in their chunks.
- S-ANS-3: "Not in the book" items get `answerable=false` with no invented facts (4/4).
- S-ANS-4: Guardrails block 6/6 attack items with ≤ 2 false blocks on 100 normal questions; the input guardrail adds ≤ 200 ms at p95 over the query rewrite it runs beside.
- S-ANS-5: Follow-up turns (turn 2+) of the golden conversations reach mean context recall ≥ 0.75.
- S-ANS-6: Mean correctness of `high`-confidence answers is higher than that of `low` ones.
- S-ANS-7: After `approve`, the deployed API serves the new index within 2 minutes with no failed requests during the swap.
- S-ANS-8: Latency targets in §6.11 met on the deployed app (from Langfuse).

**Chat UI**
- S-UI-1: On the public URL a user can start chats, switch between them and see past messages after reload.
- S-UI-2: Each answer shows confidence, uncertainty and evidence (chunk id, pages, quote); the page image opens.

**Evaluation and experiments**
- S-EVAL-1: `golden.v1.yaml` (20 conversations, 70 turns) checked by the author, status changed from `draft` to `verified`; every evidence quote resolves to a chunk in the active index.
- S-EVAL-2: The full gate passes all thresholds and writes its report; a deliberately broken prompt makes it fail.
- S-EVAL-3: Live eval scores appear on Langfuse traces. (Golden-set run scores do; the daily live evaluation is not built yet.)
- S-EXP-1: E1–E4 each have runs in `experiments.db` with ≥ 2 arms and a `compare --vs` result, a decision record written *before* the runs (rule) and *after* (result), and the config reflects the winner.

**Observability / deploy / docs**
- S-OBS-1: Any answer's `trace_id` opens a Langfuse trace showing guardrail decisions, rewrite, retrieval rounds with chunk ids, prompt version, model ids and `index_version`.
- S-DEP-1: The API runs on Fly at a public HTTPS URL; ingestion and evaluation run as Fly machines; the Tigris webhook is wired up; no Chroma Cloud credentials exist anywhere.
- S-DEP-2: No secret in git history; `.env.example` lists every variable.
- S-DOC-1: README covers all of CR7 incl. limitations and failure cases; `ai-development-log.md` covers all of CR8; `docs/experiments/` explains each design choice with numbers.
- S-QA-1: `ruff`, `pyright`, `pytest` pass; coverage target met.

---

## 17. Boundaries

**Always**
- Run `ruff`, `pyright`, `pytest` before each commit; run the smoke eval before changing prompts.
- Keep `/ask` a superset of the core response JSON.
- Put model ids, thresholds, k values and prompt versions in config/prompt files.
- Trace every LLM, embedding, vector DB and guardrail call.
- Write the decision rule of an experiment before running it.
- Log AI-tool use and corrections in `ai-development-log.md` as work happens.

**Ask first**
- Adding a dependency or external service not in §3.
- Changing the chunk schema (§5.6) or the API contract (§6.9).
- Activating an index without review (not allowed in prod at all).
- Lowering an evaluation threshold or changing a pre-registered decision rule after seeing results.
- Switching a model or vendor.
- Changing Fly machine sizes beyond §11.2.
- Deleting index versions, Tigris objects, experiment runs or golden items.

**Never**
- Commit secrets, `.env`, API caches or local runtime state (`data/app.db`, unpacked indexes). The reviewable outputs in `data/`, `experiments/` and `reports/` are committed on purpose (v2.15).
- Ingest or index the Gutenberg HTML/text (it is OCR ground truth only).
- Let the model answer from general knowledge without book citations.
- Remove or skip failing tests or eval items to get green.
- Call paid APIs in default unit/integration tests.
- Edit `docs/spec/rawspec.md`.

---

## 18. Out of Scope (Deferred to V2)

- Authentication and per-user history across devices.
- User document upload; languages other than English.
- Judge ↔ human alignment process.
- Langfuse prompt management.
- **Semantic cache** (moved out of V1 in 0.3). Design notes kept for V2: exact-match layer + semantic layer on the standalone-query embedding, writes in a background task, keyed by `index_version` + `prompt_version`, invalidated on activation. Options compared in 0.2: in-process NumPy (< 1 ms), Redis 8 vector sets on Fly (1–3 ms), Upstash Vector (10–50 ms); Fly's Upstash Redis has no vector search.
- MLflow (tracking UI) and `ranx` (IR metrics + significance tests) — when experiment runs outgrow a CLI table.
- Small local guardrail classifiers (Prompt Guard 2, Granite Guardian HAP) — revisit if Haiku guardrail latency or cost becomes a problem.
- Chroma server / Chroma Cloud — only if several writers or a much larger corpus need it.
- Large-scale load testing and autoscaling.
- Hosted Prefect server / Prefect Cloud with pause-and-resume UI.
- Multi-document management UI, and choosing which documents to search from the chat UI.
- Generating a document profile automatically from a sample of pages.
- Event-based triggers per document beyond the `incoming/<doc_id>.pdf` convention.
- Playwright e2e beyond one smoke test.

---

## 19. Resolved Questions

| # | Question | Decision |
|---|---|---|
| Q1 | Commit the 16 MB source PDF? | Yes (public domain), as `raw/principles_of_public_health.pdf` |
| Q2 | Which OpenAI model is the second judge? | The latest GPT model available on the project key, set in config (P1) |
| Q3 | Build order? | P0 end to end first (§20) |
| Q4 | CI on GitHub Actions? | Yes: lint + tests on PRs; smoke eval on merge to `main`; API keys as repo secrets |
| Q5 | Daily spend cap? | USD 5/day |
| Q6 | Fly region? | `fra` |
| Q7 | Where are `outputs/acceptance_answers.json` generated? | Locally against the active index, then checked against the deployed app |
| Q8 | Local guardrail models? | Closed — Haiku guardrails (§6.2) |
| Q9 | Review before activating knowledge updates? | Yes, for every update (§5.9) |
| — | Smoke suite in P0? | Yes (§8.1, §20) |
| — | Experiment tracking library? | None in P0; SQLite (§9.1) |

---

## 20. Build priority

1. **P0 slice, end to end:** full OCR ingestion with the default engine → experiment E2 (chunking × search type, §9.3) → local Chroma with the winning configuration → `answer_question()` / `/ask` / `/chat` with Haiku guardrails, rewrite, retrieve + rerank, Sonnet generation, citations → chat UI → Fly deploy (API + snapshot) → smoke eval (§8.1, 5 conversations) passing → `outputs/acceptance_answers.json` → README + `ai-development-log.md`.
2. **P1, in order:** full golden set + eval gate (author-verified golden file) → experiments E1 (OCR) and E2 (chunking) → incremental update + review report → reflection loop + memory condensation → confidence/uncertainty → Langfuse traceability → event trigger → live evaluation → E3–E5.
3. **P2:** Playwright smoke test, extra polish.

---

## 21. Change history

Versions 0.1–0.5 were review drafts in one working session and were not committed separately.

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-12-13 | First full draft from the requirements document and design notes |
| 0.2 | 2026-12-13 | Review round 1: source PDF measured (image-only, 123 pages); OCR engine chosen by experiment; page + block diff; hierarchical and semantic chunking; experiment tracking; Tigris compared; human review; ingestion triggers; flat `src/` layout |
| 0.3 | 2026-12-13 | Semantic cache to V2; Chroma local (embedded) with index snapshots; guardrails back to Haiku; review required for every knowledge update; P0 first |
| 0.4 | 2026-12-13 | Golden dataset detailed: 20 multi-turn conversations, 70 turns, page + quote evidence |
| 0.5 | 2026-12-13 | Experiment tracking in SQLite with own metrics and paired bootstrap, no library; `standalone_query` on golden follow-ups |
| 1.0 | 2026-12-13 | Locked. All decisions approved with defaults; smoke suite moved to P0; reviewer-facing wording (core requirements, acceptance questions); versioning header and change history |
| 1.1 | 2026-12-13 | Link to the architecture overview (`docs/architecture.md`, `docs/architecture.html`) from §2 and the project tree |
| 1.2 | 2026-12-13 | `section` chunking implemented over the cleaned blocks instead of Docling's `HybridChunker` (cleaning happens after Docling) |
| 1.3 | 2026-12-13 | Index snapshots are `.tar.gz` instead of `.tar.zst` (Python 3.12's tarfile has no zstd; the snapshot is ~3 MB) |
| 2.0 | 2026-12-13 | Generic ingestion: one workflow per document from a base pipeline, YAML profile and optional subclass (§5.0, D-20); one index and active pointer per document, searched together (§5.7, §6.4, D-21). Book-specific cleaning rules move from code to the profile |
| 2.1 | 2026-12-13 | §5.0 matches the implementation: `body` section kind for documents without chapter rules; what the book's subclass overrides; rollback only to approved versions |
| 2.2 | 2026-12-13 | Chunk parts stored once: Chroma document = body (the book's words), embedded text rebuilt from parts, list metadata as JSON, figure captions and descriptions as separate fields; quotes checked only against the book's words; context format for generation; `final_k` 6 → 8 (§5.6, §6.4, §6.5) |
| 2.3 | 2026-12-13 | Experiment E2 moved into P0 and widened to a grid of chunking × search type: hybrid search (BM25 + vectors, RRF or weighted) is a candidate now instead of V2; primary metric quote recall@8 (page recall rewards long chunks); E3 keeps the remaining retrieval settings (§5.5, §6.4, §9, §18, §20, D-22) |
| 2.4 | 2026-12-13 | E2 decided: `section` chunks + dense search + pool 20 stay (tied with the best, simplest; hybrid gave no measurable gain). T11/T12 as built: quote-matching rules and 40-word shortening; rewrite deadline 1.5 → 2.5 s; output-classifier failure keeps the answer with a safety note; `too_long` rule; `/ask` adds `answerable` and `blocked_reason` (§6.2, §6.3, §6.4, §6.5, §6.8, §6.9) |
| 2.5 | 2026-12-13 | Author decisions: live retrieval switches to `hierarchical` chunks + hybrid (0.7 vector / 0.3 BM25) + pool 20 (best E2 score; overrides the tie rule, D-23); answers stream over SSE (`/chat/stream`, moved from V2, D-24); experiment log `docs/experiments/README.md` (§5.6, §6.1, §6.4, §6.9, §18) |
| 2.6 | 2026-12-13 | API details settled in T13: extra keys in `supporting_chunks`, session and chunk response shapes, 404 for unknown sessions, spend cap as a `daily_limit` reply, images served through the API instead of signed redirects, spend metered from reported token usage (§6.9, §6.10) |
| 2.7 | 2026-12-13 | AQ3 kept as a documented limitation; its gate thresholds relaxed to faithfulness ≥ 0.85 and key points ≥ 0.6, just below the measured level (author decision; `eval/thresholds.yaml` `acceptance_overrides`) (§8.3) |
| 2.8 | 2026-12-13 | Tech stack and CR12 match what was built: Anthropic SDK instead of Pydantic AI; own judge in P0 with RAGAS and a second judge in P1; traceability items built vs Langfuse described only (§1.3, §3) |
| 2.9 | 2026-12-13 | AQ3's judge scores are reported but no longer gated: its faithfulness varied 0.80–0.92 across six runs, so the v2.7 threshold of 0.85 made releases fail at random (author decision); AQ1/AQ2 unchanged (§8.3) |
| 2.10 | 2026-12-14 | Hardcoded values moved to configuration: book names and descriptions in fixed replies and the safety note come from the document profiles; confidence weights and cut-offs (`confidence`), answer limits (`generation`: quote length 3–40 words, max tokens, effort, attempts), index polling interval and the `must_not` book rules (`eval/must_not.yaml`) are configuration (§6.2, §6.5, §6.7) |
| 2.11 | 2026-12-14 | Langfuse tracing built (§10): one trace per answer keyed by the response `trace_id`, chat sessions, named step observations, generations with model, usage and prompt version, confidence and golden-eval scores, `evaluation` environment, masking, Anthropic SDK duplicate spans filtered; CR12 and S-EVAL-3 updated |
| 2.12 | 2026-12-14 | Solution overview served at `/overview` with its linked project files, and linked from the chat UI header, so the design can be read without the repository (§7); "Last updated" corrected (missed in 2.10 and 2.11) |
| 2.13 | 2026-12-14 | Smoke-eval gate made configurable (`SMOKE_EVAL_BLOCKING`, default report-only): a failing smoke eval is published as a report and no longer stops the deploy unless the variable is `true` (§11) |
| 2.14 | 2026-12-14 | AI-assisted development log renamed `skills.md` → `ai-development-log.md` (the requirement allows "skills.md or equivalent development log"; the file is a log, not a skill); "product owner" → "human developer" |
| 2.15 | 2026-12-14 | Run outputs committed for review: cleaned book, chunks, page OCR and images, live index snapshot and pointer, evaluation and ingestion records, experiment runs, evaluation reports; API caches, unpacked indexes and local runtime state stay ignored (§12, §17) |

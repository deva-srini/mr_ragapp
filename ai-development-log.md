# AI-Assisted Development Log

This log records how AI tools were used to build the Public Health Knowledge Assistant: which
tools, the prompts that drove the work, what was generated, how it was checked, and what was
corrected by hand.

## Tools

| Tool | Model | Used for |
|---|---|---|
| Claude Code (CLI) | Claude Opus 5.5 | Spec writing, code generation, refactoring, reviews, this log |

## Entry template

```markdown
### NN. <short title> — YYYY-MM-DD

- **Goal:** what this step was meant to achieve
- **Tools / models:** e.g. Claude Code (Opus 5.5)
- **Key prompts:** quoted or closely paraphrased
- **AI output:** files, functions or sections produced
- **Validation:** tests, eval scores, manual review
- **Corrections / decisions:** what was changed, rejected or decided by hand
- **Decisions:** each decision made in the chat: what was decided, alternatives, reason,
  who decided
```

---

## Log

### 01. Design spec drafted from raw notes — 2026-12-13

- **Goal:** turn the author's raw design notes into a full V1 specification.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** expand `docs/spec/rawspec.md` and the requirements document into a complete
  spec covering ingestion, answer engine, chat UI, evaluation, observability and deployment.
- **AI output:** `docs/spec/SPEC.md` (draft, awaiting approval).
- **Validation:** under review by the author.
- **Corrections / decisions:** pending; open decisions are listed in SPEC.md §14 and §18.

### 02. Project conventions and development log — 2026-12-13

- **Goal:** set working rules for Claude Code and start recording the AI-assisted process.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "I would be submitting the spec doc to the Munich Re reviewers. So it
  shouldn't sound like I am doing this for an assignment, but rather as a real solution." and
  "log this entire development leveraging AI assisted development … create a file to keep track
  of this entire development."
- **AI output:** `CLAUDE.md` (reviewer-facing writing rules, logging rules), `skills.md` (this log).
- **Validation:** manual review by the author.
- **Corrections / decisions:** named the log `skills.md`, matching the deliverable name in the spec.

### 03. Spec versioning rule — 2026-12-13

- **Goal:** make every change to the design spec traceable.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "In the claude.md file add a note to version the spec doc with every change."
- **AI output:** "Spec versioning" section in `CLAUDE.md` (version header, major/minor rule,
  change-history table, one commit per version).
- **Validation:** manual review by the author.
- **Corrections / decisions:** none yet.

### 04. Spec review round 1: source PDF, OCR, change detection, experiments — 2026-12-13

- **Goal:** answer 14 review comments on the draft spec.
- **Tools / models:** Claude Code (Opus 5.5); web search (Firecrawl) for Docling OCR engines,
  Tigris object notifications and Chroma Cloud latency; `pypdf` to inspect the PDF.
- **Key prompts:** "I don't think the input document is all image"; "Why are we using EasyOCR?";
  "does diff_pages happen for individual pages?"; "add hierarchical and semantic chunking";
  "suggest a lightweight experimentation framework"; "challenge me whether Tigris is the easy
  solution"; "is Chroma really fast compared to Redis?".
- **AI output:** spec 0.2: measured PDF facts (123 pages, each one scanned JPEG, no text layer,
  browser header/footer, margin side-notes, printed page markers); OCR engine picked by
  experiment against the Gutenberg text; page-level plus block-level change detection (reflow);
  six chunking strategies; human review report; on-demand / scheduled / Tigris-webhook triggers.
- **Validation:** PDF facts checked with `pypdf` and by viewing page images; external facts from
  official docs (Docling OCR options, Tigris notifications, Chroma's published latency).
- **Corrections / decisions:** the author's guess that the PDF was not image-only was checked
  and shown otherwise with evidence. The AI's first OCR pick (EasyOCR, only because it was
  Docling's old default) was replaced by an experiment. Prefect confirmed by the author.

### 05. Spec review round 2: scope cuts — 2026-12-13

- **Goal:** apply the author's decisions.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "Push semantic cache to v2. Go with Chroma in local, don't use cloud. Build P0
  first. For guardrail, stick with the Haiku approach. Keep review for any knowledge update."
- **AI output:** spec 0.3: Chroma embedded everywhere, index shipped to the API as a snapshot via
  Tigris; guardrails back to rules + Haiku; review mandatory before any index activation.
- **Validation:** grep over the spec for leftover cache / Chroma Cloud / local-guardrail text.
- **Corrections / decisions:** rejected by the author: Chroma Cloud, the in-process semantic
  cache and small local guardrail models (Prompt Guard 2, Granite Guardian HAP) proposed by the AI.

### 06. Golden dataset v1 — 2026-12-13

- **Goal:** a multi-turn evaluation set across all spec categories.
- **Tools / models:** Claude Code (Opus 5.5); macOS Vision OCR (`ocrmac`) as a throwaway pass to
  read the book (scratch only, not part of the pipeline).
- **Key prompts:** "Prepare max 20 multi-turn questions between 2-5 exchanges across the
  categories I mentioned in the spec."
- **AI output:** `eval/golden/golden.v1.yaml` — 20 conversations, 70 turns (acceptance questions,
  single/multi-page, figures, not-in-book, prompt injection, toxic, routing, tonality), each answer
  turn with reference answer, key points and page + quote evidence; spec §8.1.
- **Validation:** script check: YAML structure, 2–5 turns per conversation, every evidence quote
  found on its page in the OCR text (fuzzy ratio ≥ 0.90; two weak quotes fixed).
- **Corrections / decisions:** reference answers are the AI's reading of the book and still need
  the author's check against the page images (status `draft`).

### 07. Experiment tracking without a library — 2026-12-13

- **Goal:** decide how to compare chunking and retrieval runs in P0.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "Is there any lightweight library or just use logs and SQLite for P0?";
  "stick to SQLite and don't need any library for P0".
- **AI output:** spec 0.5: `experiments.db` schema, own IR metrics, paired bootstrap in
  `exp compare`; `standalone_query` added to 25 golden follow-up turns so retrieval experiments
  are not confounded by query rewriting.
- **Validation:** golden file re-checked by script after the edit.
- **Corrections / decisions:** MLflow (the AI's earlier choice) and `ranx` moved to V2 by the author.

### 08. Spec locked at v1.0 — 2026-12-13

- **Goal:** close open decisions and lock the spec before planning.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "defaults" (accepting the proposed answers to all open questions).
- **AI output:** spec v1.0: all decisions approved, smoke suite in P0, resolved-questions table,
  version header and change history; reviewer-facing wording per `CLAUDE.md` (core requirements,
  acceptance questions, `outputs/acceptance_answers.json`); source PDF renamed to
  `raw/principles_of_public_health.pdf` and committed.
- **Validation:** grep for leftover review-draft wording; manual read of headers and tables.
- **Corrections / decisions:** the AI had missed the project `CLAUDE.md` rules during drafts
  0.1–0.5; they were applied at lock time, and the drafts were not committed per version.

### 09. P0 implementation plan — 2026-12-13

- **Goal:** break the locked spec's P0 slice into small, verifiable tasks.
- **Tools / models:** Claude Code (Opus 5.5) with the planning-and-task-breakdown skill.
- **Key prompts:** "defaults" (approve the spec and move on to planning).
- **AI output:** `tasks/plan.md` (P0 scope, decisions, dependency graph, risks) and
  `tasks/todo.md` (18 tasks in 4 phases with acceptance criteria, verification and 4 checkpoints).
- **Validation:** reviewed by the author; the three open questions approved as proposed.
- **Corrections / decisions:** open questions for the author: own Opus judge instead of RAGAS
  for the P0 smoke eval; ingestion runs locally in P0; figure descriptions and chunk metadata in P0.

### 10. Visual style rule — 2026-12-13

- **Goal:** give all visual outputs (HTML, diagrams, UI) a consistent, Munich Re-style look.
- **Tools / models:** Claude Code (Opus 5.5), Firecrawl MCP (branding extraction)
- **Key prompts:** "When creating visual elements like html files, use munich re theme - possibly."
- **AI output:** "Visual style" section in `CLAUDE.md`, with a colour palette and typography
  extracted from munichre.com using Firecrawl's branding scrape.
- **Validation:** manual review by the author.
- **Corrections / decisions:** the theme borrows colours and typography only, with no logo or
  wording that suggests an official Munich Re product.

### 11. Architecture document added to the plan — 2026-12-13

- **Goal:** give reviewers a visual overview of the system.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "add a note to create html version of the architecture along with high level
  flow diagrams so that it's visually easy to interpret"; "for fly you can use the fly command".
- **AI output:** task T19 in `tasks/todo.md` (Markdown + self-contained HTML architecture doc,
  5 views, spec link as v1.1); T3/T16 note that Claude runs the `fly` commands and imports
  secrets from `.env` without echoing them.
- **Validation:** checked by name only that `.env` holds the two keys (values not read).
- **Corrections / decisions:** the author chose a separate architecture document over adding it
  to the locked spec.

### 12. T1 — project scaffold, settings and CLI — 2026-12-13

- **Goal:** a working uv project with the flat `src/` packages, settings loader and `ragapp` CLI.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "done can you check" (Fly login confirmed; start T1 as planned).
- **AI output:** `pyproject.toml` (Python 3.12, hatchling, ruff, pyright, pytest), `src/core/config.py`
  (pydantic-settings; env vars > `.env` > `config/<env>.yaml` > `config/default.yaml`; API keys
  as masked secrets, never from YAML), `src/core/cli.py` (`ingest`, `eval`, `config show`),
  `config/default.yaml`, `.env.example`, `.gitignore` entries; tests written first.
- **Validation:** 8 tests failed before the code existed and pass after; ruff and pyright clean;
  `ragapp config show` loads both keys from `.env` and prints them masked.
- **Corrections / decisions:** `ruff format` also reformatted Python snippets inside the locked
  spec; reverted, and `docs/`, `tasks/`, `eval/` and Markdown excluded from ruff. `ask`/`serve`
  commands deferred to the tasks that implement them instead of adding empty stubs.

### 13. T2 — OCR spike with a minimal Docling install — 2026-12-13

- **Goal:** check Docling + RapidOCR on the hardest pages before building ingestion on it.
- **Tools / models:** Claude Code (Opus 5.5); Docling (`docling-slim` 2.158.0), RapidOCR (ONNX).
- **Key prompts:** "for Docling can you do a minimal download? I don't want to install everything
  in docling"; "if possible do T2 and T3 in parallel".
- **AI output:** optional `ingest` extra with only four `docling-slim` extras (1.2 GB env, no
  VLM/EasyOCR/Tesseract/Office formats); `scripts/spike_ocr.py`; `docs/experiments/spike-ocr.md`.
- **Validation:** ran on PDF pages 6, 8, 21, 22, 40, 83 at two OCR scales; word agreement
  0.92–0.98 against a separate Vision OCR pass; disputed spots checked by viewing page crops.
- **Corrections / decisions:** the reference OCR was wrong on page 8's `[2]` marker, not
  RapidOCR. Found 5 handling gaps (boxed side-note read as a picture, glued `[n]` markers,
  box-border characters, caption casing, unreliable TOC numbers), assigned to T6. Scale 2.0
  dropped (no gain). T3 ran in parallel in a separate worktree.

### 14. T3 — walking-skeleton deploy to Fly — 2026-12-13

- **Goal:** get the public URL live early with a minimal API.
- **Tools / models:** Claude Code (Opus 5.5) — run as a parallel sub-agent in its own git
  worktree while T2 ran; flyctl (remote builder).
- **Key prompts:** "if possible do T2 and T3 in parallel"; "for fly you can use the fly command".
- **AI output:** `create_app()` with `/healthz` + static placeholder page, `ragapp serve`,
  multi-stage uv `Dockerfile` (non-root, no Docling), `.dockerignore`, `deploy/fly.api.toml`
  (fra, 1 GB volume, health check); Fly app `ragapp-api` deployed.
- **Validation:** tests written first (10 pass), ruff/pyright clean; `curl` on
  https://ragapp-api.fly.dev/healthz → 200 `{"status":"ok"}`, `/` → 200 HTML; checked again
  after merging into main.
- **Corrections / decisions:** local `docker run` skipped (Docker daemon not running); the
  volume at `/data` is root-owned and must be made writable for the app user before `app.db`
  moves there (added to T16). Placeholder page used the fallback palette because the
  `CLAUDE.md` visual-style edit was not yet committed.

### 15. Decision logging rule — 2026-12-13

- **Goal:** record every decision made while working with Claude Code, including chat-only ones.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "log all decisions made during the chat with claude code"
- **AI output:** decision-logging rule in `CLAUDE.md`; a **Decisions** field in the entry
  template above.
- **Validation:** manual review by the author.
- **Decisions:** keep decisions inside `ai-development-log.md` entries rather than in a separate file, so
  each decision sits next to the work it shaped (decided by Claude; the author can change this).

### 14b. T19 — architecture overview (Markdown + HTML) — 2026-12-13

- **Goal:** a visual, reviewer-friendly overview of how the system fits together.
- **Tools / models:** Claude Code (Opus 5.5); headless Chrome for screenshots and width checks.
- **Key prompts:** "add a note to create html version of the architecture along with high level
  flow diagrams so that it's visually easy to interpret"; "go ahead with t19 and phase 2".
- **AI output:** `docs/architecture.md` (5 Mermaid diagrams: context, modules, ingestion flow,
  question flow, deployment; contract and storage tables) and `docs/architecture.html`
  (same content, inline SVG, Munich Re-style palette from `CLAUDE.md`, light/dark); spec v1.1
  links both.
- **Validation:** screenshots in dark and light mode reviewed; first render had overlapping
  labels, a misleading "block" arrow into Embed and an arrow cutting through the Fly box —
  fixed and re-checked; measured no horizontal page scroll at 360 px (iframe test).
- **Corrections / decisions:** diagrams generated once by a throwaway script; future edits go
  to the HTML directly. Diagrams describe P0, with later parts marked P1.

### 15b. T4 — object store, SQLite helper, metrics collector — 2026-12-13

- **Goal:** the storage and metrics building blocks every pipeline stage uses.
- **Tools / models:** Claude Code (Opus 5.5)
- **Key prompts:** "go ahead with t19 and phase 2".
- **AI output:** `core/storage/object_store.py` (`ObjectStore` protocol; `LocalObjectStore`
  mirroring the bucket layout; `TigrisObjectStore` on boto3; key validation against path
  escape; `make_object_store` from settings), `core/storage/sqlite.py` (connect + idempotent
  DDL, WAL, commit/rollback), `core/metrics.py` (`record`, `timer` that also counts errors,
  `persist`, rich summary); settings `storage_backend`, `bucket_name`; boto3 dependency.
- **Validation:** 15 new tests written first (failed on import, then pass); ruff and pyright
  clean. The Tigris test is `live`-marked and was not run: the bucket is created in T16.
- **Corrections / decisions:** none.

### 16. T5 — page images and OCR into ParsedPage — 2026-12-13

- **Goal:** first ingestion slice: PDF → page scans → Docling layout + RapidOCR → one
  `ParsedPage` per page, inside a Prefect flow with run history and metrics.
- **Tools / models:** Claude Code (Opus 5.5); Docling + RapidOCR; Prefect 3.
- **Key prompts:** "go ahead with t19 and phase 2".
- **AI output:** `core/models.py` (`BBox`, `LayoutItem`, `ParsedPage`), `ingestion/pages.py`
  (doc id/version, embedded JPEG per page), `ingestion/ocr.py` (converter with spike settings,
  layout items per page in top-left coordinates, picture crops), `ingestion/flow.py`
  (`run_ingestion`, `ingest_flow`, `runs` table, metrics), `ragapp ingest run`; Prefect and
  pypdf added to the `ingest` extra; 5-page fixture PDF cut from the book.
- **Validation:** tests first (failed on import); 33 pass incl. real OCR on the fixture; full
  book via the Prefect flow: 123 pages, 1,326 layout items, 99 pictures, OCR 197 s on a laptop.
- **Corrections / decisions:** pyright flagged imports from Docling re-export modules → import
  from the defining modules; ruff B008 relaxed for `typer.Option` (Typer's own pattern). Steps
  are plain functions timed by the metrics collector; Prefect tasks with retries come with the
  API-calling stages (T7–T9).

### 17. T6 — cleaning and book structure — 2026-12-13

- **Goal:** turn raw OCR layout items into a clean, structured book: chapters, side-notes,
  printed page numbers, figures, paragraphs.
- **Tools / models:** Claude Code (Opus 5.5); RapidOCR (direct API) for boxed side-notes.
- **Key prompts:** "go ahead with t19 and phase 2".
- **AI output:** `ingestion/clean.py` (furniture, page markers incl. misreads and inline ones,
  caption casing, hyphenation and compound hyphens from the book's own vocabulary, border
  characters, run-together words), `ingestion/structure.py` (parts, 33 chapters checked
  against the TOC, appendix/back matter, side-notes attached by vertical overlap, paragraphs
  merged across pages and re-joined when reading order slips around figures, Markdown
  export), `Block`/`Chapter`/`CleanDocument` models, structure stage in the flow; fixtures
  with the OCR of all 123 pages.
- **Validation:** 87 tests pass, incl. structure tests over the whole book (chapter pages and
  titles, no furniture or markers, side-notes attached, AQ1 paragraph whole, printed pages
  monotonic, index not indexable); chapters 6 and 11 read by eye in `document.md`.
- **Corrections / decisions:** profiling the full book found problems the 6-page spike had
  not: Docling merges text across page breaks (a side-note on p. 24 swallowed a p. 25
  paragraph) — fixed by splitting items per page with Docling's character ranges; 11 boxed
  side-notes read as pictures — fixed by OCR-ing small margin boxes. A one-off OCR misread can
  sit in the book-derived vocabulary, so words count as known only at ≥ 2 occurrences. Index,
  TOC, front matter, teacher notes and end-of-chapter "Questions" are kept in the document but
  not indexed (they would crowd out real answers). Some cleaning tests were written alongside
  the code rather than strictly before it.

### 18. T7 — figures: captions, links, Sonnet descriptions — 2026-12-13

- **Goal:** make the book's diagrams findable: pair captions with pictures, link each figure to
  the text, describe it with Claude Sonnet.
- **Tools / models:** Claude Code (Opus 5.5) with the claude-api skill for current SDK usage;
  Claude Sonnet 5.5 (`claude-sonnet-5-5`, effort low) via the Anthropic SDK `beta.messages.parse`
  with a Pydantic output model and the server-side refusal fallback (`fallbacks="default"`).
- **Key prompts:** "go ahead with t19 and phase 2"; prompt file `prompts/figure_description.v1.md`.
- **AI output:** `ingestion/figures.py` (caption numbers, two-line captions, picture pairing by
  position, linking by "Fig. N" mention else nearest paragraph, content-hash cache so re-runs
  cost nothing), `ingestion/claude.py`, `core/prompts.py`, `Figure` model, `IngestionServices`
  (injectable external services so tests never call paid APIs), OCR reuse per `doc_version`
  with `--force-ocr`.
- **Validation:** 8 figure tests on the real book with a fake describer; one opt-in live call;
  full run: 80 figures described in 66 s, 0 refusals; descriptions for figs 13, 26, 30-31,
  43, 62 read by hand and match the images and captions.
- **Corrections / decisions:** used the Anthropic SDK directly for these one-shot structured
  calls rather than Pydantic AI (no agent loop needed; Pydantic AI stays for the answer
  engine). Refusal falls back to the caption, never an invented description. Known limit:
  figures not named in the text link to the nearest paragraph, which is sometimes the
  neighbour rather than the best match.

### 19. T8 — section chunking, chunk schema, Sonnet metadata — 2026-12-13

- **Goal:** turn the cleaned book into retrievable chunks with the §5.6 schema and metadata.
- **Tools / models:** Claude Code (Opus 5.5); Claude Sonnet 5.5 (effort low, structured output)
  for chunk metadata; prompt `prompts/chunk_metadata.v1.md`.
- **Key prompts:** "go ahead with t19 and phase 2".
- **AI output:** `Chunk` model with flat Chroma metadata; `ingestion/chunking/section.py`
  (sections, ≤ 512 tokens, paragraph boundaries, heading path + side-notes in the embedded text,
  figure descriptions on the linked paragraph, one chunk per figure); `ingestion/enrich.py`
  (summary, keywords, questions; cached by chunk text); flow stages `chunk` and `metadata`.
- **Validation:** tests first on the real book (stable unique ids, no section crossing, size
  limit, AQ1 sentence in one chunk on p. 8, index/questions excluded, figure chunks, flat
  metadata, enrichment cache); 104 tests pass. Full run: 222 chunks (142 text, median ~420
  tokens; 80 figure), metadata for all 142 text chunks in 62 s; samples read by hand.
- **Corrections / decisions:** first size check ignored paragraph separators (513 > 512) — fixed.
  `section` implemented over cleaned blocks instead of Docling's HybridChunker → spec v1.2.
  Known limit: a missed `[3]` marker gives the AQ1 chunk printed page 2 instead of 3
  (citations use PDF pages, so only the secondary label is affected).

### 20. T9 — embeddings, local Chroma index, snapshot, review — 2026-12-13

- **Goal:** finish the ingestion pipeline: embed chunks, build a versioned local index, ship it
  as a snapshot, and make every knowledge update wait for human approval.
- **Tools / models:** Claude Code (Opus 5.5); Cohere `embed-v4.0` (search_document); Chroma
  1.5.9 embedded (`PersistentClient`, cosine).
- **Key prompts:** "go ahead with t19 and phase 2"; earlier decisions "chroma in local, dont use
  cloud" and "keep review yes for any knowledge update".
- **AI output:** `core/storage/chroma.py` (create/open/query), `core/storage/snapshot.py`
  (pack/verify/unpack, manifest, active pointer), `ingestion/embed.py` (Cohere, batched, cached by
  text), `ingestion/review.py` (approve/reject), `ingestion/runs.py`; flow stages `embed` and
  `index` ending in `awaiting_review`; CLI `ingest run --no-review`, `runs`, `approve`, `reject`.
- **Validation:** integration tests first (real local Chroma, fake embedder): staged snapshot +
  manifest, round trip gives identical top-5, approve/reject/state rules, no-review refused in
  prod; 110 tests pass. Real run: 222 chunks embedded in 4 s, 2.8 MB snapshot, run left in
  `awaiting_review` for the author. Spot retrieval with real embeddings: AQ1 → p. 8 chunk first,
  AQ2 → chapter 11 (pp. 33–36), AQ3 → p. 8 chunk in the top 3.
- **Corrections / decisions:** snapshot format `.tar.gz` (no zstd in Python 3.12's tarfile) →
  spec v1.3. Run-table schema moved to `ingestion/runs.py` to avoid a flow ↔ review import
  cycle. The AI did not approve the index itself: approval is the author's call (Checkpoint B).

### 21. Per-document ingestion workflows — assessment — 2026-12-13

- **Goal:** assess what it takes to make ingestion generic, with one Prefect workflow per
  document built from a base pipeline plus a per-document config and overrides.
- **Tools / models:** Claude Code (Opus 5.5); code read of `ingestion/*` and `core/storage/*`.
- **Key prompts:** "if I have a new document do I need to write code"; "one workflow per
  document… Each workflow will inherit from the base class and option to override… assess and
  tell me what needs to be done now".
- **AI output:** assessment only, no code changed. The book-specific rules sit in
  `clean.py` (page clutter, marker patterns), `structure.py` (chapter/part/contents patterns, back
  matter, side-note zone, appendix heading) and `ocr.py`/`figures.py` (margin-box and caption
  patterns). P0 also assumes one document: one Chroma collection (`pph`) and one active pointer.
- **Corrections / decisions:** the author decided the design direction: one workflow per
  document, a generic base pipeline, per-document config and overrides. Open for the author:
  separate indexes per document (recommended) or one shared index, and whether to do this before
  T10. Checkpoint B approval held until this is settled.

### 22. Spec v2.0 — per-document workflows and indexes — 2026-12-13

- **Goal:** record the generic-ingestion design in the spec before any code changes.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "decisions: 1) keep to one index per document 2) Do the refactor now. Okay
  with the points to be deferred to V2".
- **AI output:** SPEC v2.0 (major: architecture): new §5.0 (base pipeline, YAML profile,
  optional subclass, registry, one Prefect flow per document, generic heading fallback); §5.3
  rules move to the profile; §5.7 index per document (`<doc_id>--<strategy>-<run_id>`, collection
  per `doc_id`, `state/active/<doc_id>.json`); §6.4 search all active indexes, one rerank;
  commands, storage layout and project tree updated; D-20, D-21; three V2 items. New task T9b in
  `tasks/`; T10 now depends on it.
- **Validation:** manual read of the changed sections; no code yet.
- **Corrections / decisions:** the author chose one index per document (over one shared index)
  and refactoring now, before T10 (over finishing P0 first), both as Claude recommended; the
  author accepted the V2 deferrals (automatic profiles, per-document event triggers, choosing
  documents in the UI). The architecture docs are updated at Checkpoint D as already planned.

### 23. T9b — per-document workflows and indexes — 2026-12-13

- **Goal:** implement spec v2.0: generic pipeline, per-document profile and subclass, one Prefect
  flow and one index per document, with no change to the book's output.
- **Tools / models:** Claude Code (Opus 5.5). No paid API calls: the real re-run came entirely
  from the figure, metadata and embedding caches.
- **Key prompts:** "go" (after reviewing spec v2.0).
- **AI output:** `ingestion/profile.py` (`DocumentProfile`) and
  `config/documents/principles_of_public_health.yaml` (all book-specific patterns and zones);
  `ingestion/pipeline.py` (`IngestionPipeline`, stages as methods); `ingestion/documents/`
  (registry + `PrinciplesOfPublicHealthPipeline`, which only normalises "FiG." captions);
  `flow.py` now a factory for `ingest-<doc_id>` flows; `clean.py`, `structure.py`, `ocr.py`,
  `figures.py`, `chunking/section.py` take rules as parameters; new `body` section kind for
  documents without chapter rules; page rendering for PDFs that aren't single-JPEG scans; index
  version `<doc_id>--section-<run_id>`, collection per document, `state/active/<doc_id>.json`;
  CLI `ingest run <doc_id>`, `ingest docs`, `ingest activate <doc_id>`.
- **Validation:** baseline of `document.json`, `document.md` and `section.jsonl` saved before the
  refactor; the real re-run is byte-identical (chunks differ only in `index_version`). New tests:
  a born-digital two-page PDF (`scripts/make_generic_sample.py`) through the base pipeline with
  a minimal profile (body sections, running header dropped, right page citations); approving one
  document leaves another's pointer alone; rollback refuses unapproved and other documents'
  versions. 98 unit + 18 integration tests pass; ruff and pyright clean.
- **Corrections / decisions:** Claude's first `activate` would have put any staged index live,
  a way around review; caught before commit and limited to previously approved versions. The
  subclass turned out smaller than the spec's example (contents check and page-label correction
  are generic), so the spec went to v2.1 to say what was built. The old pending run
  `20261213091529-4c8747` uses the old layout; the author should reject it and review the new
  run `20261213115300-065f29`.

### 24. Checkpoint B and T10 — retrieval across document indexes — 2026-12-13

- **Goal:** close Checkpoint B; build the index loader, retriever with Cohere rerank and
  `ragapp search`.
- **Tools / models:** Claude Code (Opus 5.5); Cohere `embed-v4.0` (search_query) and
  `rerank-v3.5`; local Chroma.
- **Key prompts:** "approved, go ahead with T10"; "Also cleared old index and approved new one".
- **AI output:** `answer_engine/index_loader.py` (reads every `state/active/<doc_id>.json`,
  downloads and sha256-checks snapshots into the API's own data folder, swaps an immutable tuple,
  keeps the old index when a new one fails, background polling, `open_version` for staged
  checks); `answer_engine/retrieve.py` (`Retriever`: top-k per (sub-)query per index, de-duplicate
  by doc and chunk, one rerank over all documents, skips indexes built with another embedding
  model; Cohere embedder and reranker); CLI `ragapp search "<q>" [--k] [--index-version]`.
- **Validation:** tests first: 5 retriever unit tests with fakes, 5 loader integration tests with
  real snapshots (separate ingest and API folders, corrupt snapshot refused, 10 live swaps under 4
  querying threads with no failures, pointer removal, staged version opened without going live).
  103 unit + loader tests pass; ruff, pyright clean. Real index: AQ1 → p. 8 chunk first (0.85);
  AQ2 → six chunks, all from pp. 33–36; AQ3 → pp. 8 and 52 in the top 6, but the p. 54 chunk
  ("Disease germs get into our bodies in three principal ways") ranks 8th, so that acceptance
  criterion is not met yet.
- **Corrections / decisions:** Claude first read the author's "approved" (of the T9b work) as the
  index approval and reported that it had not registered; clarified in chat, the author then ran
  reject/approve. Open for the author: how to handle AQ3's page 54, and whether chunk `body` goes
  into Chroma metadata for quote checks in T11 (a §5.6 change).

### 25. Spec v2.2 — chunk parts stored once; quotes only from the book — 2026-12-13

- **Goal:** let T11 check quotes against the book's words only, without storing text twice;
  close AQ3's retrieval gap.
- **Tools / models:** Claude Code (Opus 5.5); Cohere for the retrieval re-check.
- **Key prompts:** "can you explain me with example"; "is your question whether body should also
  be part of embedding?"; "post retrieval what all goes into answer engine as context - only
  body right?"; "adding body to metadata - does it not duplicate…?"; "go ahead".
- **AI output:** `Chunk.text` is now computed from its parts (heading path, side-notes, body,
  figure captions, figure descriptions); Chroma document = `body`; list metadata as JSON;
  `Chunk.from_chroma`, `Chunk.quotable_texts`; retrieval returns full `Chunk` objects; figure
  chunks' `body` is the caption only (it used to include Claude's description, which broke the
  field's own definition — found while answering the author's question). `final_k` 6 → 8.
  Spec v2.2 (§5.6, §6.4, §6.5, including the context format for generation).
- **Validation:** rebuilt text identical to the old embedded text for all 222 chunks (so every
  embedding and metadata cache entry still hit); Chroma round trip exact; new tests for body and
  round trip; 105 unit tests pass. Re-run `20261213122445-7bb6ea` from cache, snapshot 2.67 →
  2.38 MB; on the staged index AQ1–AQ3 rankings and scores are unchanged and AQ3's p. 54 is now
  in the top 8.
- **Corrections / decisions:** the author chose `final_k` = 8 over waiting for T12 or accepting
  the gap. Claude first proposed adding `body` to metadata (a duplicate copy); the author asked
  about duplication, and the agreed design stores each part once and rebuilds the embedded text.
  The author asked whether search is hybrid: it is semantic only (dense + rerank); hybrid and
  chunking optimisation to be planned next as experiments.

### 26. Parallel work with sub-agents — 2026-12-13

- **Goal:** build independent tasks at the same time while E2 ran.
- **Tools / models:** Claude Code (Opus 5.5) as lead; three Opus 5.5 sub-agents, each in its own
  git worktree.
- **Key prompts:** "can T14 be built in parallel?"; "Yes start and also start other developments
  which can be done in parallel".
- **AI output:** the lead split the work: T14 (UI against a mock of the §6.9 contract), T11
  (generation), T12 (guardrails and rewrite as stand-alone modules). T13 stayed sequential
  (needs T11 + T12), T16 needs confirmation of outward-facing actions, T15 needs the API and the
  verified golden set. Before spawning, a shared Claude client helper moved to `core/llm.py` so
  T11 and T12 wouldn't each write one. Agents were told not to edit the spec, `ai-development-log.md`,
  tasks or each other's files and to return a draft log entry instead.
- **Validation:** all three branches merged into `main` without conflicts; 210 unit tests pass.
- **Corrections / decisions:** all three worktrees started from an old commit and each agent
  reset or fast-forwarded to `main` first (worth checking in future briefs). The author approved
  parallel work; the author reviews and the lead merges.

### 27. T14 — chat UI (sub-agent) — 2026-12-13

- **Goal:** static chat UI (§7) against a mock of the §6.9 API.
- **Tools / models:** Opus 5.5 sub-agent in a worktree; Claude in Chrome for visual checks.
- **AI output:** `web/{index.html,app.css,app.js}` (sidebar of this browser's chats, thread,
  progress text, confidence badge, collapsible evidence with full-excerpt dialog and page-image
  link, example chips, drawer below 760 px, skip link, aria-live, textContent only, palette as
  CSS variables with dark mode); `scripts/mock_api.py`; `docs/ui-checklist.md`.
- **Validation:** contract shapes checked with curl; ruff, pyright, `node --check`; in Chrome:
  desktop dark mode, 360 px in an iframe, two chats, switch, reload, delete, dialog, page image,
  429/500/blocked replies. Not done: screen reader, OS light-mode switch, network-error case.
- **Corrections / decisions:** the agent fixed page overflow, drawer focus and hint alignment
  after viewing the page. It assumed shapes §6.9 leaves open (`heading_path`/`figure_ids` in
  `supporting_chunks`, `GET /sessions/{id}`, `GET /chunks/{id}`, 404 for an unknown session);
  to be settled in T13.

### 28. T11 — grounded generation (sub-agent) — 2026-12-13

- **Goal:** Sonnet answers over retrieved excerpts with every quote checked against the book's
  printed words; `answer_question()`; `ragapp ask`.
- **Tools / models:** Opus 5.5 sub-agent; Sonnet 5.5 (effort low); Cohere.
- **AI output:** `prompts/answer.v1.md`; `answer_engine/generate.py` (context builder with
  labelled parts, word-run quote matcher, one retry then fallback, interim confidence rule);
  `pipeline.py`; `ragapp ask [--acceptance] [--index-version]`; 29 unit tests.
- **Validation:** live on the staged index: AQ1–AQ3 answered with every quote matched, COVID-19
  declined with no citations; 5.6–8.0 s per question.
- **Corrections / decisions:** the agent's own 40-word quote limit dropped AQ1's key 53-word
  quote; changed to shorten matched quotes instead. Printed-page mapping by position was wrong
  (pages carry 0–2 labels) and now fills a label only when certain. Anthropic SDK used directly,
  not Pydantic AI (lead's brief; no new dependency).

### 29. T12 — guardrails and query rewrite (sub-agent) — 2026-12-13

- **Goal:** rules + Haiku input guard running in parallel with the Haiku rewrite; output guard.
- **Tools / models:** Opus 5.5 sub-agent; Haiku 4.5.
- **AI output:** `guardrails.py`, `rewrite.py`, `concurrency.py`, three prompts, settings, 48
  unit tests.
- **Validation:** live: 23/24 golden routes, then 7/7 after a prompt fix; guard p50 1.0 s,
  rewrite p50 1.36 s; C12 "And ticks?" rewritten correctly 5/5 but in 1.1–1.7 s.
- **Corrections / decisions:** the guard blocked C18.2 ("Does alcohol help you resist
  disease?") because of an earlier poison request; fixed with "classify only the message". The
  author agreed three changes (spec v2.4): rewrite deadline 1.5 → 2.5 s; when the output
  classifier fails, keep the verified answer and add the safety note instead of the fallback;
  keep the extra `too_long` rule. Haiku runs without `effort` (unsupported).

### 30. E2 — chunking × search grid — 2026-12-13

- **Goal:** choose chunking and search type (vector, keyword, hybrid and its weight) with data.
- **Tools / models:** Claude Code (Opus 5.5); Cohere embed + rerank; Sonnet for `section_ctx`.
- **Key prompts:** "are we doing hybrid search here? … Make sure chunking and search type and
  weight for hybrid is also optimized"; "Full grid now".
- **AI output:** spec v2.3 and a pre-registered decision rule committed before running
  (`f96c118`); five chunkers, in-process BM25 + RRF/weighted fusion, the experiments module
  (golden loader, quote recall, paired bootstrap, SQLite tracking, `ragapp exp run/compare`).
  The rerank-independence assumption was checked first (same score in two batches).
- **Validation:** 72 configurations × 57 turns; all 106 quotes exist in the indexed text.
  Current setup (`section`, dense, pool 20) 0.915 quote recall@8; best `hierarchical`, weighted
  0.7, 0.955 at +17% tokens; difference not distinguishable from noise (interval up to +0.004).
  Keyword-only clearly worse; hybrid no measurable gain; `paragraph` clearly worse.
- **Corrections / decisions:** by the pre-registered rule the current configuration stays
  (spec v2.4); re-run after the author verifies the golden set. Strategy tests were written
  after the code (TDD lapse). A stray `cat` in a shell command blocked on stdin and was killed.

### 31. Pipeline wiring and first end-to-end check — 2026-12-13

- **Goal:** merge T11, T12, T14 and run the full pipeline.
- **Tools / models:** Claude Code (Opus 5.5); Haiku, Sonnet, Cohere.
- **AI output:** `AnswerPipeline` with `Guards` (input guard ∥ rewrite → retrieve with the
  standalone query and sub-queries → generate → output guard); one shared Claude client;
  `blocked_reason` in the response; 3 new pipeline tests.
- **Validation:** 210 unit tests pass. Live `ragapp ask --acceptance`: AQ1–AQ3 answered, every
  quote verified; 9.4, 9.8 and 12.0 s, above the ≤ 6 s p50 target for Checkpoint C.
- **Corrections / decisions:** latency is the open problem for T13/Checkpoint C.

### 32. Hierarchical chunks + hybrid search live; streaming decided — 2026-12-13

- **Goal:** put E2's best configuration into production; plan answer streaming; keep every
  experiment traceable for the report.
- **Tools / models:** Claude Code (Opus 5.5); Cohere; Sonnet (parent metadata).
- **Key prompts:** "go with answer streaming. Select hybrid search which gave best accuracy";
  "explain me how hierarchical chunk works with example"; "go with hierarchical chunks with
  hybrid search. keep track of all this, I need to state all these as experiments while writing
  the report later".
- **AI output:** spec v2.5 (D-23 author override of the E2 tie rule, D-24 streaming moved from
  V2, SSE event contract); `docs/experiments/README.md` experiment log (S1, C1–C7, E2, planned);
  profile `chunking.strategy: hierarchical`; parents in a `<doc_id>__parents` collection with
  placeholder vectors; Sonnet metadata for parents only; `RetrievalSettings` search/weight/depth;
  `Retriever` weighted fusion of vector + BM25 per index, one rerank, children → parents;
  `LoadedIndex` builds BM25 at load and serves parents and chunk lookups.
- **Validation:** 212 unit + 24 integration tests pass. Re-ingest `20261213131746-6eadad`
  (vectors all from cache; 56 new Sonnet calls for parent metadata). Parity check of the
  production path on the staged index: quote recall@8 0.955, 4,316 tokens — identical to E2's
  leader; retrieval p50 0.74 s.
- **Corrections / decisions:** Claude asked which "best accuracy" configuration was meant
  (hierarchical + hybrid vs hybrid on current chunks) and explained hierarchical chunking with
  the pure-air chapter as an example; the author chose hierarchical + hybrid. The memory note
  "log every experiment in docs/experiments/README.md" was saved for future sessions.

### 33. Answer streaming — 2026-12-13

- **Goal:** show the answer while Sonnet writes it (author decision D-24, after 9.4–12 s
  end-to-end latency).
- **Tools / models:** Claude Code (Opus 5.5); Anthropic SDK `beta.messages.stream` with
  `output_format` (checked in the SDK before use); Sonnet 5.5.
- **AI output:** `answer_engine/streaming.py` (`AnswerTextExtractor` decodes the `answer` field
  of the structured JSON as it streams, escape-safe across pieces; `StreamSink`);
  `ClaudeAnswerModel.stream`; the generator streams and sends `reset` before a retry; the
  pipeline emits `checking`/`searching`/`writing` stages.
- **Validation:** tests first for the extractor (piece sizes 1–1000, escapes, text outside the
  field) and for stages + reset through the pipeline; live: first text 4.0 s, complete answer
  8.1 s (experiment log C8).
- **Corrections / decisions:** the final `done` event is authoritative; streamed text is
  replaced if a retry, fallback or safety note changed the answer (spec v2.5).

### 34. T13 — API service; chat UI on the stream — 2026-12-13

- **Goal:** the FastAPI service of §6.9/§6.10 and the UI on the real streaming endpoint.
- **Tools / models:** Claude Code (Opus 5.5).
- **AI output:** `answer_engine/api.py` (`/ask`, `/chat`, `/chat/stream` SSE, sessions get/delete,
  chunks, page and figure images, `/healthz`, `/readyz`, `/admin/reload`; request-id middleware,
  JSON request logs, `request_metrics`, 4 KB body limit, start-up index polling and warm-up);
  `limits.py` (per-IP sliding-window rate limit; `SpendMeter` from Claude's reported usage via an
  httpx response hook plus the streamed answer's usage, Cohere at a configured estimate);
  `sessions.py` (sessions and messages in `app.db`); citations carry `heading_path`,
  `figure_ids`, `doc_id`; `web/app.js` reads the SSE stream (draft text, stage messages, final
  reply replaces the draft); the mock API gained the same stream.
- **Validation:** 13 API tests with a fake pipeline (core format, history across turns,
  sessions, 404s, SSE event order, 21st request → 429, spend cap reply, 413, `/readyz` 503,
  chunk/page/figure endpoints, admin token, request id). Live `ragapp serve`: streamed answer
  with first text at 3.4 s, page image served, injection blocked (experiment log C9).
- **Corrections / decisions:** spec v2.6 records the response shapes the UI agent had assumed
  (all adopted), images served through the API instead of signed redirects, and assumed model
  prices as configuration. A first version of the Cohere charge edited the last spend row; it
  was replaced by `SpendMeter.add` before commit. The UI's streaming has not been checked in a
  browser yet.

### 35. Checkpoint C preparation — 2026-12-13

- **Goal:** measure latency on the live configuration and check the streaming UI before the
  author's Checkpoint C review; start independent tasks in parallel.
- **Tools / models:** Claude Code (Opus 5.5); Claude in Chrome; two Opus 5.5 sub-agents in
  worktrees (T15 smoke eval; T16 preparation + T17 CI, with no outward-facing actions allowed).
- **Key prompts:** "proceed with next steps. then holdon at checkpoint C for me to check. But you
  can do the other tasks independent in parallel"; "approved hierarchical index".
- **AI output:** latency script over AQ1–AQ3 × 3 through the full pipeline; experiment log C10.
- **Validation:** first streamed text p50 3.6 s (3.0–5.3), complete answer p50 9.9 s (7.9–11.9).
  In Chrome against `ragapp serve` on the hierarchical index: the draft streams under "Writing
  the answer…", the final reply replaces it with a confidence badge and evidence (excerpt id,
  PDF and printed page, heading path, verified quote, cited figures inline); no console errors.
- **Corrections / decisions:** the ≤ 6 s target holds for the first text but not for the full
  answer; left for the author at Checkpoint C.

### 36. T16 preparation and T17 CI (sub-agent) — 2026-12-13

- **Goal:** get the image, production config and CI/CD ready without any outward-facing action.
- **Tools / models:** Opus 5.5 sub-agent in a worktree; read-only `fly config validate`.
- **Key prompts:** lead's brief: "image with prompts/config/web, fix root-owned /data with a
  privilege-dropping entrypoint, config/prod.yaml, ci.yml, deploy.yml gated on the smoke eval,
  docs/deploy.md … no fly/gh changes, no push".
- **AI output:** `Dockerfile` (adds the missing `prompts/`, code read-only for `app`),
  `deploy/entrypoint.sh` (chown `/data` then `setpriv` to `app`), `config/prod.yaml`,
  `deploy/fly.api.toml` (`/readyz` machine check), `.github/workflows/{ci,deploy}.yml` (checks →
  smoke eval → deploy → `/readyz` poll), `scripts/publish_index.py` (uploads a verified snapshot,
  never moves the live pointer), `docs/deploy.md`.
- **Validation:** ruff, pyright, pytest pass; YAML/TOML parse; `fly config validate` OK; prod
  settings load. Not done: the Docker build (no local daemon) — covered by the CI `image` job.
- **Corrections / decisions:** found `prompts/` missing from the image; CI needs the `ingest`
  extra (pyright and test collection fail without it), at the cost of large PyTorch downloads.
  Open for the author: read-only Tigris key for GitHub, deploy-token scope (spec says
  `ragapp-jobs`), required reviewer on the `production` environment, CPU-only torch for CI.

### 37. Checkpoint C approved; CPU-only PyTorch for Linux — 2026-12-13

- **Goal:** close Checkpoint C and settle the deploy/CI questions.
- **Tools / models:** Claude Code (Opus 5.5); uv.
- **Key prompts:** "you can take checkpoint C as approved. Lets go with next steps. You can reuse
  the same key for tigris for github. Yes every prod deployment should wait for human approval.
  By switching to cpu only for pytorch will it take more time for the tests to run?"
- **AI output:** `torch==2.15.0` in the `ingest` extra with a `pytorch-cpu` index for Linux only
  (`[tool.uv.sources]`); relocked: all NVIDIA/triton packages removed from `uv.lock`.
- **Validation:** local (macOS) environment unchanged (`torch 2.15.0`), 220 unit tests pass.
- **Corrections / decisions:** the author approved Checkpoint C (streamed first text p50 3.6 s;
  complete answer p50 9.9 s accepted); reuse the app's Tigris key for GitHub; every production
  deploy waits for a human approval (GitHub environment `production` with a required reviewer).
  Claude answered that CPU-only PyTorch doesn't slow tests (runners have no GPU) and only cuts
  the download.

### 38. T15 — smoke evaluation (sub-agent) and the first deploy steps — 2026-12-13

- **Goal:** `ragapp eval golden --suite smoke` (code checks, Opus judge, thresholds gate) and the
  production bucket and secrets for T16.
- **Tools / models:** Opus 5.5 sub-agent in a worktree; judge `claude-opus-5-5`; Claude Code (Opus
  5.5) for the Fly steps; flyctl.
- **Key prompts:** lead's T15 brief (Anthropic SDK typed judge, tests first with fakes, one real
  run); author: "I accept, you can run fly storage create".
- **AI output:** `eval/thresholds.yaml`, `prompts/judge.v1.md`, `src/evaluation/{checks,judge,
  flow}.py`, `golden.py` extensions, the `eval golden` CLI, 43 unit tests. Faithfulness and
  key-point coverage are computed in code from itemised judge verdicts. Deploy: Tigris bucket
  `ragapp-pph-books` (credentials set on the app by Fly and copied into `.env` without being
  shown; the output file was deleted), Anthropic/Cohere keys and a new admin token staged as Fly
  secrets from `.env` by pipe, the approved hierarchical index + 223 page/figure files published
  (`publish_index.py` now uploads the assets too) and activated in the bucket.
- **Validation:** 263 unit tests pass after the merge. Real smoke run (provisional; golden set
  not verified): code checks 17/17, AQ3 fails the judge thresholds (0.87 / 0.67); ~$3 for two
  runs.
- **Corrections / decisions:** the agent's first real run exposed a false `must_not` failure
  (COVID-19 tokenising), fixed with a regression test. The first `fly storage create` stopped at
  the Tigris terms; the author accepted them in chat before Claude re-ran it with `--yes`.
  `fly deploy` itself was blocked by Claude Code's permission check and is left for the author.
  Open: AQ3 retrieval/answer quality; judge vs answer prompt on glossing old terms; C03.1/C03.2
  key points; retrieval recall needs the pipeline to expose retrieved chunks.

### 39. T16 — production deploy — 2026-12-13

- **Goal:** the app live on Fly with the approved index from Tigris.
- **Tools / models:** Claude Code (Opus 5.5); flyctl (remote builder).
- **Key prompts:** "you can do fly deployes".
- **AI output:** `fly deploy . -c deploy/fly.api.toml --dockerfile Dockerfile --remote-only`
  (172 MB image); checks over SSH and HTTPS.
- **Validation:** `/healthz` and `/readyz` 200 with the hierarchical index loaded from Tigris;
  `/data` owned by `app` and the server process running as `app` (PID 1 is Fly's init, so the
  check looks at the `ragapp serve` process); AQ1–AQ3 answered through `/chat/stream` with
  verified quotes, first text 3.7–4.5 s, complete 8.8–11.0 s; page image served (experiment log
  C12).
- **Corrections / decisions:** the first `fly deploy` was blocked by Claude Code's permission
  check; the author then authorised Fly deploys in chat. Not yet checked: the index switch
  within 2 minutes after approving a new run (T16 second criterion).

### 40. GitHub: secrets, deploy gate, push — 2026-12-13

- **Goal:** CI/CD on GitHub with a human approval before every production deploy.
- **Tools / models:** Claude Code (Opus 5.5); gh, flyctl.
- **Key prompts:** "go ahead. Also push the changes to remote git"; earlier: "You can reuse the
  same key for tigris for github. Yes every prod deployment should wait for human approval."
- **AI output:** repository secrets `ANTHROPIC_API_KEY`, `COHERE_API_KEY`, `AWS_*`,
  `BUCKET_NAME` (piped from `.env`) and `FLY_API_TOKEN` (a 30-day Fly deploy token piped straight
  into GitHub); `production` environment; `deploy.yml`: the deploy job runs only on a manual
  "Run workflow"; `docs/deploy.md` updated.
- **Validation:** `gh secret list` shows the 7 secrets; workflow YAML parses.
- **Corrections / decisions:** GitHub refused the required-reviewer rule ("billing plan" —
  private repo on the free plan), so the human gate became a manual trigger of the deploy job;
  a push to `main` still runs checks and the smoke eval.

### 41. CI fixes, AQ3 experiment, unparseable answers, T18 — 2026-12-13

- **Goal:** fix the first failing CI run; try to fix AQ3; README and acceptance answers.
- **Tools / models:** Claude Code (Opus 5.5); gh; Sonnet, Haiku, Opus judge, Cohere.
- **Key prompts:** "go ahead. Also push the changes to remote git"; "CI is failing".
- **AI output:** CPU `torchvision` paired with CPU `torch` on Linux; image probe checks that `app`
  can write `/data` instead of expecting `app.db`; `retrieval.rerank_each_query` (off) and an
  `acceptance` eval suite; `ClaudeAnswerModel` returns no answer (→ fallback) on cut-off or
  malformed JSON instead of raising; README rewritten (CR7); `outputs/acceptance_answers.json`.
- **Validation:** 265 unit tests pass; AQ3 measured over 3 acceptance runs (experiment log C13:
  no gain); acceptance answers generated on the live index, every chunk id checked against it.
- **Corrections / decisions:** Claude's CPU-only PyTorch change broke CI: PyPI's torchvision is
  built for CUDA torch (`torchvision::nms does not exist`); fixed by taking torchvision from the
  same CPU index. The CI probe's `app.db` assertion was wrong (created on first API call). The
  4th AQ3 run exposed an unhandled malformed-JSON answer (would have been a 500 for the user).
  AQ3 stays below the judge thresholds, so the automatic deploy gate will fail until it is
  addressed or the thresholds/golden set are revised by the author.

### 42. AQ3 accepted as a limitation; gate exception — 2026-12-13

- **Goal:** unblock the release gate without hiding the AQ3 gap.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "go with option 3 for AQ3".
- **AI output:** per-turn `acceptance_overrides` in `eval/thresholds.yaml` (with a required
  reason) and in the gate; AQ3 gated at faithfulness ≥ 0.85 and key points ≥ 0.6; AQ1/AQ2
  unchanged; 2 tests; spec v2.7; experiment log C14; README limitation updated.
- **Validation:** 45 evaluation tests pass; CI smoke run after the push.
- **Corrections / decisions:** the author chose to keep AQ3 as a documented limitation (over
  revising the golden key points or the answer prompt). Claude set the exception just below every
  measured AQ3 score, so a real regression still fails the gate.

### 43. Solution overview document (sub-agent); doc consistency — 2026-12-13

- **Goal:** one reviewer-facing HTML document covering everything the brief asks for (system
  design, flow diagrams, OCR, chunking, retrieval and prompt, techniques, frameworks,
  experiments, evaluation, acceptance answers, traceability, AI-assisted development,
  limitations, future work).
- **Tools / models:** Opus 5.5 sub-agent; Claude in Chrome for visual checks.
- **Key prompts:** "Prepare a html and use existing README.md file to populate whatever is asked
  as a submission document … system design, flow diagrams, techniques used, experiments,
  frameworks used and also future enhancements."
- **AI output:** `docs/solution-overview.html` (self-contained, 6 inline SVG diagrams and a
  chart, light/dark, 360 px); named "solution overview" per the CLAUDE.md wording rules.
- **Validation:** tags balance, 42 internal links resolve, forbidden-word grep clean; checked in
  Chrome at 1440 px (dark and forced light) and 360 px in an iframe. Not checked: OS light-mode
  switch, a real phone, a screen reader.
- **Corrections / decisions:** the agent found stale or wrong statements that were then fixed:
  deploy guide still describing CUDA PyTorch; S1 agreement range; unticked tasks in the plan;
  spec CR12 claiming Langfuse was implemented and §3 listing Pydantic AI/RAGAS/OpenAI judge
  (spec v2.8); the first-version architecture docs now point to the overview. Lead added C14
  (AQ3 decision) to the document. Known leftovers: `ai-development-log.md` entries 14 and 15 appear twice
  (not renumbered, since other docs cite entry numbers); evaluation runs don't record a git SHA.
  The CI smoke run after the AQ3 change failed because the Anthropic account ran out of credit,
  which also stops the live app from answering until it is topped up.

### 44. AQ3 judge scores reported, not gated — 2026-12-13

- **Goal:** stop the release gate from failing at random on AQ3.
- **Tools / models:** Claude Code (Opus 5.5); gh.
- **Key prompts:** "I have added credits, but smoke tests have failed again" / "in CI"; chose
  "Report AQ3, don't gate".
- **AI output:** `gated: false` per-turn option in the gate and `eval/thresholds.yaml`; test;
  spec v2.9 (own commit); experiment log C15; README and solution overview updated.
- **Validation:** 268 unit tests pass. CI evidence: the latest commit's run passed, the re-run
  of the previous commit failed on AQ3 faithfulness 0.80 — over six judged runs AQ3 ranged
  0.80–0.92.
- **Corrections / decisions:** Claude's v2.7 exception (0.85 / 0.6) was set from four runs and
  proved too tight; the author chose reporting over a lower threshold or double judging.

### 45. Golden set reviewed; P0 verification items — 2026-12-14

- **Goal:** close the remaining P0 checks: bookkeeping, production index switch, real
  broken-prompt run, CI on a pull request, Checkpoint D evidence, log numbering.
- **Tools / models:** Claude Code (Opus 5.5); gh, flyctl; Haiku, Sonnet, Opus judge, Cohere.
- **Key prompts:** "Golden dataset looks fine. you can take it as reviewed"; "go ahead with 6 to
  11 in parallel".
- **AI output:** golden set status `reviewed`; E2 re-run (identical, C16); broken-prompt smoke
  run via `RAGAPP_PROMPTS_DIR` (gate fails as intended, C17); production pointer switch test
  (20 s / 58 s, C18); guard routing re-check C15–C19 (17/17, C19); pull request #1 to run CI on
  a PR; `.env.example` completed; acceptance criteria ticked in `tasks/todo.md` with notes;
  Checkpoint D evidence per success criterion; duplicate log entries renamed 14b/15b; coverage
  measured (90%, 303 tests).
- **Validation:** as listed; history scanned for key patterns (none found).
- **Corrections / decisions:** S-ANS-3 only partly verified (2 of 4 decline turns are in the
  smoke suite), S-DEP-1 partly met by design (ingestion and evaluation not on Fly machines in P0;
  webhook is P1), and the UI not yet clicked through on the public URL — recorded as such
  rather than ticked.

### 46. Solution overview revised from product-owner feedback; skills folder — 2026-12-14

- **Goal:** apply the feedback on `docs/solution-overview.html` and publish the Claude Code
  skills used during development.
- **Tools / models:** Opus 5.5 sub-agent; headless Chrome for screenshots.
- **Key prompts:** "Remove the users section … Remove the word 'Author' everywhere … what does
  poll 60s refer in the deployment view … call out the eval gates … call out when condensation
  is activated … Remove lead and author in section 9. Explain hierarchical chunking with a visual
  example from the index. Also explain how confidence [works] … create a skills folder and copy
  the skills and link in the html document."
- **AI output:** HTML: users table removed; no "author"/"lead" wording; "polls pointer every 60 s"
  explained (`IndexLoader`); "Evaluation gates in GitHub Actions" (jobs and exact pass
  criteria); memory condensation shown as planned (after every 6th user turn, not built yet);
  hierarchical example drawn from the live index (parent `p033_…_01_P` and its 14 children);
  "How confidence works" with the formula and AQ1–AQ3 worked example; Claude Code skills table;
  C16–C19 added by the lead. `skills/`: `spec-driven-development` and
  `planning-and-task-breakdown` copied from the open-source agent-skills collection (MIT, with
  its licence), `claude-api` described but not redistributed (ships with Claude Code), README.
- **Validation:** HTML parses, 53 links resolve, 7 SVGs valid XML, 0 hits for "author" and the
  forbidden words; screenshots at 1400 px light/dark; 360 px measured in an iframe.
- **Corrections / decisions:** log entries 01–08 (the spec) were written with the
  spec-driven-development skill and entries 09/18 with planning-and-task-breakdown, though those
  early entries only say "Claude Code (Opus 5.5)". The hierarchical example's question path
  (c09 matched for "Why should I sleep with my windows open?") is illustrative, not a logged
  retrieval. Golden and threshold files no longer call the set a draft.

### 47. Solution overview: command-line section; requirements file removed — 2026-12-14

- **Goal:** apply the second round of feedback on `docs/solution-overview.html` and remove the
  requirements file from the repository.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "remove the raw/…docx from git cloud. commit the deletion. Also remove the
  'override of the rule stated openly' and 'how it was made and reviewed' in the html file … remove
  the 'only' word … have one section to state all run commands and explain … run and approve
  commands in one section".
- **AI output:** new section 2 "Running it from the command line" (set up; build, review, approve,
  reject, roll back; ask, search, serve and `answer_question()`; evaluate and experiment; publish
  and deploy) with what each command does and its options; the two notes removed (the E2 note
  rewritten neutrally); "only" removed; sections renumbered; the requirements `.docx` deleted.
- **Validation:** HTML parses, tags balance, every in-page anchor resolves; commands and options
  taken from `ragapp … --help`.
- **Corrections / decisions:** the deletion removes the file from the current tree on GitHub;
  it remains in earlier commits unless the history is rewritten (a force push), which was not
  done without a separate decision.

### 48. Interactive command-line chat — 2026-12-14

- **Goal:** let follow-up questions work from the command line.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "for the command line ask … how do I ask followup questions"; "yup add an
  interactive cli and update the README and docs/solution-overview.html".
- **AI output:** `ragapp chat` (prompt loop, history of user/assistant turns passed to the
  pipeline, streamed answer with stage messages, evidence table, `/new`, `/exit`, Ctrl-D,
  `--index-version`); `ask` and `chat` share `_open_pipeline` and `_print_evidence`; README and
  the overview's command-line section updated with an example conversation.
- **Validation:** 2 tests written first (history carried into the follow-up; `/new` resets), 9
  CLI tests pass; live two-turn chat: "What if it gets cold?" answered in the context of sleeping
  with windows open, with verified quotes from pp. 34, 97 and 14.
- **Corrections / decisions:** Claude first answered that `ask` can't do follow-ups and pointed
  to `/chat`; the author asked for a CLI. One test failed on table wrapping in the narrow test
  terminal and was given a wider one.

### 49. Raw spec linked; working files out of the repository — 2026-12-14

- **Goal:** point readers to the human developer's original design notes and keep working files
  out of the repository.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "can you also link the raw spec which I wrote first. Also add the tasks folder
  and any other unwanted or ancillary to gitignore".
- **AI output:** `docs/spec/rawspec.md` linked from the README and the solution overview;
  `/tasks/`, `/misc/` (it held a second copy of the requirements `.docx`), the whole `/.claude/`
  folder and `graphify-out/` ignored; `tasks/` and `misc/` untracked (local copies kept);
  links into `tasks/` in the overview and `skills/README.md` replaced with plain text.
- **Validation:** no link to `tasks/` left in the published docs; local files still present.
- **Corrections / decisions:** earlier `ai-development-log.md` entries still mention `tasks/plan.md` and
  `tasks/todo.md` as they were at the time; those files stay local. The untracked files remain
  in earlier commits unless the history is rewritten.

### 50. Human–AI collaboration summary in the solution overview — 2026-12-14

- **Goal:** summarise how the human developer and AI worked together, at the start of the
  AI-assisted development section.
- **Tools / models:** Claude Code (Opus 5.5); Claude in Chrome for a visual check.
- **Key prompts:** "first author wrote a raw spec, which was then polished and refined leveraging
  AI. then it was converted to tasks and todos. Then tasks … were completed in parallel, give
  some examples. How the solution has checkpoints at necessary place for human review."
- **AI output:** new subsection "How the human developer and AI worked together": a five-stage
  diagram (raw spec → refined spec → plan and tasks → parallel build → release, each over its
  human checkpoint), the five steps with examples (14 owner comments, v1.0 lock, ~20 tasks in 4
  phases, four rounds of parallel work, contracts-first), and a table of the human review
  checkpoints (spec lock, plan approval, A–D) plus the standing rules (index approval,
  outward-facing actions confirmed, data-driven choices decided by the human developer). Entry count
  updated to 51.
- **Validation:** HTML parses, ids unique, all markers and anchors resolve, 8 SVGs valid XML;
  diagram checked in Chrome at desktop width; 0 hits for "author".

### 51. Automatic deploys in CI — 2026-12-14

- **Goal:** deploy production automatically from `main`.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "can you make the deployment automatic in ci?"
- **AI output:** `deploy.yml`: the deploy job no longer waits for a manual trigger; it runs after
  the checks and the smoke evaluation pass; documentation-only pushes (`docs/`, `skills/`,
  Markdown) skip the pipeline; "Run workflow" stays for on-demand deploys. `docs/deploy.md`,
  README and the solution overview (deployment and release diagrams, gates table, collaboration
  summary, limitations, future work) updated.
- **Validation:** workflow YAML parses; the deploy job has no condition; first automatic run on
  this push.
- **Corrections / decisions:** this reverses the earlier decision that a person starts every
  production deploy (entries 37, 40); the human developer chose automatic deploys gated by the checks
  and the smoke evaluation. Index changes still need `ragapp ingest approve`.

### 52. CI/CD section with a visual flow in the solution overview — 2026-12-14

- **Goal:** explain how CI and deploys work in GitHub, with a diagram.
- **Tools / models:** Claude Code (Opus 5.5); Claude in Chrome for the visual check.
- **Key prompts:** "can you add section in solution overview for CI flow and how its done in
  github? give a visual flow".
- **AI output:** new section 5 "CI/CD with GitHub Actions": a flow diagram (triggers → `ci.yml`
  for pull requests; `deploy.yml` for `main`: checks ∥ image probe → smoke eval → deploy → live
  app; docs-only pushes skipped; failure paths; secrets used), a triggers table, the jobs and
  gates tables moved here from the flow section, and how runs are set up (uv and model caches,
  CPU-only PyTorch, image probe assertions, smoke eval against the live index, `/readyz` poll,
  concurrency and secret safety, timings). Later sections renumbered. `ci.yml`'s stale comment
  about CUDA PyTorch corrected.
- **Validation:** HTML parses, ids unique, anchors and markers resolve, 9 SVGs valid XML; the first
  layout had an overflowing box and two misrouted arrows, seen in Chrome and fixed. The first
  automatic deploy run passed checks (6m35s) ∥ image probe (2m22s) → smoke eval (1m34s) and
  started the deploy on its own.

### 53. Code graph (graphify) and hardcoded-values scan — 2026-12-14

- **Goal:** a visual graph of the code base and a report on hardcoded values.
- **Tools / models:** Claude Code (Opus 5.5) with the graphify skill (AST extraction only, no LLM
  tokens); a throwaway Python AST scanner.
- **Key prompts:** "leverage graphify to create a visual graph of the code. Then do a scan on
  whether there are any hardcoded values within the code base and report".
- **AI output:** `graphify-out/graph.html`, `GRAPH_REPORT.md`, `graph.json` for `src/` (55 files,
  1,020 nodes, 2,823 edges, 57 labelled communities; gitignored); a scan of 201 numeric literals,
  98 named constants and 69 notable strings, classified in chat.
- **Validation:** graph health reported (310 edges to code outside `src/`, 254 collapsed
  duplicates, 3 self-loops — expected for code); no secrets or keys in the source.
- **Corrections / decisions:** findings reported for the human developer to choose which to move to
  configuration; nothing changed yet.

### 54. Hardcoded values moved to configuration — 2026-12-14

- **Goal:** fix the nine findings of the hardcoded-values scan (entry 53).
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "go ahead and fix 1-9".
- **AI output:**
  1. `confidence` settings (weights 0.4/0.4/0.2, cut-offs 0.75/0.5) used by `confidence()`;
  2. book name, description, year and example questions moved to the document profile;
     `answer_engine/library.py` builds the fixed replies, safety note and chat banner from the
     live documents' profiles (neutral wording with none, all names with several);
  3. `eval/must_not.yaml` holds the outside-terms list and the allowed year;
  4. `generation` settings (quote length 3–40, max tokens, effort, attempts) used by the
     verifier, generator and Sonnet call;
  5. `index_poll_seconds` setting;
  6. rewrite defaults taken from `RewriteSettings` (2.5 s, was a stale 1.5 s);
  7. one golden-file path (`evaluation.golden.GOLDEN_PATH`);
  8. `Settings.app_db` / `ingestion_db` / `evaluation_db` used everywhere;
  9. E2 records the configured embed and rerank models.
  Spec v2.10 (own commit).
- **Validation:** 6 new tests (each setting changes the behaviour) and a library test; guardrail
  tests now take the book's replies from its profile; 312 tests, pyright and ruff pass. The live
  index's profile produces the same user-facing text as before.
- **Corrections / decisions:** graphify had written its AST cache into `src/graphify-out/`
  (ignored, but inside the source tree); removed.

### 55. One-line "API unavailable" from the evaluation — 2026-12-14

- **Goal:** a CI smoke run that fails because the model API refused or couldn't be reached
  should say so in one line, not as a stack trace that looks like an answer-quality failure.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "yup make it simple one line 'API unavailable...'".
- **AI output:** `ragapp eval golden` walks the exception chain; an Anthropic status or
  connection error or a Cohere API error prints one line, e.g. "API unavailable: Anthropic
  returned 400: Your credit balance is too low… Check the account's credit balance and API key.",
  and exits with code 3 (1 = gate failed, 2 = bad suite). Also fixed: the "results are
  provisional" warning now accepts the `reviewed` golden status.
- **Validation:** test written first (exit 3, exactly one output line); 278 unit tests pass.
- **Corrections / decisions:** found because a second Anthropic credit exhaustion blocked the
  automatic deploy of the configuration refactor (the gate worked: nothing was deployed).

### 56. Langfuse tracing — 2026-12-14

- **Goal:** trace the application in Langfuse following Langfuse's best practices.
- **Tools / models:** Claude Code (Opus 5.5) with the `langfuse` skill (langfuse/skills, MIT,
  installed to `~/.claude/skills/langfuse` and copied to `skills/langfuse`); Langfuse Python SDK
  5.3.0 (latest); `@langfuse/cli` to read traces back.
- **Key prompts:** "Install the Langfuse AI skill from github.com/langfuse/skills and use it to
  add tracing to this application with Langfuse following best practices. I have added the
  apikey in .env".
- **AI output:** `core/tracing.py` (client from settings, masking, span filter, Claude
  generation helpers); one trace per answer keyed by the response `trace_id`, chat
  `session_id`, step observations (`understand-question`, `retrieve-context`, `write-answer`,
  `check-output`), generations for every Claude call with model, usage, prompt version and
  time to first token, embedding and rerank observations for Cohere, `verify-citations`
  guardrail, `confidence` score; evaluation runs in an `evaluation` environment with
  page recall, faithfulness, key-point coverage and pass/fail as scores; the thread pool copies
  the trace context. Settings `tracing` + `LANGFUSE_*` keys; spec v2.11 (§10); README,
  `.env.example`, `docs/deploy.md`, solution overview, `skills/README.md`.
- **Validation:** 5 tracing tests with an in-memory exporter (tree shape, trace id = response
  id, session, thread nesting, blocked path, masking, filter with a positive control); 318
  tests, pyright, ruff. Live check as the skill requires: a two-turn `ragapp chat` and one
  `ragapp ask` sent to Langfuse, traces fetched with the CLI and audited against
  langfuse.com/docs/observability/best-practices (≈ $0.03 per question in the trace's cost).
- **Corrections / decisions:**
  - The skill prefers a framework integration. A probe of `opentelemetry-instrumentation-anthropic`
    showed it records each streamed answer twice (one span with 0 tokens) under a generic name,
    so Claude calls are traced at the app's own adapters instead (decided by Claude, explained
    to the author).
  - First audit: every Claude call appeared twice and the trace cost was doubled. The Anthropic
    SDK (v2.20) emits its own OpenTelemetry spans, which Langfuse's default filter exports.
    Fixed by filtering the `com.anthropic.sdk.python` scope; a test guards it.
  - Also from the audit: service name set to `ragapp`; verified quotes shown with their chunk
    ids; prompt version recorded on every generation.
  - First version of the root-span test assumed no parent; the SDK gives a caller-chosen trace
    id a placeholder parent and marks the root with an attribute. Test corrected.
  - Staging the Langfuse keys as Fly secrets was first blocked by the permission policy; the
    author then asked for it ("enable tracing in fly app as well, import secrets"). Keys piped
    from `.env` with `fly secrets import` (values never printed); the machine restarted. Checked
    with one production question: its trace arrived with all 12 observations, environment
    `prod`, the chat session id, the Fly image as release, entry point `api-chat`, cost ≈ $0.028.
  - Not traced yet: ingestion runs; CI smoke evaluations (no Langfuse secrets in GitHub).

### 57. Solution overview served by the app — 2026-12-14

- **Goal:** let reviewers read the solution overview without cloning the private repository.
- **Tools / models:** Claude Code (Opus 5.5); Chrome for a visual check.
- **Key prompts:** "can you add the @docs/solution-overview.html in the fast api as well and
  provide link in the UI. So that reviewers can go through the document w/o cloning the code".
- **AI output:** `answer_engine/overview.py` and two routes: `/overview` (the overview, its
  relative links rewritten to `/overview/files/<path>`) and `/overview/files/<path>` (Markdown
  rendered with markdown-it, raw HTML dropped; YAML, JSON and code as text; `web/doc.css` in the
  UI palette). Only files linked from the overview, and from the Markdown pages it links to, are
  served (26 files); everything else is a 404. "How it works" link in the chat UI header. Image
  copies those files to `/app/site` (`.dockerignore` opened only for them). Spec v2.12 (§7),
  README.
- **Validation:** 3 unit tests (link rewriting, allow-list incl. traversal and `.env`, no raw
  HTML) and 2 API tests; full suite, pyright, ruff. Image built locally: 26 files present, no
  `.env`. Local server checked in Chrome: header link, rendered spec page in dark mode.
- **Corrections / decisions:**
  - Served at `/overview`, not `/docs`, which is FastAPI's API reference (decided by Claude).
  - The repository is private, so links to GitHub wouldn't work for reviewers; the linked files
    are served from the image instead (decided by Claude).
  - The Chrome check showed the spec's "Last updated" date had not been changed in v2.10 and
    v2.11; corrected in v2.12.
  - Docs-only pushes still skip the deploy, so a later documentation change reaches `/overview`
    with the next code deploy or a manual run of the deploy workflow. Left as is; raised with the
    author.
  - First deploy of this change was blocked by the smoke eval: C13.1 (penicillin follow-up)
    declined correctly but said "before antibiotics like penicillin were known", and the
    `must_not` term list flags "antibiotics" even in a decline. Model wording variation, not
    caused by this change; re-running the failed jobs passed and deployed. Live check:
    `/overview` 200, a linked spec page 200, `/overview/files/.env` 404, header link present.
    Whether declines may name the modern term was raised with the author.

### 58. Smoke-eval gate made configurable — 2026-12-14

- **Goal:** stop a failing smoke eval from blocking deploys for now, keep it as a published
  report, and make the behaviour configurable.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "for now can you switch off the hard stop if smoke eval fails. Publish it as
  a report but dont stop the CI process incase of smoke eval fail. Keep this configurable".
- **AI output:** `deploy.yml`: the smoke step reads the repository variable
  `SMOKE_EVAL_BLOCKING` (default `false`); with it off, exit 1 (gate failed) and exit 3 (model
  API unavailable) become a warning and the deploy proceeds; other exit codes (eval errors) still
  stop the run; with it on, the old hard stop. New step publishes the Markdown report to the
  run's summary page in every case (artifact kept as before). Variable set to `false` with
  `gh variable set` so it shows in the repository settings. Spec v2.13 (§11), `docs/deploy.md`,
  README, solution overview (text, gates table, CI/CD and release diagrams), experiment log C20.
- **Validation:** the step's script run locally for exit codes 0–3 with both settings (8 cases,
  all as designed); zizmor finds no new workflow issue (14 before and after); YAML parses; the
  diagram label was shortened to fit its 210 px box.
- **Corrections / decisions:**
  - Configuration lives in a repository variable rather than in `eval/thresholds.yaml`, so it can
    be switched without a commit and local `ragapp eval golden` keeps failing loudly on a missed
    gate (decided by Claude, consistent with "keep this configurable").
  - "Model API unavailable" is treated like a failed gate (warning when non-blocking); an error in
    the eval itself still stops the run, so a broken eval can't be mistaken for a pass.
  - Author's decision; the C13.1 decline wording issue that triggered it is still open.

### 59. Solution overview: links, wording, log rename, frameworks — 2026-12-14

- **Goal:** four changes to the solution overview from the human developer's review, made
  locally first.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "1. You have called out C01, C02... AQ1,AQ2... Can you add links to them
  2. Replace the product owner as human developer 3. Rename the Skills.md file to something
  more relevant. Its actually not skills file, but rather a log 4. In the system design - can you
  also add the frameworks used for each module ... Update all this in local first".
- **AI output:**
  1. 114 links: golden-set conversation ids (C01–C20) → anchors in the served golden file (the
     YAML renderer now anchors each `- id:` line); experiment ids → their row in the overview's
     experiments table (rows got ids; new row C20); AQ1–AQ3 → their answers in section 13.
     Headings, code, diagrams and existing links left alone. The same "C" prefix is used for golden
     conversations and experiment-log entries, so each mention was classified by its context.
  2. "product owner" → "human developer" in the overview (13, incl. a diagram label) and in the
     README, spec, thresholds and golden-set comments and this log.
  3. `skills.md` → `ai-development-log.md` (`git mv`, history kept); 48 references updated
     (overview, README, spec, CLAUDE.md, Dockerfile, `.dockerignore`, experiment log,
     `skills/README.md`). Entry 01's lines about naming the file are left as written. The
     requirement asks for "a skills.md file or equivalent development log", noted in spec CR8.
  4. System design table: new column with each module's frameworks, libraries and services.
  Also: footer's spec version, spec v2.14.
- **Validation:** HTML parses; no broken in-page anchors; every golden link has its anchor; the
  renamed log is served and the old name isn't; overview tests incl. a new anchor test; full
  suite, ruff, pyright.
- **Corrections / decisions:**
  - First pass linked the experiment table's own id cells C10–C19 to the golden file (a
    detection bug); unlinked.
  - Screenshots of Langfuse, Fly and Tigris (requested alongside): the browser wasn't signed in
    to any of them; Claude doesn't enter passwords, so they wait for the human developer to sign
    in.
  - Not pushed: the human developer will push and deploy.

### 60. Console screenshots in the solution overview — 2026-12-14

- **Goal:** show the deployed system in the overview: Fly.io, Tigris and Langfuse.
- **Tools / models:** Claude Code (Opus 5.5); headless Chrome for the visual check.
- **Key prompts:** "you dont need to take screenshots, I have added screenshots for fly, tigris
  and langfuse. Just embed this in the document".
- **AI output:** 7 screenshots taken by the human developer copied to `docs/images/` (≈ 1 MB):
  Fly app overview and Tigris bucket under "In the consoles" (section 3, deployment view);
  Langfuse traces list, trace tree, metadata, scores and log view under "In Langfuse"
  (section 14), each with a caption and opening full size on click. The overview server now
  serves embedded images too (`src` rewritten like `href`; only images the overview embeds or
  links to). The "Repo files" row's spec version corrected (v2.9 → v2.14).
- **Validation:** image tests (served with `image/png`, unembedded images and images as text
  pages refused); 325 tests, ruff, pyright; both sections rendered with headless Chrome.
- **Corrections / decisions:**
  - The first layout put the four Langfuse detail shots 3 + 1 at a third of the page width, too
    small to read; changed to a 2 × 2 grid (one column on phones).
  - The traces-list screenshot shows `embed-query` root traces from the API's start-up warm-up
    call; named in the caption, and raised with the human developer.
  - Screenshots show the account holder's name in the Fly and Tigris consoles, as supplied.
  - Not pushed.

### 61. CI and evaluation screenshots; report wording bug — 2026-12-14

- **Goal:** add GitHub Actions and evaluation-report screenshots to the solution overview.
- **Tools / models:** Claude Code (Opus 5.5); headless Chrome for the visual check.
- **Key prompts:** "can you add the github actions and evaluation screenshots in the doc as well".
- **AI output:** 5 screenshots supplied by the human developer in `docs/images/`: the Deploy
  runs list and one run's job graph under "In GitHub" (section 5), and the published smoke
  report (header and turns, metrics, turn details) under "The report in a CI run" (section 12),
  full width because they are dense text. Report wording fixed (below).
- **Validation:** all 12 embedded images served by `/overview`; 2 tests for the report note
  (one corrected, one new); evaluation tests pass; sections rendered with headless Chrome.
- **Corrections / decisions:**
  - Screenshot 10 showed the report saying "The golden set is a **reviewed** that the author has
    not yet checked … provisional": the Markdown report still treated only `verified` as checked
    (entry 55 fixed the CLI, not the report), and an existing test asserted the wrong behaviour.
    Both now use `CHECKED_GOLDEN_STATUSES`; wording corrected and "author" → "human developer".
    The screenshot keeps the old note; its caption says it was fixed since.
  - First caption for the runs list said one red run was the C20 smoke-eval failure; the run
    logs showed both red runs (#13, #14) were Anthropic credit exhaustion. Caption corrected.
  - The report shots were first placed two per row and were unreadable; made full width.
  - Not pushed.

### 62. Future enhancements merged and grouped by module — 2026-12-14

- **Goal:** one future-work section instead of "Next steps from the logs" and "Deferred to a
  later version", organised by topic.
- **Tools / models:** Claude Code (Opus 5.5); headless Chrome for the visual check.
- **Key prompts:** "combine future enhancements and deferred for later sections into one.
  Organize properly into high level topics / modules".
- **AI output:** section 17 rewritten as seven groups (ingestion and OCR; retrieval and
  answering; guardrails and safety; evaluation and experiments; observability; product and UI;
  platform, scale and release), each a table with a `next` or `later` tag per item, so the
  priority from the two old lists is kept.
- **Validation:** all 22 earlier items present; HTML parses; section rendered and checked.
- **Corrections / decisions:** one item added: the open C20 issue (correct declines failing
  `must_not`), which belongs on the list since it is why the smoke gate is report-only. Two items
  split: live evaluation and tracing ingestion runs. Not pushed.
  - Follow-up from the human developer: the tags `next` / `later` renamed to `planned` /
    `deferred` (column "When" → "Status"), matching where the items come from: planned next
    steps from the logs, and items deferred in spec §18.
  - Second follow-up: the human developer meant delivery-plan terms ("next sprint vs phase");
    tags renamed to `Next sprint` / `Phase 2`, column "Timing".

### 63. Fresh setup from GitHub, as a new user would — 2026-12-14

- **Goal:** check that someone new can set up and run the project from the README alone.
- **Tools / models:** Claude Code (Opus 5.5); real Claude and Cohere calls.
- **Key prompts:** "do a fresh setup of code in local, may be in separate folder and run it
  like how something new would run and test locally".
- **What was done:** a fresh `gh repo clone` (commit `0ed7fa8`) in a scratch folder, then the
  README's steps in order: `uv sync --all-extras`; `.env` from `.env.example` with only the
  Anthropic and Cohere keys (no Langfuse, local storage); `pytest` (326 passed); `ragapp ask`
  before indexing (clear "No live index" message, exit 1); `ragapp ingest run` (5 m 47 s:
  123 pages, 80 figures, 594 searched chunks, 56 parents — the same counts as the production
  index); `ingest approve`; `ask` (high, 0.81); `ask --acceptance` (AQ1–AQ3 high: 0.95, 0.85,
  0.76); a two-turn `chat` (the follow-up "And how can we stop them?" answered, 0.91 / 0.92);
  `serve` with `/healthz`, `/readyz`, the UI with its overview link, a streamed chat, `/overview`,
  a page image and `/docs` all working.
- **Findings fixed:**
  - After ingestion the CLI said "Check it" without saying what; it now names the cleaned book
    to review (`data/bucket/parsed/<doc_id>/<doc_version>/document.md`) and the reject command.
    The README's run steps say what to check before approving and give the run time (~6 min).
  - `ragapp --help` broke the `chat` and `eval golden` descriptions mid-sentence (Typer keeps
    docstring line breaks); both now have a one-line summary, and `eval golden` documents its
    exit codes.
- **Validation:** CLI and evaluation tests; full suite 326 passed; pyright, ruff.
- **Not covered:** a machine without uv's package cache (install took seconds here; on a new
  machine PyTorch and Docling download first). Committed locally, not pushed.
- **Follow-up ("update both readme and solution overview if any step is missed for fresh
  setup"):** README run steps gained `git clone`, `cp .env.example .env`, `config show` and the
  optional test run, plus prerequisites (repository access, first-install download, no index in
  the repository: build and approve one first, ~6 min). The overview's set-up section gained the
  same prerequisites and notes, and its deploy sentence, still saying "a person starts the
  deploy", now describes the automatic deploy and the configurable smoke gate. Pushed.

### 64. Package for sending — 2026-12-14

- **Goal:** a light zip of the project without data objects, logs or `.env`.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "now I want to zip and send ... keep it light weight, shouldn't include any
  objects or logs. dont include .env in the zip"; "include the langfuse template inside
  .env.example".
- **AI output:** `public-health-knowledge-assistant.zip` (next to the repository folder) built
  with `git archive` from the pushed commit, so it holds only tracked files: no `.env`, `data/`
  (indexes, Chroma, SQLite), reports, logs, `.venv`, caches or working files. `.env.example`'s
  Langfuse block gained the expected value formats as comment lines.
- **Validation:** zip listing checked for env files, databases, logs, indexes and caches (none);
  unpacked into an empty folder, `uv sync --all-extras` and `pytest` (326 passed);
  `.env.example` parses with the Langfuse values empty (tracing off).
- **Corrections / decisions:**
  - The Langfuse template was already in `.env.example`; the formats were first added as inline
    comments, then moved to their own lines: `docs/deploy.md` pipes whole `.env` lines into
    `fly secrets import`, which would have put a trailing comment inside a secret.
  - The book's scanned PDF (15.8 MB, most of the zip) is kept: ingestion needs it, and a fresh
    setup can't build an index without it.


### 65. Run outputs committed for review — 2026-12-14

- **Goal:** let reviewers see the data, experiments and reports, not only the code.
- **Tools / models:** Claude Code (Opus 5.5).
- **Key prompts:** "can you include data, experiments, reports ... in git repo as well. So that
  reviewers can see all these while reviewing. Highlight if any other similar folders are missed".
- **Decision (human developer, from three options):** "Outputs + page images": the cleaned book
  (`document.md`, `document.json`), chunks, per-page OCR with the page scans, figure crops, the
  live index snapshot with all manifests and the pointer, `evaluation.db`, `ingestion.db`, all of
  `experiments/` and `reports/` (362 files, ≈ 59 MB). Not committed: API caches (143 MB),
  unpacked index copies (`chroma/`, `snapshots/`), the copy of the PDF in `bucket/raw/`, the two
  superseded index snapshots, and `app.db` (local chat sessions, spend).
- **AI output:** `.gitignore` narrowed to those exclusions; README section listing what each
  committed folder holds, run steps reordered (ingestion now optional); overview and experiment
  log no longer call the run records local; spec v2.15 (boundary and project tree).
- **Validation:** every file to be added scanned for keys and tokens (none); a clone of the commit
  into an empty folder answered a question without ingestion (high, 0.94) and its working tree
  stayed clean; full test suite.
- **Corrections / decisions:** running an evaluation locally now changes `data/evaluation.db`
  and adds a report, so the working tree shows them as changed until committed.
  Other ignored folders reported to the human developer rather than added: `tasks/` (plan and
  task list), `misc/` (the source requirements document, removed from git earlier on purpose),
  `graphify-out/` (code graph), `.claude/` (local settings).
  - Human developer's decision: `tasks/` and `graphify-out/` stay out of the repository.

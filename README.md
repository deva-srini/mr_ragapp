# Public Health Knowledge Assistant

A question-answering assistant for the 1910 school book *Principles of Public Health*
(Thomas D. Tuttle). Readers ask questions in plain English. Each answer is written only from the
book, with word-for-word quotes and the PDF page each quote comes from.

- **Live app:** https://ragapp-api.fly.dev (chat UI; API under `/api/v1`, OpenAPI at `/docs`)
- **Solution overview (start here):** [`docs/solution-overview.html`](docs/solution-overview.html) —
  system design, flow diagrams, techniques, experiments, evaluation and future work. Also
  readable without the repository at https://ragapp-api.fly.dev/overview ("How it works" in
  the chat UI), with its links to the spec, README and other project files working there too
- **Original design notes:** [`docs/spec/rawspec.md`](docs/spec/rawspec.md) — the human developer's
  first write-up of the approach, from which the spec was developed
- **Design:** [`docs/spec/SPEC.md`](docs/spec/SPEC.md) (spec, versioned) ·
  [`docs/architecture.md`](docs/architecture.md) / [`.html`](docs/architecture.html) (diagrams)
- **Data-driven decisions:** [`docs/experiments/README.md`](docs/experiments/README.md)
  (experiment log)
- **How it was built with AI assistance:** [`ai-development-log.md`](ai-development-log.md)
- **Answers to the acceptance questions:**
  [`outputs/acceptance_answers.json`](outputs/acceptance_answers.json)

## How it works

```
PDF (123 scanned pages)
 └─ ingestion (offline, one Prefect workflow per document)
     OCR (Docling + RapidOCR) → cleaning and structure → figures (Sonnet descriptions)
     → hierarchical chunks → Cohere embeddings → local Chroma index → snapshot
     → human review → approve → live
 └─ answer engine (FastAPI, per question)
     [1] input guardrail (rules + Haiku) ∥ [2] query rewrite (Haiku)
     → [3] hybrid search (vectors + BM25) → Cohere rerank → parent sections
     → [4] Sonnet answer, streamed, every quote verified against the book
     → [5] output guardrail (code + Haiku) → answer + evidence + confidence
```

### OCR and pre-processing

The PDF has no text layer: every page is a single scanned image of a browser print-out of the
book's web edition. Ingestion runs Docling's layout model with RapidOCR on the full page, then
cleans the text. The rules below are written in a per-document profile
(`config/documents/principles_of_public_health.yaml`), not in code, so another book needs a
profile rather than a rewrite (spec §5.0):

- **Page clutter:** drops the browser header and footer on every page (date, title, URL, page
  counter).
- **Printed page labels:** reads labels like `[57]` and removes them from the text, correcting
  OCR misreads from the expected sequence.
- **Side-notes:** keeps the margin notes apart from the body text and attaches each one to the
  paragraph beside it. Boxed side-notes that the layout model mistakes for pictures are OCR'd as
  text.
- **Paragraph repair:** rejoins paragraphs broken by page turns or figures, and rejoins words
  hyphenated across lines. It restores lost hyphens ("coldair" → "cold-air") and splits words
  OCR ran together, using the book's own vocabulary.
- **Structure:** builds the parts, the 33 chapters and the appendix, checking chapter titles
  against the contents page. The contents, index and end-of-chapter questions are kept but not
  searched.
- **Figures:** pairs each captioned figure with its picture and links it to the paragraph that
  mentions it. Claude Sonnet writes a short description of each figure, which helps search.
  Descriptions are labelled as not being the book's words and can never be quoted.

The cleaned book is saved as `document.json` (blocks with pages, headings and side-notes) and
`document.md` (for human review). OCR findings: [`docs/experiments/spike-ocr.md`](docs/experiments/spike-ocr.md).

### Chunking and embeddings

The book is split into **small-to-big (hierarchical) chunks**:
- **Children** (~150 tokens: a paragraph or a few sentences) are embedded and searched.
- **Parents** (whole sections, up to 1,500 tokens) are what the answer model reads.
- Each captioned figure also has its own chunk.

Embeddings use Cohere `embed-v4.0`. The index is a local, embedded Chroma database, one per
document. It is built offline, packed as a versioned snapshot, and goes live only after a person
approves it (`ragapp ingest approve`).

This configuration was chosen by experiment E2, which compared 6 chunking strategies, 6 search
types and 2 pool sizes (72 configurations) against 106 evidence quotes from the golden question
set:

| Configuration | Evidence found in the model's context (quote recall@8) | Tokens to the model |
|---|---|---|
| **Hierarchical + hybrid 0.7 (live)** | **0.955** | 4,316 |
| Section chunks + vector search | 0.915 | 3,689 |
| Section chunks + keyword search only | 0.867 | 3,771 |
| One chunk per paragraph + vector search | 0.854 | 1,821 |

With 57 questions, the gain over section chunks is within statistical noise. The pre-registered
rule would have kept the simpler setup; the author chose the configuration with the highest
measured recall. The full write-up is in [E2](docs/experiments/E2-chunking-and-search.md).

### Retrieval and prompt

1. **Guard and rewrite.** The input guardrail (fixed rules, then a Haiku classifier) and the
   query rewrite (Haiku) run at the same time.
   - The guardrail blocks prompt injection and toxic messages. It redirects off-topic and
     non-English messages, and answers greetings with a short help reply.
   - The rewrite turns follow-ups into standalone questions and splits multi-part questions into
     sub-queries.
2. **Hybrid search.** For each query, the children are searched by vector similarity and by
   BM25 keywords, combined as 0.7 × vector + 0.3 × keyword. The best 20 candidates go to Cohere
   `rerank-v3.5`. The top 8 are swapped for their parent sections.
3. **Grounded answer.** Claude Sonnet answers from those excerpts only (`prompts/answer.v1.md`),
   with a typed output: answer, citations (chunk id + exact quote), answerable flag and
   uncertainty.
   - Every quote is checked in code against the book's printed words: paragraphs, side-notes and
     captions.
   - Citations that don't match are dropped. If none are left, Sonnet gets one retry with the
     failures explained, then the answer falls back to "I couldn't find a well-supported answer".
   - Questions the book doesn't cover are declined.
   - Where the 1910 advice differs from modern practice, the answer says what the book says and
     adds one neutral note.
4. **Streaming.** The answer text streams to the chat as it is written. The final, verified
   answer replaces it.
5. **Output guardrail.** Code checks for prompt leaks and over-long answers, and Haiku checks for
   toxic content or advice that would be harmful today. A safety note is added, or the answer is
   replaced.

Responses follow the required core format and add extra fields:

```json
{"question": "…", "answer": "…",
 "supporting_chunks": [{"chunk_id": "p008_constant-danger-of-illness_01_P", "page": 8,
                        "printed_page": "2", "quote": "…", "relevance": 0.85}],
 "answerable": true, "confidence": {"score": 0.9, "label": "high", "explanation": "…"},
 "uncertainty": null, "blocked_reason": null, "trace_id": "…"}
```

## Running it

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), access to this repository (it is
private), and API keys for Anthropic and Cohere. Langfuse keys are optional (tracing). The
reviewed live index is in the repository (`data/`), so questions can be answered right after
setup; rebuilding it yourself takes about 6 minutes.

```bash
git clone https://github.com/deva-srini/mr_ragapp.git && cd mr_ragapp
uv sync --all-extras                                    # `ingest` extra: Docling, PyTorch (CPU); first install downloads them (a few minutes)
cp .env.example .env                                    # fill in ANTHROPIC_API_KEY and COHERE_API_KEY (LANGFUSE_* optional)
uv run ragapp config show                               # resolved settings, secrets masked
uv run pytest -q                                        # optional: tests, no paid APIs
uv run ragapp ask "How does the book describe the importance of pure air?"   # one question
uv run ragapp ask --acceptance                          # AQ1–AQ3
uv run ragapp chat                                      # interactive, with follow-up questions
uv run ragapp serve                                     # chat UI at http://127.0.0.1:8000

# optional: rebuild the index from the PDF instead of using the one in data/
uv run ragapp ingest run principles_of_public_health    # OCR → index (~6 min); waits for review
uv run ragapp ingest approve <run_id>                   # make it the live index
```

Before approving, review the run summary the command prints (pages, chapters, figures, chunks)
and the cleaned book it names, `data/bucket/parsed/<doc_id>/<doc_version>/document.md`: headings,
side-notes and page markers should read like the book. `ragapp ingest runs` lists runs and
`ragapp ingest reject <run_id> --reason "..."` discards one.

Run outputs kept in the repository for review:

| Folder | What it holds |
|---|---|
| `data/bucket/parsed/<doc_id>/<doc_version>/` | the cleaned book (`document.md`, `document.json`), its chunks, per-page OCR (`pages/*.json`) with the page scans, and the figure crops |
| `data/bucket/indexes/`, `data/bucket/state/active/` | the live index snapshot with its manifest (and the manifests of earlier versions), and the pointer that makes it live |
| `data/evaluation.db`, `data/ingestion.db` | every evaluation run (turns, checks, judge verdicts, full responses) and every ingestion run (stage metrics, review outcome) |
| `experiments/` | `experiments.db` and `runs.jsonl` (every experiment arm with its config and scores), `e2_decision.json` |
| `reports/eval/` | Markdown reports of the evaluation runs made locally (CI runs publish theirs on the run's summary page) |

API caches, unpacked index copies and local chat sessions are not committed.

`ragapp chat` keeps the conversation: each follow-up ("What if it gets cold?") is rewritten into a
standalone question from the last exchanges before searching, just like the chat UI. The answer
streams as it is written, followed by its verified quotes, pages and confidence. Type `/new` to
start over and `/exit` (or Ctrl-D) to quit. Follow-ups also work over HTTP with `POST /api/v1/chat`
and the returned `session_id`.

From Python:

```python
from answer_engine import answer_question
answer_question("What are the main ways to fight disease germs according to the book?").model_dump()
```

Quality and experiments:

```bash
uv run pytest -q                                         # unit + integration tests, no paid APIs
uv run ragapp eval golden --suite smoke                  # smoke eval: code checks + Opus judge
uv run ragapp exp run E2 && uv run ragapp exp compare E2 # chunking × search experiment
```

Tracing: with `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` set, every
answer is a Langfuse trace (id = the response's `trace_id`), grouped by chat session, with one
observation per step (guardrails, rewrite, retrieval, each answer attempt, citation check) and
token cost per model call; evaluation runs go to a separate `evaluation` environment with their
scores attached. Without the keys tracing is off. Details: spec §10.

Deployment (Fly.io app + Tigris bucket; GitHub Actions deploys automatically once the checks pass,
with the smoke evaluation's report published on each run and blocking only when the repository
variable `SMOKE_EVAL_BLOCKING` is `true`): [`docs/deploy.md`](docs/deploy.md).

## Assumptions

- **English only.** Users chat in English and can't upload documents. The knowledge base is
  this one book, but ingestion is generic: a new document needs a profile, and gets its own
  workflow and index.
- **Small scale.** Built for about 10 concurrent users on one API machine. Usage is limited to
  20 questions a minute and 200 a day per IP, with a USD 5 daily spend cap.
- **Public domain.** The book is public domain, so page images and text can be stored in cloud
  services.
- **Citations use the PDF page** (1–123), which readers can open. The printed page label is
  shown when it is known.
- **Spend-cap prices** are configured list prices (`limits.prices`), not values read from a
  billing API.

## Limitations and known failure cases

- **Speed.** The first answer text appears after about 3.6 s (median), but the complete,
  verified answer takes about 10 s (experiment log C10).
- **Multi-part reasoning (AQ3).** The smoke evaluation's judge scores AQ3 below threshold. The
  answer draws on only part of the evidence and adds its own "together" inference. The
  evidence passage on page 54 ("three principal ways") is retrieved but not ranked into the top
  8. Reranking against each sub-question did not change this (experiment log C13). AQ3 is
  kept as a known limitation: its judge scores (faithfulness 0.80–0.92 across runs, key points
  0.67) are reported in every evaluation but don't gate releases; its code checks still do
  (experiment log C14, C15).
- **OCR misreads.** A missed `[3]` label gives some page-8 text printed page 2 instead of 3. The
  PDF page in citations is unaffected. Accuracy against the book's web text (experiment E1) has
  not been measured yet.
- **Figure linking.** A figure not named in the text is linked to the nearest paragraph, which
  isn't always the best match.
- **Draft golden set.** The golden questions and evidence were drafted with AI assistance and
  are awaiting the author's verification. Evaluation results, and the E2 choice, are
  provisional until then.
- **Interim confidence score.** The score is a simple rule (rerank relevance, verified-quote
  share, first-try success), not yet calibrated (experiment E3).
- **Judge disagreements.** The smoke judge marks explanations of old terms ("consumption" =
  tuberculosis) as unsupported when the excerpt doesn't define them.
- **Not built yet:** end-to-end tracing (Langfuse), incremental page-level re-ingestion with a
  change report, the reflection loop and memory condensation. These are P1 items (spec §20).

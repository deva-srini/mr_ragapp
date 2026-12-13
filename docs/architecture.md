# Architecture — Public Health Knowledge Assistant

> **Superseded for the current design.** This page shows the first-version architecture (section
> chunks, vector search, one active index). The live design (per-document workflows and indexes,
> hierarchical chunks with hybrid search, streamed answers) is described with up-to-date diagrams in
> [`solution-overview.html`](solution-overview.html).

A visual version of this page: [`architecture.html`](architecture.html) (open it in a browser).
Design details and the reasons behind each choice are in the spec, [`docs/spec/SPEC.md`](spec/SPEC.md);
this page shows how the parts fit together and links back to the spec rather than repeating it.

Status: describes the first release (P0). Parts planned for later are marked *(P1)*.

## 1. System context

The assistant answers questions about *Principles of Public Health* (1910), a 123-page scanned
book. Every answer is grounded in the book and cites the pages it came from.

```mermaid
flowchart LR
    reader([Reader in a browser])
    subgraph fly["Fly.io app ragapp-api (Frankfurt)"]
        ui[Chat UI<br/>static HTML/JS]
        api[FastAPI<br/>/api/v1]
        engine[Answer engine]
        index[(Local Chroma index<br/>read-only snapshot)]
        ui --> api --> engine --> index
    end
    anthropic[Anthropic<br/>Haiku: guardrails, rewrite<br/>Sonnet: answers]
    cohere[Cohere<br/>embed-v4.0, rerank-v3.5]
    tigris[(Tigris object storage<br/>PDF, parsed pages,<br/>index snapshots)]
    ingest[Ingestion job<br/>Docling + RapidOCR<br/>developer machine in P0]

    reader -->|HTTPS| ui
    engine --> anthropic
    engine --> cohere
    tigris -->|approved snapshot| index
    ingest -->|parsed pages, snapshot| tigris
    ingest -.->|metadata, figure text, embeddings| anthropic & cohere
```

Spec: §1 objective, §3 tech stack, §11 deployment.

## 2. Modules

Five Python packages under `src/`, plus the static UI in `web/`. Arrows point from a module to
what it depends on. Every module uses `core`.

```mermaid
flowchart TB
    chat_ui["chat_ui (web/)<br/>sessions sidebar, evidence panel"]
    evaluation["evaluation<br/>golden set, checks, judge"]
    experiments["experiments<br/>runs, metrics, compare"]
    answer_engine["answer_engine<br/>guardrails, rewrite, retrieve,<br/>generate, API"]
    ingestion["ingestion<br/>OCR, clean, figures, chunk,<br/>embed, index, review"]
    core["core<br/>config, storage (object store, SQLite, Chroma),<br/>metrics, models, CLI"]

    chat_ui -->|"HTTP /api/v1"| answer_engine
    evaluation -->|"answer_question()"| answer_engine
    experiments --> evaluation
    experiments --> ingestion
    ingestion -.->|"chunk schema +<br/>active_index.json"| answer_engine
    answer_engine --> core
    ingestion --> core
    evaluation --> core
```

| Contract | Owner | Used by | Spec |
|---|---|---|---|
| Chunk schema (ids, pages, headings, metadata) | `ingestion` | `answer_engine`, `evaluation` | §5.6 |
| `state/active_index.json` + index snapshots | `ingestion` | `answer_engine` | §5.7 |
| HTTP API `/api/v1` and `answer_question()` | `answer_engine` | `chat_ui`, `evaluation` | §6.9 |
| Evaluator functions returning metric dicts | `evaluation` | `experiments` | §8–§9 |

## 3. Ingestion flow

A batch job (Prefect flow). Every change to the knowledge base stops for human review before it
goes live.

```mermaid
flowchart LR
    pdf[/PDF/] --> pages[Page images<br/>1 JPEG per page] --> ocr[OCR<br/>Docling layout + RapidOCR]
    ocr --> clean[Clean and structure<br/>headers, side-notes,<br/>page markers, headings]
    clean --> figs[Figures<br/>crop, caption, link,<br/>Sonnet description]
    figs --> chunk[Chunk<br/>section strategy] --> meta[Metadata<br/>Sonnet] --> embed[Embed<br/>Cohere]
    embed --> build[Build index version<br/>+ snapshot]
    build --> review{Human review}
    review -->|approve| activate[Activate<br/>active_index.json]
    review -->|reject| drop[Discard snapshot]
```

Change detection for later updates (page diff, then block diff) and the HTML change report are
*(P1)*. Spec: §5.

## 4. Question flow

One request, from question to answer. The input guardrail and the query rewrite run at the same
time, so the guardrail adds almost no delay.

```mermaid
sequenceDiagram
    autonumber
    participant U as Reader
    participant A as API
    participant H as Haiku
    participant C as Cohere
    participant X as Local Chroma
    participant S as Sonnet
    U->>A: question (+ session history)
    par input guardrail
        A->>H: classify (rules first)
    and query rewrite
        A->>H: standalone question
    end
    alt blocked, off-topic or not English
        A-->>U: fixed reply
    else
        A->>C: embed question
        A->>X: top 20 chunks
        A->>C: rerank, keep 6
        A->>S: answer with citations
        A->>A: verify every quote is in its chunk
        A->>H: output guardrail
        A-->>U: answer, supporting chunks, pages
    end
```

Target p50 latency: ≤ 6 s. The sufficiency/reflection loop, memory condensation and confidence
score are *(P1)*. Spec: §6.

## 5. Deployment

```mermaid
flowchart LR
    dev[Developer machine<br/>ragapp ingest, approve]
    gh[GitHub Actions<br/>lint, tests, smoke eval]
    subgraph fly[Fly.io, region fra]
        subgraph app[App ragapp-api, 1 machine shared-cpu-2x, 1 GB]
            proc[uvicorn: API + chat UI]
        end
        vol[(Volume /data, 1 GB<br/>app.db, chroma/&lt;index_version&gt;/)]
        proc --- vol
    end
    tigris[(Tigris bucket<br/>raw/, parsed/, indexes/,<br/>state/active_index.json,<br/>state/ingestion.db)]
    dev -->|upload snapshot| tigris
    tigris -->|download on activation| proc
    gh -->|fly deploy| app
```

| Store | Where | Holds | Spec |
|---|---|---|---|
| Tigris bucket | Fly.io object storage | Source PDF, parsed pages and figures, index snapshots, active-index pointer, job databases | §5.12, §11.1 |
| `/data` volume | The API machine | `app.db` (sessions, request metrics), unpacked index snapshot | §11.2 |
| `ingestion.db` | Synced via Tigris | Runs, stage metrics, page and block state | §5.11 |
| `experiments.db` | Developer machine | Experiment runs and per-question scores | §9.1 |

Running ingestion and evaluation as one-off Fly machines, and triggering ingestion from a Tigris
upload webhook, are *(P1)*. Spec: §5.10, §11.2.

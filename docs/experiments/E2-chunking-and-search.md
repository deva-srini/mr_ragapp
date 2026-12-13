# E2 — Chunking strategy × search type

Status: **decided** — pre-registered before any run (commit `f96c118`, spec §9.2); run 2026-12-13
Golden data: `eval/golden/golden.v1.yaml` (status: draft; evidence not yet verified by the author)
Document: `principles_of_public_health`, doc_version `cd0998c5ab64`

## Question

Which chunking strategy and which search type (vector, keyword, or a hybrid of both, and with
what weight) put the book's evidence in front of the answer model most reliably, at a
reasonable context size?

## Hypotheses

- Hybrid search helps questions that use the book's own terms ("window tent", "adenoids",
  "Great White Plague"), where exact words matter more than meaning.
- Smaller or context-enriched chunks may raise recall, but they can also scatter evidence or
  raise the number of tokens sent to the model.

## Arms (full grid: 6 × 12 = 72 configurations)

**Chunking** (spec §5.5); every strategy keeps figure chunks, respects section boundaries and
never splits a sentence:

| id | Strategy |
|---|---|
| `section` | Current: whole paragraphs packed per section, ≤ 512 tokens |
| `paragraph` | One chunk per paragraph and its side-notes; paragraphs < 80 tokens merged with the next in the same section |
| `fixed` | ~400-token windows of whole sentences, ~60 tokens of overlap, within a section |
| `hierarchical` | ~150-token children are searched; the model gets their parents (the section, ≤ 1,500 tokens), de-duplicated |
| `semantic` | Cut where the meaning of neighbouring 3-sentence windows changes most (distance above the 90th percentile), 100–512 tokens |
| `section_ctx` | `section` plus a 1–2 sentence context line written by Sonnet, added before embedding |

**Search** (candidate pool, then Cohere `rerank-v3.5`, then the top 8 go to the model):

| id | Candidates |
|---|---|
| `dense` | Current: Cohere `embed-v4.0` vectors, cosine |
| `bm25` | Keyword search, Okapi BM25 (k1 = 1.2, b = 0.75), lower-case words, small stop-word list, plural "s" stripped |
| `rrf` | Reciprocal rank fusion of `dense` and `bm25` (k = 60) |
| `w0.3`, `w0.5`, `w0.7` | Weighted fusion: `w · dense + (1 − w) · bm25`, each score min-max normalised per query over its own top 100 |

Each search type is run with a candidate pool of **20** and **40**.

A **no-rerank** variant of each configuration is recorded as a diagnostic only. Rerank stays,
per D-2.

## Inputs

- **Queries:** 57 golden turns with `expect: answer | answer_with_caveat` and evidence (106
  quotes). The query is the turn's `standalone_query` when it has one, otherwise its `user` text.
- **Search:** run in memory (exact cosine with NumPy, BM25 in Python) over each strategy's chunks.
  Chroma's HNSW search is effectively exact at this size, so results transfer to the
  production index.
- **Rerank:** Cohere scores each document against the query independently, so each
  (strategy, query) pair is reranked once over the union of all candidate pools and the scores
  are reused across search types. This independence is checked before the run.
- **Bootstrap:** seed 7.

## Metrics (per turn, averaged over the 57 turns)

- **Primary — quote recall@8:** the share of a turn's evidence quotes found in the book's words
  of the context the model receives. That context is the top 8 chunks, or for `hierarchical`
  their parents. "Found" means a normalised substring match (lower case, whitespace and
  punctuation collapsed), or a fuzzy match ≥ 0.90 to absorb OCR errors.
- **Guards:**
  - page recall@8 and MRR@8 (page level);
  - quote recall of the candidate pool before rerank;
  - mean tokens sent to the model;
  - number of chunks;
  - ingestion cost.

Quote recall replaces the spec's page-level Recall@5 as the primary metric. Page-level recall
rewards chunks that span more pages, even when they don't contain the evidence sentence.

## Decision rule

1. A configuration is **not eligible** if its mean tokens sent to the model are more than
   1.5 × those of the current configuration (`section`, `dense`, pool 20).
2. The **leader** is the eligible configuration with the highest mean quote recall@8.
3. Every other eligible configuration is compared with the leader by a paired bootstrap over the
   57 turns (10,000 resamples). If the 95% interval of the difference includes 0, it is **tied**
   with the leader.
4. Among the leader and its ties, pick the simplest, in this order:
   - chunking: `section` < `paragraph` < `fixed` < `hierarchical` < `semantic` < `section_ctx`;
   - then search: `dense` < `rrf` < `w0.5` < `w0.3`/`w0.7` < `bm25`;
   - then pool 20 < 40;
   - then fewer tokens.
5. The winner is written into `config/default.yaml`, and the production path implements it.

**Follow-up check:** once generation exists (T11), the smoke eval must not get worse on
faithfulness with the winner compared with `section` + `dense`. The spec's end-to-end guard for
E2 can't run before then.

## Known limitations

- **Draft evidence.** The golden evidence was drafted with AI assistance and hasn't been verified
  by the author yet. The grid is re-run once it has been, which takes minutes.
- **Small sample.** 57 turns is a small set; the bootstrap rule decides differences that are
  within noise in favour of the simpler option.

## Results

Run on 2026-12-13 with git `f0b0fa3`:
- 72 configurations, 57 turns, 106 evidence quotes;
- 342 rerank calls to Cohere;
- about 142 Sonnet calls for the `section_ctx` context lines;
- every embedding, context line and rerank score cached under `cache/` in the object store.

All 106 quotes occur in the indexed text, so every miss below is a retrieval miss. The full
table comes from `ragapp exp compare E2`, and the decision is saved in
`experiments/e2_decision.json` (gitignored).

**Selected rows**, quote recall@8 (Δ vs leader with its 95% interval):

| Configuration | Quote R@8 | Page R@8 | MRR | Tokens to model | Δ vs leader [95% CI] |
|---|---|---|---|---|---|
| `hierarchical`, w0.7, pool 20 (leader) | 0.955 | 0.959 | 0.921 | 4,316 | — |
| `hierarchical`, dense, pool 20 | 0.946 | 0.950 | 0.921 | 4,186 | −0.009 [−0.026, 0.000] tie |
| `section_ctx`, dense, pool 20 | 0.943 | 0.977 | 0.908 | 4,297 | −0.012 [−0.053, +0.038] tie |
| `semantic`, dense, pool 40 | 0.933 | 0.959 | 0.934 | 3,389 | −0.022 [−0.054, +0.006] tie |
| `section`, w0.7, pool 20 | 0.927 | 0.956 | 0.899 | 3,695 | −0.028 [−0.061, 0.000] tie |
| **`section`, dense, pool 20 (current)** | **0.915** | 0.939 | 0.886 | **3,689** | −0.039 [−0.091, +0.004] **tie** |
| `section`, bm25, pool 20 | 0.867 | 0.892 | 0.860 | 3,771 | −0.088 [−0.155, −0.032] |
| `paragraph`, dense, pool 20 | 0.854 | 0.944 | 0.884 | 1,821 | −0.101 [−0.167, −0.044] |

**Decision (by the pre-registered rule):** `section` chunking, `dense` search, pool 20, i.e.
the current configuration. No configuration exceeded the token limit. The current setup is
statistically tied with the leader, and it is the simplest option among the ties. Nothing
changes in `config/default.yaml` or the production path.

**What the run shows:**
- **Keyword search alone is clearly worse** than vector search for every chunking strategy
  (about 5 to 9 points lower).
- **Hybrid search gives at most a small gain.** For `section` chunks, weighted fusion at 0.7
  scores 0.927 against 0.915 for vector search; RRF scores 0.917. None of these differences is
  distinguishable from noise. The rare book terms that keyword search should help with
  ("window tent", "adenoids") are already found by the vectors and the reranker.
- **Very small chunks lose evidence.** `paragraph` is the only strategy clearly below the
  current one. Its chunks are too small, so the top 8 cover too little of the book.
- **Small-to-big (`hierarchical`) has the best mean.** It finds evidence on 5 of the 7 turns
  where the current setup misses some (C01.1, C02.1, C05.0, C11.0, C20.3). Both miss C03.2 and
  C10.2. It costs about 17% more tokens and needs a second parent collection.
- **The reranker matters more than the search type.** Recall without rerank is 2 to 9 points
  lower across the grid.

**Limitations and follow-up:**
- **Small sample, borderline interval.** With 57 turns, a 4-point difference cannot be told
  apart from noise. The current setup's interval against the leader reaches only +0.004. The
  draft golden set is still awaiting the author's verification.
- **Re-run after verification.** If `hierarchical` then wins by an interval that excludes 0, it
  replaces `section` in a new index version. That run takes minutes, since all costs are cached.
- **End-to-end check still to come.** The faithfulness check runs with the smoke eval (T15).

## Author decision (after the run)

The author chose to put the **leader** live: `hierarchical` chunks + weighted hybrid 0.7 + pool 20
(spec v2.5, D-23). That is the highest measured quote recall (0.955, against 0.915 today) at
about 17% more tokens.

This overrides the pre-registered tie rule, which picked the simpler current configuration
because the difference was within noise. The rule's result is kept above unchanged, and the
override is recorded here and in the [experiment log](README.md). The E2 re-run on the verified
golden set decides whether the choice holds.

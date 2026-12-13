# E2 — Chunking strategy × search type

Status: **pre-registered** (written before any run; spec §9.2)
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

*(filled in after the run)*

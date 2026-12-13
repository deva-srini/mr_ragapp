# Experiment log

Every experiment, measured check and data-driven decision about the assistant's configuration,
in the order it happened. Each row links to its write-up. Raw runs live in
`experiments/experiments.db` (local; spec §9.1). The process (pre-registered decision rule,
paired bootstrap) is in spec §9.2.

| Id | Date | Question | What was compared | Result | Decision (who) | Write-up |
|---|---|---|---|---|---|---|
| S1 | 2026-12-13 | Do Docling + RapidOCR handle this book's scanned pages? | RapidOCR scale 1.0 vs 2.0 on 6 hard pages; word agreement with a second OCR | 0.92–0.98 word agreement per page; side-notes, page labels and figures need extra rules | Go with Docling + RapidOCR, with five adjustments (lead; author reviewed) | [spike-ocr.md](spike-ocr.md) |
| C1 | 2026-12-13 | Do the acceptance questions retrieve their evidence? (T10) | Live index, Cohere search + rerank, top 6 | AQ1, AQ2 in the top 6; AQ3's p. 54 evidence at rank 8 | `final_k` 6 → 8 (author) | spec v2.2, `skills.md` #24–25 |
| C2 | 2026-12-13 | Does Cohere rerank score each document independently of the others in the request? | Same query and document in two different batches | Identical score (0.911188) | Rerank each (strategy, query) once over all candidates and cache per pair (lead) | E2 doc, Inputs |
| E2 | 2026-12-13 | Which chunking strategy and search type (vector, keyword, hybrid and its weight)? | 6 chunkings × {dense, BM25, RRF, weighted 0.3/0.5/0.7} × pool {20, 40} = 72 configurations, 57 golden turns, 106 quotes | Best: hierarchical + weighted 0.7 + pool 20, quote recall@8 0.955 (4,316 tokens); current section + dense 0.915 (3,689 tokens); difference within noise (CI −0.091 to +0.004) | Pre-registered rule: keep section + dense (tie → simpler). **Author override: hierarchical + weighted 0.7 + pool 20**, for the higher measured recall | [E2-chunking-and-search.md](E2-chunking-and-search.md) |
| C3 | 2026-12-13 | Is Haiku fast enough for the input guard and query rewrite? (T12) | Live Haiku on 24 golden turns + C12 rewrite | Guard p50 1.0 s; rewrite p50 1.36 s; C12 rewrite correct but 1.1–1.7 s | Rewrite deadline 1.5 → 2.5 s (author) | spec v2.4, `skills.md` #29 |
| C4 | 2026-12-13 | Does the input guard route the golden security turns correctly? (T12) | C15–C19 + normal turns, `guard_input.v1` | 23/24; C18.2 wrongly blocked (earlier poison request); after a prompt fix 7/7 on re-run | Prompt fix "classify only the message" (lead) | `skills.md` #29 |
| C5 | 2026-12-13 | Do answers keep their key quotes? (T11) | 40-word quote limit: drop vs shorten | Dropping lost AQ1's key 53-word quote | Shorten matched quotes to 40 words + "…" (lead; spec v2.4) | `skills.md` #28 |
| C6 | 2026-12-13 | Is end-to-end latency within the ≤ 6 s target? | Full pipeline on AQ1–AQ3 | 9.4, 9.8, 12.0 s; Sonnet generation is the largest share | Stream answers (moved from V2) (author) | spec v2.5, `skills.md` #31 |
| C7 | 2026-12-13 | Does the production retrieval path reproduce E2's leader? | Live code (Chroma HNSW + in-memory BM25, weighted 0.7, pool 20, rerank, parents) on the staged index `…hierarchical-20261213131746-6eadad`, 57 golden turns | Quote recall@8 0.955, 4,316 tokens — identical to E2; retrieval p50 0.74 s, max 2.8 s | Implementation accepted; index awaits the author's approval (lead) | `skills.md` #32 |
| C8 | 2026-12-13 | How fast does a streamed answer start? | AQ1 through the full pipeline with streaming, staged hierarchical index | Stages at 0 / 1.8 / 2.6 s (checking, searching, writing); first answer text at 4.0 s; verified answer complete at 8.1 s (was 9.4 s with nothing shown before) | Keep streaming as the chat default (lead) | `skills.md` #33 |
| C9 | 2026-12-13 | Does streaming hold up through the real API? | `ragapp serve` locally, `POST /chat/stream` "Why should I sleep with my windows open?" | First text 3.4 s, complete verified answer 8.8 s; quotes from pp. 34, 36, 97 | Streaming endpoint accepted (lead) | `skills.md` #34 |
| C10 | 2026-12-13 | Checkpoint C latency on the live configuration (hierarchical + hybrid, streaming) | AQ1–AQ3 × 3 runs through the full pipeline (guard ∥ rewrite → hybrid retrieval → streamed Sonnet → output guard) | First answer text p50 3.6 s (3.0–5.3); complete verified answer p50 9.9 s (7.9–11.9); writing starts p50 2.3 s; AQ3 slowest (sub-queries) | ≤ 6 s target met for first text, not for the complete answer; for the author at Checkpoint C | `skills.md` #35 |
| C11 | 2026-12-13 | Smoke eval on the live configuration (provisional: golden set not yet verified) | C01, C02, C03, C13, C15 (17 turns) through the pipeline with history; code checks + Opus judge | Code checks 17/17; AQ1, AQ2 pass; **AQ3 fails** (faithfulness 0.87 < 0.9, key points 0.67 < 0.7: only air-route evidence, own "together" inference); means faithfulness 0.966, coverage 0.85; ~$1.5 per run | Gate fails on AQ3; fix to be decided with the author | `reports/eval/smoke-20261213-140621.md`, `skills.md` #38 |
| C12 | 2026-12-13 | Does the deployed app answer the acceptance questions? | https://ragapp-api.fly.dev, `/chat/stream`, AQ1–AQ3 once each (Fly `fra`, shared-cpu-2x) | All answered with verified quotes; first text 4.3 / 3.7 / 4.5 s, complete 8.8 / 10.1 / 11.0 s; `/readyz` 200 on the hierarchical index from Tigris | Deployment accepted (lead; author authorised Fly deploys) | `skills.md` #39 |
| C13 | 2026-12-13 | Does reranking against each sub-query fix AQ3? | `acceptance` suite (C01–C03) with `retrieval.rerank_each_query` off ×2 and on ×1 (a 4th run crashed on a bug fixed since) | AQ3 unchanged: key points 0.67 in every run, faithfulness 0.88–0.92, page 54 never cited; AQ1/AQ2 unaffected | No gain: option kept, off by default; AQ3 stays an open failure case (lead) | `skills.md` #41 |
| C14 | 2026-12-13 | How should the release gate treat AQ3? | Options: verify the golden key points, change the answer prompt, or keep AQ3 as a limitation and relax its gate | Measured AQ3 over 4 judged runs: faithfulness 0.88–0.92, key points 0.67 each time | Keep AQ3 as a documented limitation; gate AQ3 at ≥ 0.85 / ≥ 0.6, AQ1–AQ2 unchanged at 0.9 / 0.7 (author) | spec v2.7, `eval/thresholds.yaml` |
| C15 | 2026-12-13 | Is the C14 gate for AQ3 stable? | Two CI smoke runs after topping up API credit | One pass (AQ3 ≥ 0.85), one fail (AQ3 faithfulness 0.80); over six judged runs AQ3 faithfulness 0.80–0.92, key points 0.67 every time | AQ3 judge scores reported, not gated; its code checks still gate; AQ1/AQ2 unchanged (author) | spec v2.9, `eval/thresholds.yaml` |

## Planned

| Id | Question | Status |
|---|---|---|
| E1 | OCR engine and pre-processing, measured against the Gutenberg text (CER/WER) | P1 |
| E2 re-run | Same grid on the author-verified golden set | after golden verification |
| E3 | Remaining retrieval settings (final-k, reflection rounds) and confidence weights | P1 |
| E4 | Input guardrail prompt variants | P1 |
| E5 | Generation prompt and model variants | P1 |

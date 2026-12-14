# Claude Code skills used in development

The Public Health Knowledge Assistant was built with Claude Code (Claude Opus 5.5). A Claude Code
*skill* is a packaged set of instructions that Claude loads for a particular kind of work. Four
skills were invoked during development. This folder holds copies of the three that are open source,
so the workflow they imposed can be read alongside the project's development log
([`../ai-development-log.md`](../ai-development-log.md)).

| Skill | Source | In this folder |
|---|---|---|
| `spec-driven-development` | agent-skills collection (MIT) | [`spec-driven-development/SKILL.md`](spec-driven-development/SKILL.md) |
| `planning-and-task-breakdown` | agent-skills collection (MIT) | [`planning-and-task-breakdown/SKILL.md`](planning-and-task-breakdown/SKILL.md) and its `references/shared/definition-of-done.md` |
| `claude-api` | ships with Claude Code | not copied (see below) |
| `langfuse` | Langfuse skills (MIT) | [`langfuse/SKILL.md`](langfuse/SKILL.md), tracing guide in [`langfuse/references/instrumentation.md`](langfuse/references/instrumentation.md) |

## spec-driven-development

**When:** the specification phase, before any code (`ai-development-log.md` entries 01, 04, 05 and 08). Those
log entries record the work of that phase; they don't name the skill itself.

**What it did here:** it set the order of work as a gated sequence, *spec → plan → tasks →
implement*, with a human approval at each gate. In this project:

- the raw design notes (`docs/spec/rawspec.md`) were expanded into a full draft spec
  (`docs/spec/SPEC.md`) covering objectives, scope, architecture, evaluation and deployment, with
  open questions listed rather than guessed;
- two review rounds answered 14 comments and made the scope cuts (semantic cache to a later
  version, embedded Chroma instead of a hosted one, Haiku guardrails, mandatory review of every
  knowledge update);
- the spec was then locked at v1.0, and planning started only after that approval;
- every later change is a new spec version with a change-history row and its own commit
  (currently v2.11), so the spec stays the single source of truth as the design evolves.

## planning-and-task-breakdown

**When:** right after the spec was approved (`ai-development-log.md` entry 09).

**What it did here:** it turned the locked spec's P0 slice into
an implementation plan (scope, decisions, dependency graph, risks) and a task list: 18 small work
items in 4 phases (working files, kept outside the repository). Each item carries
acceptance criteria and a verification step, and the plan has 4 checkpoints where work stopped
for a human review before the next phase. Three open questions from the plan (own Opus judge
instead of RAGAS for the smoke eval, local ingestion in P0, figure descriptions and chunk
metadata in P0) were approved as proposed.

## claude-api

**When:** before the first Anthropic SDK code (figure descriptions, `ai-development-log.md` entry 18) and
when SDK features were used later (structured answers, streaming).

**What it did here:** it gave current reference material for the Anthropic SDK instead of
relying on the model's memory: model ids (`claude-sonnet-5-5`, `claude-haiku-4-5-20251001`,
`claude-opus-5-5`), typed structured output with a Pydantic model (`beta.messages.parse`),
the server-side refusal fallback, and streaming structured output (`beta.messages.stream` with
`output_format`), which the answer streaming in `answer_engine/streaming.py` is built on.

**Not redistributed:** `claude-api` is bundled with Claude Code and its contents are not
copied here. Anyone using Claude Code already has it.

## langfuse

**When:** adding Langfuse tracing to the answer pipeline and evaluation (`ai-development-log.md` entry 56).

**What it did here:** it required reading the current Langfuse documentation before writing
code, including its "what does a good trace look like" page, and then a loop of running the
app, fetching the trace back from Langfuse and auditing it against that page. In this project:

- a probe showed that Langfuse's suggested Anthropic integration recorded each streamed answer
  twice, so the model calls are traced at the app's own adapters instead, with verb-first step
  names (`classify-input`, `retrieve-context`, `generate-answer`, `verify-citations`);
- the first audited trace showed every Claude call twice again: the Anthropic SDK now emits its
  own OpenTelemetry spans, which Langfuse exported alongside ours. They are filtered out, and a
  test keeps it that way;
- the audit also led to the service name, readable verified quotes and prompt versions on every
  generation.

## Practices that were not separate skills

Test-first development (fakes for every paid API, tests before most modules) and incremental
implementation in small verifiable slices were followed as part of the workflow above. They were not invoked as separate skills. Lapses (some tests
written after the code) are recorded in `ai-development-log.md`.

## Licence and source

`spec-driven-development` and `planning-and-task-breakdown` are copied unchanged from the
open-source **agent-skills** collection, MIT License, Copyright (c) 2025 Addy Osmani. The
licence text is in [`LICENSE-agent-skills`](LICENSE-agent-skills).

`langfuse` is copied unchanged from **langfuse/skills** (commit `efefd93`), MIT License,
Copyright (c) 2026 Langfuse GmbH; licence text in
[`LICENSE-langfuse-skills`](LICENSE-langfuse-skills).

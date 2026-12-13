# CLAUDE.md

Project: **Public Health Knowledge Assistant** — a RAG application that answers questions over
the e-book *Principles of Public Health*, with grounded answers, cited excerpts and page numbers.
The design lives in `docs/spec/SPEC.md` (source notes: `docs/spec/rawspec.md`).

## Writing for reviewers

The spec, README and everything under `docs/` will be read by Munich Re reviewers. Write them
as documentation for a real product built for real users, not as homework.

- Don't call the work an "assignment", "take-home", "exercise", "task" or "submission", and don't
  address "the assessor" or "the candidate". Describe the problem, the users, the requirements
  and the design decisions.
- Frame requirements as business or product requirements (e.g. "core requirements",
  "acceptance questions"), not as items handed down by a brief.
- Apply the same rule to names that reviewers will see: files, CLI flags, test tags, API fields
  (e.g. prefer `outputs/acceptance_answers.json` over `assignment_answers.json`).
- Keep the tone of an engineering design doc: plain, specific, decisions explained with their
  trade-offs, limitations stated openly.

## Spec versioning

Every change to `docs/spec/SPEC.md` gets a new version, however small.

- Keep `Version: X.Y` and `Last updated: YYYY-MM-DD` in the header next to `Status`.
- Bump the **major** version for changes to scope, architecture or the API contract, and the
  **minor** version for everything else (new detail, clarifications, wording).
- Add a row to the **Change history** table at the end of the spec: version, date, one-line
  summary of what changed and why.
- Commit each version on its own, with the version in the commit message
  (e.g. `docs(spec): v1.3 — switch reranker to ...`), so any version can be recovered from git.
- Log the change in `skills.md` as well.

## AI-assisted development log

All development is done with AI assistance, and the process must be recorded in `skills.md`
(project root). It is a deliverable, so keep it accurate and current.

- After every meaningful unit of work (a spec revision, a module, a bug fix, an eval run, a
  deployment), append an entry to `skills.md` before ending the turn. Don't wait to be asked.
- Use the entry template at the top of `skills.md`. Record:
  - the goal, and the tools and models used (e.g. Claude Code with Opus 5.5, Sonnet for
    golden-set drafting);
  - the key prompts, quoted or closely paraphrased;
  - what the AI produced (files, functions, sections);
  - how the output was validated (tests, eval scores, manual review);
  - what was corrected or rejected, and decisions the human made.
- Be honest: include wrong suggestions, reverted changes and things fixed by hand. Never invent
  validation that didn't happen.
- Keep entries short. Newest entries go at the bottom, numbered in order.

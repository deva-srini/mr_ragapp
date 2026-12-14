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

## Visual style

For anything visual (HTML pages, diagrams, slides, charts, the chat UI), use a Munich Re-style
theme where possible: their colour palette, clean sans-serif typography, plenty of white space
and a restrained corporate look.

- Palette, taken from munichre.com (2026-12-13):

  | Token | Hex | Use |
  |---|---|---|
  | `--mr-navy` | `#0F1E32` | Primary text, primary buttons, headers |
  | `--mr-blue` | `#3350B8` | Accent, links, highlights |
  | `--mr-grey` | `#878F99` | Secondary buttons, muted text |
  | `--mr-grey-dark` | `#6D767C` | Borders, input outlines |
  | `--mr-white` | `#FFFFFF` | Background |

- Typography: Munich Re's own typeface (MunichRENeue) isn't publicly licensed, so use
  `Arial, Helvetica, sans-serif` (or a close free alternative such as Inter). Use large, light
  headings and 18px body text.
- Shapes: square corners (0–2px radius), no shadows, flat fills.
- Define colours once as CSS variables (or a shared theme file) so every visual uses the same
  palette.
- Borrow the look only. Don't use the Munich Re logo or name in a way that suggests an official
  Munich Re product or publication.
- Keep visuals readable and accessible (enough contrast, works in light and dark mode) even if
  that means departing from the brand palette.

## Spec versioning

Every change to `docs/spec/SPEC.md` gets a new version, however small.

- Keep `Version: X.Y` and `Last updated: YYYY-MM-DD` in the header next to `Status`.
- Bump the **major** version for changes to scope, architecture or the API contract, and the
  **minor** version for everything else (new detail, clarifications, wording).
- Add a row to the **Change history** table at the end of the spec: version, date, one-line
  summary of what changed and why.
- Commit each version on its own, with the version in the commit message
  (e.g. `docs(spec): v1.3 — switch reranker to ...`), so any version can be recovered from git.
- Log the change in `ai-development-log.md` as well.

## AI-assisted development log

All development is done with AI assistance, and the process must be recorded in `ai-development-log.md`
(project root). It is a deliverable, so keep it accurate and current.

- After every meaningful unit of work (a spec revision, a module, a bug fix, an eval run, a
  deployment), append an entry to `ai-development-log.md` before ending the turn. Don't wait to be asked.
- Use the entry template at the top of `ai-development-log.md`. Record:
  - the goal, and the tools and models used (e.g. Claude Code with Opus 5.5, Sonnet for
    golden-set drafting);
  - the key prompts, quoted or closely paraphrased;
  - what the AI produced (files, functions, sections);
  - how the output was validated (tests, eval scores, manual review);
  - what was corrected or rejected, and decisions the human made.
- Log every decision made in the chat, not only the ones that change files. This covers choices
  between options Claude offered, answers to clarifying questions, approvals and rejections of
  proposals, scope cuts, and preferences stated along the way. For each one, record what was
  decided, the alternatives considered, the reason, and who decided (the author, or Claude with
  the author's agreement). A chat-only decision still gets an entry.
- Be honest: include wrong suggestions, reverted changes and things fixed by hand. Never invent
  validation that didn't happen.
- Keep entries short. Newest entries go at the bottom, numbered in order.

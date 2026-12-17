---
name: artmind-baseline
description: Record what a work project delivered and file its research notes for the artmind vault. Load it when the user asks to baseline, wrap up or archive a project folder, or a project has just shipped. Writes the README's `## Deliverable` section and stamped notes under `_baseline/`; the next `artmind index-lite run` carries them into the vault.
audience: project
---

# artmind Baseline

You are working in a project folder (slides, workbooks, documents for a client or an internal
piece of work), not in an artmind vault. When the project ships, or the user says "baseline
this project", you record two things worth keeping after it is done:

- **what the deliverable was**: a `## Deliverable` section in the project's `README.md`;
- **the research worth keeping**: one markdown note per topic under `_baseline/`, each
  stamped with where it belongs in the vault.

What the user ends up with: the README section, and the notes arriving in the vault's
`_Inbox/` the next time `artmind index-lite run` runs, to review and file. **Nothing enters
the vault behind the user's back**, and you never write into a vault yourself.

This skill reaches a project folder through `artmind skills install`. To remove it, delete
`.claude/skills/artmind-baseline/`.

## 1. Read the project folder

List the folder and open what matters: the final deliverables (the last version of each deck,
workbook or document; an `archive/` or `old/` folder holds earlier versions), the existing
`README.md` if any, and working notes. Work out who it was for (a client or internal), the
period, and which files shipped.

Ask the user when the final version or the audience is unclear. Do not guess a client name.

## 2. Write or refresh `## Deliverable` in README.md

The section says what was delivered, for whom, when, and the file names of what shipped:

```markdown
## Deliverable

A 19-slide proposal for Client A's procurement team, presented 2026-11-28: how agentic
delivery fits their supplier onboarding, with a 90-day pilot plan.

Shipped: `latest/Proposal_v19.pptx`, `latest/pilot-plan.xlsx`.
```

Rules for README.md:

- `index-lite` owns the block between `<!-- artmind:index-lite begin -->` and
  `<!-- artmind:index-lite end -->`. **Never write inside it, and never move or remove the
  markers.** Put `## Deliverable` below the block (or at the end when there is no block).
- Never rewrite the user's other prose or sections. Refresh only your own `## Deliverable`.
- Frontmatter keys starting with `_index_lite` or `_regenerated` belong to the tools; leave them.
- No README yet → create one with a `# <project name>` title and the section.

## 3. Write the research notes under `_baseline/`

Collect what is worth keeping: ask the user, and gather from the conversation and the working
notes (decisions, sources, supplier facts, what worked and what did not). One note per topic,
plain markdown, at `_baseline/<note name>.md`, with **two stamps** in its frontmatter:

```yaml
---
_baseline_for: Research/clienta-q1/Supplier notes.md
_baseline_project: clienta-q1
---
```

The template, an example and what happens to a note on each later run are in
`references/note-format.md`. Read it before writing the first note.

## 4. Choose each note's `_baseline_for`

`_baseline_for` is the path the note should have in the vault, relative to the vault root,
ending in `.md`. It is the one judgment call in the flow, and it is yours: you have the
project's context, and the harvest copies the note to exactly that path, never guessing.

Look at where the user already files similar notes:

```bash
artmind vault list --compact
ARTMIND_VAULT=<the work vault's path> artmind query survey "<the note's topic>" --shape brief --compact
```

Use the row whose vault holds the user's work (ask when it is unclear). The survey's document
titles and paths show the folders in use. With no clear pattern, use
`Research/<project-slug>/<note name>.md`. Never point a note at `_Inbox/`, `.artmind/` or
`.git/`, at an absolute path or outside the vault: the harvest refuses those.

Run `artmind query ...` commands only, each starting with `ARTMIND_VAULT=<path>`, and never
`cd` into the vault.

## 5. Say what happens next

Tell the user, and stop. Do not run `index-lite` yourself unless they ask: they may still be
editing the notes.

- The next `artmind index-lite run` (run from the vault, or with `ARTMIND_VAULT=<path>`;
  `--root <name>` for this project's root, `--dryRun` to preview) copies each stamped note:
  a new note into the vault's `_Inbox/`; an update straight to its place when the user has
  not edited the vault copy since; otherwise a `(regenerated)` copy in `_Inbox/` beside it.
- Moving a note out of `_Inbox/` to its place is what marks it ready; `artmind ingest sync`
  then makes it searchable.
- The harvest needs no running server and makes no LLM call.
- The project folder must be one of the vault's index-lite roots with `mode: project`
  (`<vault>/.artmind/index_lite.yaml`). When it is not, say so: the notes stay here until it is.

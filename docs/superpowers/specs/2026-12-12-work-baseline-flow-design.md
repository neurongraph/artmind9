# Work-project baselining: deliverable, research notes, and the flow back into the vault

Date: 2026-12-12. Status: **implemented 2026-12-13** (plan `docs/superpowers/plans/2026-12-12-work-baseline-flow.md`, amendments A1–A3); a live run of the skill in a real project folder is still open.

Answers the user's baseline-agent ask (2026-12-12): while working in a `projects_work` folder
(slides for internal or client presentations, working Excels), a small agent should record
what the final deliverable is and organise research notes worth keeping in the `my_work`
vault; the next index_lite run then carries them into the vault — an update where they already
exist, `_Inbox` where they do not. Sibling designs: `2026-12-12-index-lite-design.md` (§7 the
README marker block this spec's deliverable section lives outside, §9 the harvest mechanics
this spec's notes ride) and `2026-12-12-federated-vault-query-design.md` (§5.2 the
`artmind-search` skill that queries baselined decks while the project is still running).

## 0. In one paragraph

A work project produces two things worth keeping after it ships: what the deliverable was, and
the research that went into it. The **baseline agent** is a skill, `artmind-baseline`, run by
the user's own coding agent inside the project folder: it writes the deliverable statement
into the project README — outside index-lite's marker block, which tooling never touches — and
files research notes under `_baseline/`, each stamped with `_baseline_for`, the vault-relative
path the note should land at (the agent chooses it by looking at where the vault already keeps
similar notes). No LLM runs at harvest time: `index-lite run` (index-lite spec §9) routes
stamped notes deterministically — a new note lands in `_Inbox`, a note whose vault copy is
unedited since the last baseline updates it in place, and a note whose vault copy was edited
parks a `(regenerated)` candidate in `_Inbox` instead of clobbering it. While the project is
still running, the same folder queries earlier baselined decks and tables through
`artmind-search`. Nothing ever writes into a vault behind the user's back.

## 1. Facts this design rests on (checked 2026-12-12)

| Fact | Where checked |
|---|---|
| `_Inbox` is the drafting area: never walked by ingest, and moving a note out of it is what marks the note ready | `artmind/ingest.py:112-160`; `docs/vault.md` |
| Regenerate-in-place with a sha guard, `(regenerated)` candidate, `_regenerated_for` frontmatter, candidate never ingested even when named — all reusable as library calls | `artmind/preprocess/note_output.py`; spec 2026-12-05 §13 |
| Skills' single source is `artmind/skills/`; project folders outside vaults receive them only by copy — `artmind skills install` over the `audience: project` marker (federation spec §5; the withdrawn `install-skill` command's replacement, owned by this spec's plan A2) | CLAUDE.md "Testing implications" §2; federation spec §5 |
| The **end-user chat profile** denies Read/Grep and narrows Bash to single `artmind` calls; the **admin profile** (`filesystem_access=True`) installs no gate at all (corrected 2026-12-13 — this row first said the admin console's agents were gated). Neither is the right home: a baseline reads and writes a project folder outside every vault, so the skill targets the user's own agent in that folder | `artmind/webui/agent.py` `agent_options`; `artmind/webui/tool_gate.py`; federation spec §1 |
| Harvest is already specified as part of `index-lite run`, sidecar-recorded, dry-runnable | index-lite spec §4, §9 |

Consequence: this spec adds one skill and one set of frontmatter stamps; every routing rule,
guard and review contract already exists in the index-lite and preprocess designs. The only
judgment in the whole flow — where a note belongs in the vault — happens at baseline time,
inside the agent, where the context is.

## 2. Requirements

| # | Requirement |
|---|---|
| R1 | Baseline capture is agent work (LLM, in the project folder); harvest is deterministic CLI work with no LLM |
| R2 | The vault is never written behind the user's back: new notes → `_Inbox`; an in-place update only when the vault copy is unedited since the last harvest |
| R3 | The project folder keeps the working files; provenance travels in frontmatter, never in file names alone |
| R4 | `## Deliverable` and everything outside index-lite's README marker block are never rewritten by tooling |
| R5 | The skill installs into any project folder by one copy step (`artmind skills install`, the shared project-folder skill delivery, federation spec §5) and uninstalls by deleting one folder |
| R6 | A baseline never depends on a serve being up — harvest is filesystem-only |

## 3. The `artmind-baseline` skill

Run by the user's own coding agent (Claude Code, opencode) in a `projects_work` folder, when
the user says "baseline this project" (or at a natural end point). Workflow:

1. **Read the project folder**: the final deliverables (decks, workbooks, documents), the
   existing README if any, and the project's rough shape (client or internal, period).
2. **Write or refresh the README's `## Deliverable` section**: what the final deliverable is,
   for whom, the date, and the file names of the shipped artifacts. Outside index-lite's
   marker block (§4); appended below it by convention when the section is new.
3. **Collect research notes** — ask the user, or gather from the conversation and working
   notes — and write each under `_baseline/` as markdown with the stamps of §5.
4. **Choose each note's `_baseline_for` target** by looking at the vault it belongs to: the
   `artmind-search` pattern (`vault list`, then `ARTMIND_VAULT=<work vault> artmind query
   survey --question "…" --shape brief --compact`) shows where the user files similar notes
   (`Research/<project>/…` is the default). This is the one judgment call, and it is made
   here, with the project's context (R1).
5. **Say what happens next**: the next `index-lite run` harvests the notes (or run it now —
   harvest is filesystem-only, R6).

## 4. README section ownership

index-lite's project-mode README carries an `<!-- artmind:index-lite begin/end -->` marker
block (index-lite spec §7) containing its generated `## Summary` / `## Contents`. The baseline
agent writes `## Deliverable` **outside** the block — below it by convention. Ownership is
strictly by region:

| Region | Owner |
|---|---|
| Inside the marker block | index-lite (regenerates on changed mtimes; never clobbers a user edit — candidate pattern) |
| `## Deliverable` and any other section | the baseline agent when writing it, the human always |
| Frontmatter | each writer its own keys (`_index_lite`, `_regenerated`) |

A README the user already wrote gets the marker block inserted by index-lite and a
`## Deliverable` appended by the baseline agent; neither ever rewrites existing prose. The
deliverable statement is prose in the README — extraction happens when the note is ingested,
like every other document, not at baseline time.

## 5. Research notes and their stamps

Each note is plain markdown with frontmatter:

```yaml
---
_baseline_for: Research/clientA-q1/Supplier notes.md   # vault-relative target
_baseline_project: clientA-q1                           # the project slug
---
```

- The agent picks the target path; harvest never second-guesses it (R1).
- The contract is the two stamps **only** (decision 2026-12-12); the skill's reference file
  shows an example note with optional context keys the agent may add — `client`, `period` —
  which pass through as ordinary note frontmatter and are ignored by harvest. Nothing richer
  is required: more structure is more for the agent to get wrong, and nothing downstream
  needs it.
- Harvest (index-lite spec §9) records `{source sha, target, harvested_at}` in the sidecar and
  routes: new → `_Inbox/<stem>.md`; target unedited since the last harvest → update in place;
  target edited → `_Inbox/<stem> (regenerated).md` with `_regenerated_for` and a pointer on
  the target, never ingested until the user merges and moves it (R2).
- The copied note keeps its stamps as provenance. A re-harvest triggers only on a changed
  source sha.
- The vault doing the harvesting is the vault whose `index_lite.yaml` names the root; a root
  in two vaults' configs is refused at validation, naming the other vault (decision
  2026-12-12; index-lite spec §3) — so exactly one vault ever harvests a given root.

## 6. The end-to-end scenes

| Scene | What happens |
|---|---|
| **Creating slides** for a new client deck | In the project folder, the user's agent runs `artmind-search` (federation spec §5): `vault list` → per-vault sub-agents (or in-line `ARTMIND_VAULT=` queries) on `my_work` → earlier baselined decks and tables come back with passages and dates |
| **The project ships** | `artmind-baseline` runs: `## Deliverable` written into the README, research notes stamped under `_baseline/` |
| **The next `index-lite run`** | Changed folders get README regens; stamped notes are harvested — new ones to `_Inbox`, updates in place or as `(regenerated)` candidates; `ingest sync` picks up what the user filed |
| **The master vault chat** | One federated question spans the personal vault, `my_work`'s baselined decks, and the working-file indexes — one answer, sources tagged by vault |

Read as a loop: `artmind-baseline` writes what `artmind-search` reads. Each finished
project's knowledge is filed beside the last, and the next project's questions find it
through the same vaults — from the project folder or from any vault's console.

## 7. What changes where

| Change | Files | Size |
|---|---|---|
| `artmind-baseline` skill (SKILL.md, stamps, workflow) | new `artmind/skills/artmind-baseline/` | small |
| Stamp parsing + routing cases (mechanics live in index_lite; this spec defines the stamps) | `artmind/index_lite/harvest.py` (index-lite spec §10) | medium |
| Skill distribution to project folders — one mechanism shared by `artmind-search` and `artmind-baseline` (federation spec §5 delegates it here) | `artmind/cli.py` + `cli_conventions.py` (`skills install`, baseline plan A2) | small |
| Tests: stamp parsing, the three routing cases with synthetic notes, marker-block non-interference between a written `## Deliverable` and a README regen, candidate-never-ingested guard | `test/test_index_lite_harvest*.py` | medium |

Live check: a synthetic `projects_work` folder — baseline it, harvest into a scratch vault,
edit the vault copy, baseline again, assert the `(regenerated)` candidate appears and the
edited copy is untouched.

## 8. Rejected alternatives

| Alternative | Why not |
|---|---|
| The baseline agent writes directly into the vault | Breaks the `_Inbox` review contract (R2), dirties the vault repo from outside it, and puts an LLM agent on a write path that has no dry run |
| A background watcher that harvests on file events | Harvest is cheap and incremental; a daemon adds staleness, another process to keep alive, and a second thing that can race `index-lite run` |
| Research notes stored in the data dir | They are user content; they belong in the vault after review, and the data dir is never committed |
| The deliverable captured as a graph entity at baseline time | The deliverable statement is prose in the README; extraction is the ingestion pipeline's job, once, under the schema — not a special agent path |
| `_baseline_for` resolved at harvest time (searching the vault for a matching note) | Moves the judgment to the wrong place: harvest must stay deterministic (R1), and the agent has the context the search lacks |

## 9. Open for the spec

None. Settled in review 2026-12-12 and folded into the body: the note template mandates the
two stamps only, with optional context keys shown by example (§5); `_baseline/` stays
included in project-mode README sampling (index-lite spec §7); a fresh `## Deliverable`
reaches the index on the next `index-lite run`, never immediately from the skill (§3, step
5); a root in two vaults' configs is refused at validation (§5).

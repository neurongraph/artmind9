# Work-project baselining — implementation plan

Date: 2026-12-12. Spec: `docs/superpowers/specs/2026-12-12-work-baseline-flow-design.md`.
Branch `dev/work-baseline` (worktree `.claude/worktrees/work-baseline`). Status: **implemented
2026-12-13** on branch `claude/access-design-set-docs-32f742` (not the `dev/work-baseline` worktree). Builds **after** both `2026-12-12-federated-vault-query.md` (the
`install-skill` command it distributes through) and `2026-12-12-index-lite.md` (the harvest
mechanics, its plan T6/T7). §0 amendments A1–A3 accepted 2026-12-12.

Test command: `uv run --group dev pytest test/ -q -p no:cacheprovider` (full suite), or the
named files while iterating. Tests use invented projects ("clientA-q1", invented note text)
under `tmp_path`; nothing reads a real work folder or a real vault.

---

## 0. Spec amendments I propose (need your yes before the tasks that depend on them)

**A1. The skill is authored, the routing is not rebuilt.** Everything deterministic in this
spec (stamp parsing, the three routing cases, the candidate guard) is already planned as
index-lite T6; this plan adds the skill, its distribution and the end-to-end proof, and does
not touch `harvest.py` again. If rejected (routing re-owned here): two plans editing one
module — refused.

**A2. A small `artmind skills install` command ships both project-folder skills as one set.**
The federation spec was rewritten 2026-12-12 around agent orchestration and its CLI group —
including `federation install-skill` — was withdrawn; its open point 2 delegates the
project-folder delivery mechanism to this plan. Settled 2026-12-12: `artmind skills install
[--dir PATH] [--dryRun]` copying the skills marked **`audience: project`** in their
frontmatter from the package skills dir into `<dir>/.claude/skills/` — a target both Claude
Code and opencode V2 discover natively — refusing inside a vault (a copy would shadow the
vault's symlinks) and refusing to overwrite an existing skill folder. The marker is the
whole differentiation (decision 2026-12-12): `init` (vault symlinks) and `setup` (run-folder
copies) **skip** `audience: project` skills, so the project-folder class never appears in a
vault or run-folder agent's list; the install set is derived by scanning `artmind/skills/`,
never a list in code. If rejected: a documented manual `cp -r` — weakest, no refusal rules,
no dry run.

**A3. The stamps are exactly two keys, and unknown `_baseline_*` keys warn.** Spec §5 names
`_baseline_for` and `_baseline_project`; anything else a future version might add must not
fail an older harvest (the index-lite plan already tests this — A3 here only fixes the
skill's documented contract, a `references/note-format.md`).

**Smaller points (I'll do these unless you say otherwise):**

- `setup`'s run-folder skill copies and `init`'s vault symlinks **skip** `audience: project`
  skills (decision 2026-12-12), so `artmind-baseline` never lands in a vault or run-folder
  agent's list — an `artmind-baseline` there could only fire in the wrong place. The skill's
  own text points project-folder users at `artmind skills install`.
- The skill's default target pattern `Research/<project-slug>/<note name>.md` is a
  recommendation in the skill text, not code — the agent may choose any vault-relative path.

---

## Task order and dependencies

```
T1 the skill ─► T2 distribution (`skills install`) ─► T3 end-to-end proof ─► T4 docs, suite
```

---

### T1. `artmind/skills/artmind-baseline/` — the skill

**Files:** new `artmind/skills/artmind-baseline/SKILL.md` +
`references/note-format.md`; no code.

- Frontmatter `name: artmind-baseline`, `description:` modelled on `artmind-present`'s —
  "Record what a work project delivered and file its research notes for the vault. Load it
  when the user asks to baseline, wrap up or archive a project folder. Writes the README
  Deliverable section and stamped notes under `_baseline/`; the next `artmind index-lite
  run` carries them into the vault."
- The body **opens with the user-facing explanation** — when the skill fires ("baseline
  this project", or a natural wrap-up point) and what the user ends up with (a README
  section, notes in `_Inbox`, nothing entering the vault behind their back) — before the
  numbered workflow, so the skill is self-explanatory without the spec.
- Body: the five numbered steps of spec §3, each concrete:
  1. read the folder's deliverables and existing README;
  2. write/refresh `## Deliverable` **below** the `<!-- artmind:index-lite -->` marker block,
     never inside it, never rewriting other prose (spec §4's ownership table, inlined);
  3. write research notes under `_baseline/` with the two stamps (A3), pointing at
     `references/note-format.md` for the template;
  4. choose `_baseline_for` by looking at the vault —
     `artmind vault list --compact`, then
     `ARTMIND_VAULT=<work vault> artmind query survey --question "…" --shape brief --compact` shows where
     similar notes live; default `Research/<project-slug>/<name>.md`;
  5. say what happens next: `artmind index-lite run --root <root>` harvests them
     (filesystem-only, no serve needed), new notes land in `_Inbox`, and moving a note out
     of `_Inbox` is what marks it ready.
- `references/note-format.md`: the frontmatter template, one example note (invented text),
  what each routing case will do to it (new / unedited target / edited target), and the
  privacy note — the note's text reaches the configured provider when the vault ingests it,
  like every vault note.
- The skill never runs `index-lite` itself unless the user asks (it ends by telling, not
  doing — the user may still be editing).

**Failing tests first:** none possible for prose beyond the existing gates — run
`test/test_cli_conventions.py` (it scans skills for option spellings; the skill names
`--shape brief` and the `vault list` / `skills install` commands with their real spellings)
and any `test/test_skills*.py` if present. Read the file once end-to-end against the spec's
§3 checklist.

---

### T2. Distribution: `artmind skills install` (A2)

**Files:** `artmind/cli.py` (new small `skills` group with one command, `install`);
`artmind/cli_conventions.py` (`WRITE_COMMANDS`: `"skills install": 1`; `EFFECT_KINDS` +=
`skill_install`); new `test/test_skills_install.py`.

- `artmind skills install [--dir PATH] [--dryRun]` (default: cwd) copies the project-folder
  skill set from the package skills dir into `<dir>/.claude/skills/`. The set is derived by
  scanning `artmind/skills/` for `audience: project` in the SKILL.md frontmatter (A2) —
  `artmind-search` and `artmind-baseline` today — so the refusal rules and the
  dry-run listing cover whatever is marked, and a third project skill declares itself.
- Refuses inside a vault (vault agents use their symlinks; a copy would shadow them);
  refuses to overwrite an existing skill folder; dry run lists the files (`skill_install`
  effect, zero LLM); uninstall is `rm -rf` of the two folders, stated in both skills.
- Routed in `COMMAND_GROUPS` beside `setup` (the contract tests fail until it is); the
  federation plan's T3 depends on this command existing for its delivery note.

**Failing tests first:** the contract tests (`test_cli_conventions.py`, `test_cli_guide.py`)
run red first until the group is routed and the writer listed; then install into a tmp dir
creates both folders byte-identical to the package (`filecmp`); refuses in a tmp vault;
refuses overwrite; dry run writes nothing and lists both.

---

### T3. The end-to-end proof (skill contract against real routing)

**Files:** new `test/test_work_baseline_flow.py`.

A hermetic walk-through of spec §6's middle scenes with invented names, driving the real
code (no skill runtime — the skill is prose; this test pins the contract the prose promises):

1. build `tmp_path/work/clientA-q1/` with a deck, an Excel, a hand-written README with a
   `## Deliverable` section, and `_baseline/suppliers.md` carrying the two stamps;
2. `index-lite run --root work` (config pointing at the tmp root, stubbed description LLM):
   the README's marker block is inserted **without touching `## Deliverable`**; the stamped
   note lands in the scratch vault's `_Inbox/`;
3. move the note out of `_Inbox` to its `_baseline_for` target (the user's action), run
   `index-lite run` again → nothing harvested (source sha unchanged);
4. edit the source note, run again → the target updates **in place** (it is unedited since
   the last harvest);
5. edit the target by hand, edit the source again, run → a `(regenerated)` candidate appears
   in `_Inbox`, the edited target is untouched apart from the pointer, and
   `collect_ingest_files` refuses the candidate;
6. assert every step's dry run listed its `harvest_note` / `readme_regenerate` changes and
   wrote nothing.

**Verify:** the new file plus `test/test_index_lite_harvest.py` (index-lite plan T6) — this
test must not re-test routing internals, only the sequence.

---

### T4. Docs, CLAUDE.md, full suite

**Files:** `CLAUDE.md` (extend the index-lite row's sibling: one line for the
`artmind-baseline` skill — "run by the user's own coding agent in a project folder;
harvested by `index-lite run`; nothing writes into a vault behind the user's back"); the
spec's status line → "implemented" after your approval of A1–A3.

`uv run --group dev pytest test/ -q -p no:cacheprovider`, reported verbatim. No commit until
you ask.

---

## Open (2026-12-13)

- [ ] **Live check: the skill run by a real agent.** In a copy of a real `projects_work`
  folder: `artmind skills install`, ask the folder's agent to "baseline this project", read
  the README (`## Deliverable` below the index-lite block, other prose untouched) and the
  `_baseline/` notes (two stamps, sensible `_baseline_for` targets); then from a vault whose
  `index_lite.yaml` names the folder (`mode: project`): `index-lite run --dryRun`, the real
  run, edit the vault copy, baseline again, and assert a `(regenerated)` candidate appears
  and the edited copy is untouched (spec §7). The hermetic sequence is
  `test/test_work_baseline_flow.py`; what it cannot judge is the agent's writing and targets.

---

## Risks

1. **The skill is prose, not code** — its quality risk is drift between what it promises and
   what harvest does. T3 is the drift tripwire: the sequence it pins is exactly the
   skill's §3 steps; when either changes, change both.
2. **`_baseline_for` chosen badly by the agent** (a path the user would never file under):
   harmless in the worst case — the note lands in `_Inbox` under that name and the user moves
   it; the vault is never written behind the user's back (spec R2), so a bad guess costs a
   drag-and-drop, not a mess.
3. **Two vaults indexing the same root** (spec open point 4): out of scope here; the
   index-lite config validation refusing duplicate root paths across one vault's config is
   already planned; cross-vault duplication stays an open question.

## Could not verify from the code

- Whether a `test/test_skills*.py` exists that enumerates skills (T1 runs whatever
  `git grep -l "skills" test/` finds).
- Whether the conventions skill-scan tolerates a skill whose body names no options at all
  (it should; `artmind-baseline` names several real ones anyway).

## What can run in parallel

- T1 is prose and independent of everything; T2 is a small new command but needs the
  federation plan's T3 (`artmind-search`) to exist so the copy set is complete; T3 needs
  index-lite T6/T7 landed; T4 last. The whole plan is small by design —
  the heavy machinery lives in the two plans it depends on.

# Schema-led extraction: merge to master — plan

Status 2026-12-14: proposed, not approved. Nothing is merged.
User decision 2026-12-14: merge `origin/master` into the branch only after P9 ends (step 1 waits).

## Where things stand

| Plan | State |
|---|---|
| P1–P8c | Built on `worktree-kg-extraction-review` (roadmap `2026-12-11-schema-led-extraction-roadmap.md`). |
| P9 Task 1–3 (data model 2, carry-over, headless benchmark) | Built. |
| P9 Task 4 (report template) | Built: `docs/schema-changelogs/p9/README.md`. |
| P9 Task 5 (banking_corpus-v2) | Done: median correct 14 vs 7, acceptance 75/75, recall lower (schema gap; fix `banking-document-facts.md` built, not applied to the vault), graph shape recorded. |
| kgx_story_sales-v2 (extra) | Done: v2 ≥ v1 on both sets (+1 each), recall slightly lower on same-text chunks. Local-only vault. |
| P9 Task 6 (brain01-v2) | Ingest running (1,497 / 1,756 at 20:35). Then post-steps, checks, both benchmarks, graph shape, report. Cutover needs the user's yes. |
| P9 Task 7 (docs, suite, push) | Open: CLAUDE.md rows (partly written), INSTALL.md v2 procedure, roadmap P9 row, full suite + `just dev-test-cypher` on banking_corpus-v2. |
| P9 Task 8 (no-vocabulary signal) | Built. Finding from kgx: the warning fires when only pending names exist. |
| Open question | Copy brain01's v1 `curation/` records (mart, conflicts, syntheses, lifecycle) into v2? |
| Deferred until brain01 conclusions | Observation drop with the new banking classes; apply them to banking_corpus-v2; reviewed-vocabulary banking rerun; smaller chunks for dates; images over 5 MB; pending-only vocabulary warning; single-document domains get no vocabulary. |

## The two branches

- Merge base `2e41940e` (= local `master`, = tag `baseline/pre-schema-led-extraction`).
- Branch: 264 commits, 489 files, +49.9k / −6.4k.
- `origin/master` (`fa91d5f6`): 25 commits, 100 files, +9.6k / −0.3k. Contents: html ingest
  (`html_convert`), the machine vault registry (`vault list/ports/register/deregister`, used by
  `vault new`, `init`, serve, admin-ui, plugin), federated query (`_entry` port routing,
  `artmind-query` step 0, `artmind-search` skill, stub traces), index-lite (`artmind index-lite`,
  `index_schema.yaml`, chunks-only), the `artmind-baseline` skill and `skills install`,
  `onnxruntime` dependency, a `paths.py` env fix, preprocess `<stem>~N`.
- 18 files touched on both sides.

## Trial merge (done in a throwaway worktree, `/tmp/p9merge`)

`git merge origin/master` into the branch: 6 files conflict, 9 hunks, all additive (both sides
appended to the same list):

| File | Hunk | Resolution |
|---|---|---|
| `artmind/cli.py` | `COMMAND_GROUPS` Ingestion list | one list: `ingest, preprocess, extraction, index-lite` |
| `artmind/cli.py` | `vault carry-over` vs `vault list/ports/register/deregister` | keep both |
| `artmind/cli_conventions.py` | effect change kinds | keep both |
| `test/test_cli_conventions_unit.py` | tier-1 count 53 vs 42 | 57 (base 38 + 15 branch + 4 master) |
| `obsidian/artmind-obsidian/src/cli.ts` | timeouts | keep both |
| `artmind/skills/artmind-ingestion-helper/SKILL.md` | new sections M | keep both, renumber master's |
| `CLAUDE.md` (3 hunks) | table rows | keep both |

Suite on the resolved merge: **8965 passed, 1 failed**: `test_p8b_contract.py` counts 17
packaged schemas and master adds `index_schema.yaml` (18). That schema passes the contract
(`contract_issues` = []; chunks-only). Fix: 18.

Not yet checked on the merge: `just obsidian-plugin-test`, plugin fixtures regeneration,
`just dev-test-cypher`, the auto-merged `artmind-query/SKILL.md` read through (master's step 0
federation + the branch's P5/P6 edits), an html file through linking ingest (master's html
converter feeds the new extraction; untested together).

## Steps

1. **Sync now: merge `origin/master` into the branch** (merge, not rebase: 264 commits and
   pushed). Resolve as above, fix the schema count, run the suite, plugin tests, plugin fixtures,
   `just dev-test-cypher` against banking_corpus-v2. Read `artmind-query/SKILL.md` end to end.
   Smoke one public `.html` through `ingest sync` in a scratch vault. Commit
   `merge: origin/master into worktree-kg-extraction-review`, push. Low risk, and master keeps
   moving (other sessions are active), so the sooner the smaller.
   Do this between P9 runs, never while a v2 ingest or benchmark runs from the worktree
   (an editable venv change under a running job).
2. **After the merge, register the v2 vaults** in the machine registry (they were made before it
   existed): `artmind vault register` inside banking_corpus-v2, brain01-v2, kgx_story_sales-v2.
3. **Finish P9** on the synced branch: brain01-v2 results, Task 7, the user's cutover decision.
4. **Branch → master: a PR**, only after the user agrees. This is the real decision, because the
   global `artmind` is an editable install of the main checkout: once master has this code, every
   vault on the machine runs it.

## What landing on master does to the vaults

| Vault | data model | Effect with branch code |
|---|---|---|
| banking_corpus, brain01, kgx_story_sales | 1, successor set | read-only; writes name the v2 vault |
| kgx_bank_a–d, kgx_brain_a–c | 1, no successor | read-only; writes refused (study vaults, fine) |
| **my_life, my_writings** | 1, no successor | **read-only; writes and ingest refused**; readers give less detail (v1 graph) |
| banking_corpus-v2, brain01-v2, kgx_story_sales-v2 | 2 | normal |

So before the PR: decide for my_life and my_writings — carry them over to v2 first (as P9), or
accept read-only until they are. The Obsidian plugin in those vaults runs the same `artmind`, so
its ingest and note commands stop too. `docs/superpowers/plans/2026-11-28-my-life-vault-migration.md`
(untracked in the main checkout) may need to fold this in.

## Not merged, ever

- `p9-v1-baseline` (local worktree `.claude/worktrees/p9-v1-baseline`, 2f07d950): old code plus
  the benchmark harness, for v1 baselines only. Delete after P9.
- `p9-vocab-review-banking.md` (untracked scratch in the worktree).

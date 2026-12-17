# Schema-led extraction: wrap-up, merge and baseline — plan

Status 2026-12-16: approved decisions below; execution in this order. Branch
`worktree-kg-extraction-review`. Supersedes the "Steps" of `2026-12-14-schema-led-merge-to-master.md`
(its trial-merge notes still hold).

## Decisions (user, 2026-12-16)

1. The packaged `personal_journal` schema adopts brain01-v2's shape (EVENT, IDEA, PROJECT, OBJECT,
   EMOTION; HAPPENING and PLAN gone).
2. Trips without `place_type`: the mart away rule and the trips view read the LOCATION entity's
   vocabulary `type`, falling back to `place_type` when present; `home.away_place_types` names types.
3. Before the merge: vocabulary warnings (pending-only, single-document domains), images over 5 MB,
   banking `document-facts` applied to banking_corpus-v2 and benchmarked.
4. v1 vaults (my_life, my_writings, nbs_audit_2026, shadow_audit_2026, my_work) stay read-only on
   master until each is migrated. The pre-merge tag is the escape for an urgent write.
5. brain01-v2's full re-extract runs after the merge, on master's code; cutover after it.
6. brain01 v1 `curation/` records: decided at cutover.
7. Housekeeping: remove merged worktrees, commit vault leftovers. Sessions are not archived.

## Phase A — housekeeping

- [x] A1 Commit `docs/kg-extraction-study/05-closed-task-extraction.md` from the
      closed-task-extraction worktree onto the branch; then remove that worktree and branch.
- [x] A2 Remove worktrees `awesome-pare-a1a25d` (merged) and `elegant-jones-38433b` (no commits; report
      is in the vault) and their branches.
- [x] A3 Vault commits: banking_corpus `successor:` line; brain01-v2 `mart.meta.yaml`. Explicit paths,
      push. Leave `insights/` and other sessions' files alone.

## Phase B — code before the merge (one commit each, test subset per step)

- [x] B1 Packaged `personal_journal_schema.yaml` = brain01-v2's class shape (classes, narrator key,
      guidance), keeping packaged-only generic text; fix tests that name HAPPENING/PLAN for this
      schema (`test_shipped_schema_identity.py`, P8b contract, linking/mart fixtures); `domains
      validate` clean; mart declaration template, if packaged, renamed to EVENT.
- [x] B2 Trips by LOCATION `type`: `mart/tables.py` passes the entity `type` (fallback `place_type`)
      to `rules.home_away`; tests for both; update brain01-v2's `away_place_types` to vocabulary type
      names and its `trips_by_year` view; rebuild mart on brain01-v2 and check `whole_trip` > 0
      (live, read of graph only + mart files).
- [x] B3 Vocabulary warnings: no-vocabulary warning only when the domain has neither accepted nor
      pending entries (pending-only gets a "review N pending" line instead); single-document domains
      get a vocabulary (propose runs with one document). Plugin fixtures if JSON changes.
- [x] B4 Images over 5 MB: downscale (Pillow) to under the provider limit before `describe_image`;
      test with a synthetic large image.
- [x] B5 Banking `document-facts`: apply the built schema change to banking_corpus-v2 (vault commit),
      `ingest sync --reextract` the banking domains (LLM; `env -u ANTHROPIC_BASE_URL`, background),
      re-run benchmark 3× old set + acceptance, compare, add rows to the P9 README.
- [x] B6 Live check of `--type` on `entity-listing` / `pattern1` against brain01-v2 or banking-v2.

Phase B notes (2026-12-16):
- B1 45111cbf. B2 5f87b93e: code only. brain01-v2's `whole_trip` stays 0 until the re-extract
  (E3), because the current graph has 47 EVENT and 837 LOCATION, 465 of them with no type, and
  0 mart dimension records (v1 had 2,569: 452 user, 981 llm). `away_place_types` names hotel and
  resort words, so it needs the vocabulary types (venue) or an LLM enrich run (1,929 calls); decide
  at E3.
- B3 9dc7ad24. B4 16d89c01.
- B5: 5 documents only (user, 2026-12-16). Vault 8c658a4 + 3037457; claims 0.54 → 0.63, roles 0.54 → 0.69, dates 0.32 → 0.62; observations 422 → 316, the drop being SOP checklist lines (`banking-document-facts.md`).
- C1-C3 54841224. C4: suite 8761 passed after one test updated for B3; plugin fixtures unchanged; plugin tests 427 passed. `dev-test-cypher` on banking_corpus-v2: 8762 passed, 392 distinct queries, 0 rejected.
- B6: `--type city` 33 LOCATIONs; unknown type warns; `pattern1 --type social` expands the family (12).

## Phase C — P9 Task 7

- [x] C1 CLAUDE.md rows: data_model 2 (successor, cutover, v1 read-only), `vault carry-over`,
      `benchmark run/list`, `traces compare --baselineVault`, vocabulary type/retype/reclass.
- [x] C2 `docs/INSTALL.md`: v2 vault procedure (vault new --narrator, carry-over, propose, ingest,
      post-steps, benchmark, cutover).
- [x] C3 Roadmap P9 row with per-vault results.
- [x] C4 Full suite; `just dev-test-cypher` against banking_corpus-v2; plugin fixtures regenerate;
      `just obsidian-plugin-test`. Push.

## Phase D — merge origin/master into the branch

- [x] D1 `git merge origin/master` (merge, not rebase). Resolve as the trial merge did; P8b schema
      count 18; re-check any new conflicts from commits since the trial.
- [x] D2 Read through the merged `artmind-query` SKILL (federation step 0 + P5/P6 edits).
- [x] D3 An html file through linking ingest in a scratch v2 vault.
- [x] D4 Full suite, plugin tests and fixtures, `dev-test-cypher`. Push the branch.
- [x] D5 **Ask the user** before opening the PR to master. PR body: results table, the v1
      read-only effect per vault, the tag to fall back to.

Phase D notes (2026-12-17): merge 80e67583. 8 files conflicted (the trial's 6 plus
`vault_new.py` and its test, from `--narrator` beside master's `--dryRun` and registry line), all
additive. Tier-1 count 59; packaged schemas 18; `vault` group docstring names the registry
commands; `vault new --dryRun` JSON carries `narrator`. The merged `artmind-query` SKILL gains
only master's step 0 (federation) and the `ARTMIND_VAULT=` exception; it does not touch the
branch's orient/parts text, so nothing to reconcile. html through linking: new hermetic test
(real docling, stubbed LLM) 2ab000df. Suite 9032 passed; `dev-test-cypher` on banking_corpus-v2
392 queries, 0 rejected; plugin 425 passed (master removed 2 serve tests; `serve.test.ts` equals
master's), fixtures unchanged.

Merged to master 2026-12-17 without a PR (user): fast-forward to fa7d7ab3, pushed. Previous master tagged `baseline/pre-schema-led-merge` (fa91d5f6); the base of the branch stays `baseline/pre-schema-led-extraction`.

## Phase E — after the PR merges (each step on the user's yes)

- [ ] E1 Tag the merge commit as the new baseline; delete `p9-v1-baseline`.
- [ ] E2 Register the v2 vaults in the machine registry (`vault register`).
- [ ] E3 brain01-v2 full re-extract (≈1,740 notes) on master; post-steps; re-run benchmark;
      emotion and narrator counts; then cutover and the curation decision.
- [ ] E4 Migration order for the v1 vaults (one at a time, user picks).

## Follow-ups (not in this plan)

- About 330 pending brain01-v2 vocabulary entries.
- Shared backbone text across `general`, `fiction`, `personal_journal` copied by hand.
- Type on `proposed` mentions (suggest at review time instead).
- `--type` on `entity-context` / `entity-resolve`.
- Old EVENT class name in `general` / `fiction` vs the journal's new EVENT.
- Remove native audio processing from artmind and replace with hex cli (https://github.com/anomalyco/hex/blob/dev/docs/cli.md)

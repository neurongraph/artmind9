# Schema-led extraction P9: rollout to fresh v2 vaults and verification — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** banking_corpus and brain01 each get a v2 vault built from their documents with the schema-led
pipeline, are compared with v1 by spec §13, and (brain01) are cut over. v1 stays readable for 30 days
and refuses writes, naming its v2 vault. P9 ends when brain01 is cut over (user, 2026-12-13).

**Architecture:** no in-place migration (spec §12). Code first, then runs:
- a data-model bump (`CURRENT` 1 → 2) with a v1 gate that reads and refuses writes naming the v2 path;
- `artmind vault carry-over --from V1` copying what the documents do not hold, and seeding the v2
  vocabulary from v1 same-as decisions;
- a headless benchmark command and a cross-vault comparison of benchmark runs;
- then the banking_corpus run, a review stop, and the brain01 run and cutover.

**Tech stack:** Python 3.14, Click, pytest (no Neo4j, no LLM in tests). The runs use real LLM calls
(`env -u ANTHROPIC_BASE_URL`) and real Neo4j instances created by `vault new`.

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §12 (rollout), §13
(verification), C9 / C10 / O11.

## Decisions (user, 2026-12-13)

1. **Vaults:** banking_corpus first. Benchmark it and stop to review any major issue. brain01 next. P9
   is not over until brain01 is done. my_life, nbs_audit_2026 and the others follow later with the same
   tooling, outside P9.
2. **Neo4j and GitHub:** `vault new` may create and start each v2 vault's Neo4j instance and publish a
   **private GitHub repo under `sdasanalytics`** (`--githubOwner sdasanalytics`).
3. **Baseline:** the benchmark runs already stored in each v1 vault's registry, made by the old
   pipeline. banking_corpus: the 36-question runs of 2026-11-12, 11-14 and 11-21. brain01: the
   29-question run of 2026-11-21. A fresh baseline-tag run is made only where no complete stored run
   exists.
4. **Same-as seeding is built:** v1 name-class same-as merges and aliases become v2 vocabulary
   entries, matched by name and class, not by id. Decisions on occasion or part entities are dropped
   (spec §12).
5. **Vocabulary seeding details (user, 2026-12-13):** carried-over entries are `accepted` (already
   reviewed in v1); preprocess `name_corrections` stay config (copied with `domains/plan/`), not
   vocabulary entries; order is seed first, then `vocabulary propose` adds only what is new.
   v1 `same_as.yaml` groups are `{canonical, members}` of `name|CLASS|domain` keys (banking_corpus 407,
   brain01 159, all `merge`), so names are read straight from the keys: no id matching.
6. From P8: v1 vaults keep querying; their schemas are ported in the v2 vault, never in v1.
7. **Vocabulary review (user, 2026-12-13):** banking_corpus-v2 is benchmarked with the vocabulary as
   it stands after carry-over, the split of wrong v1 merges (146 aliases moved to pending entries)
   and `propose` (pending, unreviewed). A second run with the user's reviewed names may follow,
   depending on the first benchmark. brain01-v2: the user reviews the `propose` output **before**
   the ingest starts.

## Privacy

brain01 is private. Its counts and scores may go into the repo. Its questions, answers, names and text
never do. Benchmark questions and answers stay in the vaults' registries and `logs/`. banking_corpus is
public, but answers still stay out of the repo except as scores.

## Task 1: the v1 read-only gate (data-model 2)

**Files:** `artmind/data_model.py`, `artmind/cli_conventions.py` (if `GATED_EXTRA` needs it), tests in
`test/test_data_model*.py`.

- [ ] `CURRENT = 2`. Version 2 marks a vault built by the schema-led pipeline. No migration pack ships.
- [ ] `data_model.yaml` may hold `successor: <path>` (written by `vault carry-over`, Task 2) and
  `cutover: <ISO date>` (written at cutover, Task 6). A v1 vault (version 1):
  - **with a successor and no cutover** (the parallel run): reads and writes work as today for a
    version-1 vault *except* that the write gate allows writes (v1 is still the live vault while v2 is
    built); reads warn once, naming the successor. This is the one case a version-1 vault may write.
  - **with a cutover**: reads work and warn; writes refuse with "this vault was replaced by
    <successor> on <cutover>; write there". For 30 days after `cutover` the message adds "read-only
    until <cutover + 30 d>"; after that it says only that the vault was replaced.
- [ ] The graph marker: a fresh v2 graph is stamped 2 by its first write (`is_fresh` as today). A v1
  graph stays 1. Reads of a version-1 graph are allowed.
- [ ] `vault new` stamps a new vault 2 (fresh rule).
- [ ] Tests:
  - the successor message, for reads and for writes;
  - the 30-day window;
  - no successor;
  - a fresh vault stamped 2;
  - a version-1 graph readable;
  - `warn_if_behind` JSON `warnings`.
- [ ] Commit `feat(data-model): version 2; a v1 vault reads and refuses writes naming its successor`.

## Task 2: `artmind vault carry-over --from V1`

**Files:** new `artmind/carry_over.py`, `artmind/cli.py` (`vault` group; tier-1 `--dryRun`; add to
`WRITE_COMMANDS`), `test/test_carry_over.py`, `test/test_dry_run_vault_carry_over.py`.

Run inside the new v2 vault. Each step is reported in `effect.changes`.

- [ ] **Documents.** Every file the v1 `vault.yaml` mappings ingest, plus every non-`.artmind/` file
  the v1 git repo tracks (notes, binaries, `benchmarking/`, `_Topics/`). Paths and folders are kept. Not
  copied: `.git`, `.obsidian/workspace*`, `.artmind/`.
- [ ] **Config.** Copied as files under `.artmind/domains/`: `views/`, `topic_plans/`, `mart/`,
  `insights/`, `preprocess/`, `plan/`, `metadata/`, `table_mappings/`. Also `.artmind/vault.yaml`'s
  `ingest.mappings`, never `vault_id`. Also `.artmind/reviews/`.
- [ ] **Schemas.**
  - A v1 schema with a packaged counterpart of the same name is replaced by the packaged one, and the
    report says so.
  - A vault-only schema is copied and then validated. Its contract issues are listed in the result and
    the step fails, naming `docs/schema-port-guide.md`. Nothing else stops because of it.
- [ ] **Structured tables.** Copied as files (`STRUCTURED_DIR` parquet/duckdb, as `db backup` packs
  them).
- [ ] **Same-as seeding (decision 4):**
  - Read v1 `same_as.yaml` and the curation same-as records.
  - For each merge or link between two name-class entities of a class the v2 schema declares as
    `identity: name`, write a vocabulary entry. The canonical name is the entry; the members are its
    aliases. Write through `artmind/vocabulary/` model functions, never raw YAML. The entry is marked
    `source: carry-over` so it is reviewable.
  - Rejected pairs become `vocabulary` rejections, if the model has them; otherwise skip them and
    count them.
  - Occasion, part and category decisions are dropped, and counted.
- [ ] **Successor.** Write `successor: <v2 path>` into v1's `data_model.yaml` (no `cutover`), so v1
  stays writable until Task 6 stamps the cutover (Task 1).
- [ ] Not copied: traces, conversations, caches, insights snapshots, the registry, staging, same-as
  records themselves.
- [ ] `--dryRun`: every step's counts and samples, nothing written. Tests assert on the files written
  and the vocabulary calls.
- [ ] Commit `feat(vault): carry-over from a v1 vault`.

## Task 3: headless benchmark and cross-vault comparison

**Files:** `artmind/benchmark.py`, `artmind/cli.py` (new `benchmark` group: `run`, `list`), and
`artmind/traces/` compare (to accept a run from another vault's registry). Tests to match.

- [ ] `artmind benchmark run --questions FILE [--runs 3] [--domain D] [--contract classic]`. It runs
  the same agent the admin console runs, headless (as `reviews/verify.py` does), N times, and prints the
  run ids.
  - Not proxied. Makes LLM calls (`--dryRun` gives calls and an estimated cost; tier 1).
  - Refuses while another run of this vault is active.
- [ ] `artmind benchmark list`: id, date, questions, processed, status, contract.
- [ ] `artmind traces compare --baseline A,B --baselineVault <v1 path> --variant V1,V2,V3 [--grade]`.
  The baseline runs are read from the other vault's registry (read-only), and pairs are matched by
  question text, as now. Output adds a **per-section** count: a section is the `##` group of the
  questions file; the count is answered questions by grade band. Stdout keeps qids and counts only.
- [ ] Tests: the run command's dry run; the agent seam stubbed; the cross-vault read (two temp
  registries); the per-section counts.
- [ ] Commit `feat(benchmark): headless runs and a cross-vault comparison`.

## Task 4: §13 verification report

**Files:** `docs/schema-changelogs/p9/README.md` (template), and a small script or command if needed.

- [ ] One table per vault:
  - Old benchmark: per section, v1 vs v2. Pass: v2 within 2 answers of v1.
  - Acceptance questions: Musts answered in at least 2 of 3 runs, and no Must-not. banking uses
    Q201-Q216 from `docs/kg-extraction-study/acceptance/banking.md`. brain01 has no acceptance set (the
    journal set Q301-Q315 is in kgx_brain_a, private): copy it into the v2 vault's `benchmarking/` and
    run it there, recording counts only.
  - Extraction recall: `extraction check --sample 30` on v1, then on v2 with `--sampleFrom` the v1 run.
    Pass: v2 at least v1 on claims, roles and dates.
  - Drop log: `extraction drops`. Pass: no reason above 5 % without an explanation.
  - Cost and time: ingest wall time (job timestamps), calls (`llm_calls.log` lines in the window),
    estimated cost. Pass: at most 60 % of v1 (80 % with parts). The v1 numbers are the old ingest's job
    times if they are still in the registry, otherwise "not measured".
  - Views: each saved view, `views test` on v1 and on v2. Pass: v2 rows at least v1 rows.
- [ ] Commit the template.

## Task 5: banking_corpus v2 (real run)

- [ ] `vault new banking_corpus-v2 --githubOwner sdasanalytics`.
- [ ] Inside it, run `vault carry-over --from ~/artmind_vaults/banking_corpus`, dry run first.
- [ ] `vocabulary propose`, reviewed once. I accept clear entries and leave doubtful ones proposed,
  with a count report.
- [ ] Run the full ingest (`ingest sync` per mapped folder), then `embed-passages`,
  `catalogue refresh`, `insights refresh --noNarrate` and `mart build`.
- [ ] Run the benchmark 3 times on the old 36 questions, plus 3 times on Q201-Q216, and compare with
  the stored v1 runs.
- [ ] Fill the report (Task 4) for banking.
- [ ] **Stop and report to the user**, as decision 1 requires. Fix major issues in code, or in the
  vault's schema, before brain01. A fix that needs a re-ingest re-runs this task.
- [ ] Commit the report and any fixes. Push.

## Task 6: brain01 v2 and cutover (real run)

- [ ] Same steps as Task 5 with `brain01-v2`. The old benchmark is the 29-question file. The
  acceptance set is copied from kgx_brain_a. Report counts only.
- [ ] Cutover, after the user agrees to it: `vault sync` the notes changed in brain01 since the
  carry-over, stamp `cutover` in brain01's `data_model.yaml` (v1 then refuses writes, naming v2), and
  point `serve` and Obsidian at brain01-v2. The Obsidian step is the user's.
- [ ] Commit the brain01 report (counts only). Push.

## Task 7: docs, suite, push

- [ ] CLAUDE.md rows: data_model (version 2, successor, cutover), the `vault carry-over` command, the
  `benchmark` group, and the compare `--baselineVault` flag.
- [ ] `docs/INSTALL.md`: the v2 vault procedure, with a short version of spec §12.
- [ ] Roadmap P9 row: built, with per-vault results.
- [ ] Full suite and `just dev-test-cypher` against banking_corpus-v2 (0 rejected).
- [ ] Plugin fixtures: regenerate if any CLI JSON they cover changed.
- [ ] Push `worktree-kg-extraction-review`. Do not merge.

## Task 8 (proposed, not approved): the "documents but no vocabulary" signal

Status: proposed 2026-12-13 from a side chat; build only after the user approves.

The case: documents reach a vault (copied in by hand, or a domain the carry-over seeded nothing
into) and the domain has no vocabulary. Ingest still works: linking links nothing, every name is
document-scoped, and `vocabulary/promote.py` makes a name `pending` once a second document uses it.
Until then name variants stay apart per document, and nothing tells the user to run
`vocabulary propose`. Today `ingest sync` sets `next` only when entries are pending, the curate
skill only reviews pending entries, and neither the plugin nor the admin Curate tab has a
vocabulary surface.

- [ ] CLI: when a linking domain has no vocabulary file, or no accepted entries, and more than a few
  documents, `ingest sync` adds a warning and `next: artmind vocabulary propose --domain D --dryRun`.
  `vault doctor` and the `query catalogue` health part report the same fact.
- [ ] Plugin Curate row: a vocabulary part ("Vocabulary: not built (N documents) · M names to
  review"). "Propose names" runs the dry run first, shows calls, cost and that document text goes
  to the provider, and runs only after the user confirms. "Review names" opens the admin console at
  `?tab=curate&queue=vocabulary`. After an ingest, a notice while the vocabulary is still empty.
- [ ] Admin console: a Curate → Vocabulary pane with the pending list and accept, merge, rename,
  split and reject, each previewed with a dry run (like the same-as pane).
- [ ] Curate skill: a first-run check. If a domain has documents and no vocabulary, offer
  `propose` (cost, what is sent) before same-as work.
- [ ] Timing: the nudge fires only while the vocabulary is empty; afterwards auto-promotion keeps
  it current.
- [ ] Plugin fixtures: `ARTMIND_REGEN_PLUGIN_FIXTURES=1`, then `just obsidian-plugin-test`.

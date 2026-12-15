# P9 verification report

One section per v2 vault, built under plan
`docs/superpowers/plans/2026-12-13-schema-led-extraction-p9-rollout.md` (spec §13). Each vault is
compared with the v1 vault it replaces.

Privacy: scores, counts, shares, class and reason names only. Never document text, questions or
answers. banking_corpus is public, but its benchmark answers stay out of the repo except as scores.
brain01 is private: counts only.

## How each row is measured

| Check | Command | Pass |
|---|---|---|
| Old benchmark | `artmind benchmark run --questions benchmarking/<file> --runs 3`, then `artmind traces compare --baseline <v1 runs> --variant <one v2 run> --baselineVault <v1> --grade`, once per v2 run | per section, v2 within 2 answers of v1 |
| Acceptance | `artmind benchmark run --questions benchmarking/acceptance.md --runs 3`, graded against its Musts / Must-nots | each Must answered in ≥ 2 of 3 runs; no Must-not |
| Extraction recall | in v1: `artmind extraction check --domain D --sample 30`; in v2: the same with `--sampleFrom <v1 run>` | v2 ≥ v1 on claims, roles and dates |
| Drop log | `artmind extraction drops --domain D` (v2) | no reason above 5 % without an explanation |
| Cost and time | ingest job timestamps (registry), `llm_calls.log` lines in the ingest window, estimated cost | v2 ≤ 60 % of v1 (≤ 80 % with parts); v1 "not measured" when its jobs are gone |
| Views | `artmind views test <name>` in v1 and in v2, for each saved view | v2 rows ≥ v1 rows |

## banking_corpus → banking_corpus-v2

Status: run 2026-12-13. Vocabulary as decided (plan decision 7): 285 carried-over entries accepted,
146 aliases of wrong v1 merges split out as pending, 639 `propose` names pending, unreviewed.
v1 baseline runs: the stored classic runs of 2026-11-12 (`R1-banking-find2`), 11-14 and 11-21. All
runs graded by `traces compare --grade` with the same grader.

### Old benchmark (36 questions)

Correct answers per section; medians of the 3 runs on each side (per-run counts in brackets).

| Section | Questions | v1 correct | v2 correct (median of 3) | Δ | Pass |
|---|---|---|---|---|---|
| A. Baseline service and operations | 6 | 0 [0,0,0] | 2 [3,1,2] | +2 | yes |
| B. Time, authority, and supersession | 9 | 3 [3,2,3] | 5 [5,6,5] | +2 | yes |
| C. Conflicts, constraints, and evidence reconciliation | 6 | 2 [2,2,2] | 3 [3,2,3] | +1 | yes |
| D. Cross-cutting investigation, ownership, and governance | 10 | 2 [2,2,2] | 3 [5,3,3] | +1 | yes |
| E. Structured store + graph (hybrid) | 5 | 0 [0,1,0] | 1 [1,0,1] | +1 | yes |
| **All** | 36 | 7 [7,7,7] | 14 [17,12,14] | +7 | yes |

Must criteria met over the whole set: v1 164 / 158 / 156 of 214; v2 187 / 180 / 183 of 214. Wrong
answers: v1 0 / 0 / 1; v2 0 / 0 / 0.

### Acceptance (Q201-Q216)

No v1 run (the set was written for the v2 design). v2, 3 runs:

| Musts | Answered in ≥ 2 of 3 | Must-nots hit | Pass |
|---|---|---|---|
| 75 per run (75 / 73 / 75 met) | 16 of 16 questions correct in ≥ 2 runs (Q216 partial once) | 0 | yes |

### Extraction recall

`extraction check --sample 30`, seed 0. `--sampleFrom` matched no chunk: v1 and v2 cut the text
differently (see Findings), so each side scored its own sample.

| Domain | Sample | v1 claims | v2 claims | v1 roles | v2 roles | v1 dates | v2 dates | Pass |
|---|---|---|---|---|---|---|---|---|
| banking (family) | 30 chunks each (v1 288 claims, v2 1277) | 0.84 | 0.57 | 0.85 | 0.60 | 0.90 | 0.47 | **no** (not like for like) |

### Drop log

10,144 items; 127 dropped, 26 adjusted. No reason above 5 %.

| Reason | Items | Share | Documents | Explanation |
|---|---|---|---|---|
| bad_link | 87 | 0.86 % | 39 | under threshold |
| undeclared_relationship | 27 | 0.27 % | 15 | under threshold |
| downgraded | 24 | 0.24 % | 8 | adjusted, kept |
| span_missing | 5 | 0.05 % | 3 | under threshold |
| bad_class | 3 | 0.03 % | 2 | under threshold |
| unlinked_endpoint | 3 | 0.03 % | 1 | under threshold |
| not_admitted | 2 | 0.02 % | 2 | under threshold |
| undeclared_type | 2 | 0.02 % | 1 | adjusted, kept |

### Cost and time

| | Documents | Wall time | LLM calls | Est. cost (USD) |
|---|---|---|---|---|
| v1 | 63 + 5 tables | not measured (no ingest jobs left in the registry) | not measured | not measured |
| v2 | 63 + 5 tables | 84 min (`ingest sync`, 68 files, 0 failed) | 645 chat + 6,515 embedding; plus 114 `propose` | not measured |

### Views

v1 has no saved views; nothing to compare.

### Graph shape

Read-only Cypher over both graphs, 2026-12-14. "Edges" are `RELATES_TO` between entities.

| | v1 | v2 |
|---|---|---|
| Documents | 58 | 63 |
| Chunks | 1,406 | 122 |
| Entities | 6,753 | 3,030 |
| Entity edges | 11,676 | 3,364 |
| Entities per document (median / max) | 110 / 400 | 36 / 262 |
| Edges per entity (median / p90 / max) | 2 / 7 / 126 | 1 / 5 / 54 |
| Observations per entity (mean / max) | 1.42 / 42 | 1.39 / 17 |
| Entities in 2+ documents | 489 | 447 |
| Isolated entities | 311 | 379 |
| Largest connected component | 1,564 (23 %) | 952 (31 %) |
| Classes in use | 67 | 66 |
| Relationship types in use | 413 | 224 |
| `SAME_AS` edges | 24 | 0 |

- **Fewer entities, same cross-document core.** v2 has 45 % of v1's entities, but entities seen in
  more than one document fall only from 489 to 447. The loss is mostly single-document detail.
- **Part lists replace containment edges.** 1,233 of v2's 3,364 edges (37 %) are structural
  `HAS_MEMBER` from part lists (provision → provision 960, step → step 235). v1 wrote
  `CONTAINS` (policy → provision 712) and `FOLLOWED_BY` (step → step 361) instead. Without
  `HAS_MEMBER`, 1,754 v2 entities (58 %) have no relationship: 1,188 `POLICY_PROVISION`,
  332 `PROCESS_STEP`.
- **Class mix narrowed.** `POLICY_PROVISION` is 47 % of v2 entities (1,423; v1 756, 11 %). Classes
  v1 filled widely shrank: `BUSINESS_RULE`, `COMPLIANCE_OBLIGATION`, `BANKING_CONCEPT`,
  `DECISION_POINT`, `ACTION_ITEM`, `TEMPLATE_VARIABLE`. New in the top classes: `FEE`,
  `TERMS_CLAUSE`, `ESCALATION_LEVEL`, `AML_SCREENING`, `KYC_VERIFICATION`.
- **Sharper relationship types.** v1's top types were `CONTAINS` (1,253) and `RELATED_TO` (826);
  v2 has `RELATED_TO` 37 and specific types (`EXECUTED_BY`, `APPROVED_BY`, `IMPLEMENTS`,
  `CHARGED_ON`, `ESCALATED_TO`).
- **Identity moved to the vocabulary.** v1's `SAME_AS` edges became accepted vocabulary entries at
  carry-over, so v2 links names at extraction and has no `SAME_AS` edges.
- **Reading.** v2 trades breadth for precision. The provisions and steps with only part-list
  membership are its thinnest area and fit the lower claim recall above; a candidate for the
  improvement work after the brain01 results.

### Findings and fixes

- **Chunking differs.** v1: 1,530 chunks, median 337 characters. v2: 122 chunks, median 6,711
  characters. Not caused by this branch: v1 was chunked before section packing (master 1095d2a8,
  2026-10-25), and the machine config sets `ARTMIND_KG_CHUNK_SIZE=7500`. So the benchmark measures
  the new extraction and larger chunks together, and the recall check compares different chunks.
  **Chunk-size test (2026-12-14):** five documents (pricing guide, open-banking outcome note,
  product training manual, interest-rate schedule, change-of-address SOP) re-extracted in a scratch
  copy at `ARTMIND_KG_CHUNK_SIZE=1200` (66 chunks) and scored against the same documents at 7500
  (12 chunks), same schema, vocabulary, writer and judge:

  | Chunks | claims | roles | dates |
  |---|---|---|---|
  | 7500 (12) | 0.54 | 0.54 | 0.32 |
  | 1200 (66) | 0.56 | 0.62 | 0.52 |

  Small chunks lift dates by 20 points and roles by 8; claims barely move (0.54 → 0.56) and stay far
  below v1's 0.84. The worst document (the open-banking outcome note) stays at 1/10 → 3/12 claims.
  The same facts are missed at either size: version-history lines, the 2026-08-15 migration date,
  document status `Superseded`, competitor rates. So the claims gap is the schema (facts no
  declared class admits are never asked for); chunk size explains part of the dates gap.
- **Schema gap (banking).** Classes for document metadata and version history, dated milestones and
  exceptions, and competitor figures: `docs/schema-changelogs/p9/banking-document-facts.md`.
- **v1 same-as merges were often wrong.** 146 of the 285 carried groups joined different things
  (e.g. two rate tiers, a role and a person's name); those aliases were split out to pending
  entries before ingest.
- **Carry-over refused every `vault new` vault** (an empty registry counted as used). Fixed in
  a34c2714.

## kgx_story_sales → kgx_story_sales-v2

Status: run 2026-12-14. Public test vault: 10 sources in 5 domains (fiction, sales_collateral,
general, project_governance, technical_paper). Benchmarks: `benchmarking/fiction.md` (Q501-Q515)
and `benchmarking/sales_collateral.md` (Q601-Q615). These are byte-identical to
`docs/kg-extraction-study/acceptance/` in both vaults, and each question carries Musts and
Must-nots. All runs were graded by `traces compare --grade` with the same grader (claude-haiku-5-5;
grades cached, so each v1 run has one grade across the three compares).

### Plan

1. **v1 baseline, produced fresh.** The v1 registry had no benchmark runs, so the old code made
   them. A local worktree `p9-v1-baseline` (commit 2f07d950, never pushed) sits at tag
   `baseline/pre-schema-led-extraction` (= master 2e41940e). It carries only the headless benchmark
   harness, cherry-picked from 8632da81: `artmind/benchmark.py`, `traces/compare.py`, the
   `benchmark` group in `cli.py`, and the `benchmark run` entries in `cli_conventions.py`. No
   extraction or query code changed. Its harness and CLI-convention tests passed (150). The runs
   ran from inside the v1 vault with `uv run --project <p9-v1-baseline> artmind benchmark run
   --questions benchmarking/<file> --runs 3`, contract `classic`, backend `claude-sdk`. The agent's
   `artmind` resolved to that worktree's venv, and its skills were the vault's symlinks into
   master's `artmind/skills/`. The v1 graph and staging (bolt 7700) were used as they were: no
   re-ingest. The only writes to v1 were the benchmark records, and the `successor:` line that
   carry-over adds to its `data_model.yaml` (the old code reads only `version`).
2. **v2 vault, built by this branch** (`uv run --project <worktree>`, `ARTMIND_NO_PROXY=1`,
   `env -u ANTHROPIC_BASE_URL`):
   - `vault new kgx_story_sales-v2 --localOnly`: own local Neo4j (bolt 7704), no GitHub repo.
   - `vault carry-over --from` v1, dry run first: 12 files, packaged schemas, no vocabulary (v1 had
     no same-as groups).
   - A first `ingest sync`. `vocabulary propose` reads only converted text, and 9 of the 10 sources
     are pdf/pptx/docx.
   - `vocabulary propose` per domain, with proposals left pending (linking reads accepted and
     pending entries; as for banking_corpus-v2).
   - `ingest sync --reextract`, so that extraction runs with the vocabulary.
   - `catalogue refresh --domain` and `insights refresh --domain --noNarrate` for each domain. No
     mart is declared.
   - `benchmark run --runs 3` per file.

   Committed only to the v2 vault's local repo (3569ae7).
3. **Extraction checks:** `extraction check --sample 30` (seed 0) in both vaults, `extraction drops`
   in v2.
4. **Grading:** `traces compare --baseline <3 v1 runs> --baselineVault <v1> --variant <one v2 run>
   --questions <file> --grade --allowJudge`, once for each v2 run (`--variant` takes one run).

### Runs

| Set | v1 run ids (old code) | v2 run ids |
|---|---|---|
| fiction | ae12eb54, 4b4d1653, b0433c57 | 7249356f, 70c876d9, 86349317 |
| sales_collateral | 7a00129f, bd93d85e, 6d8e98ad | 724c0c35, 22cdff84, ff4acc5e |

### Benchmark (graded)

Correct answers; medians of 3 runs (per-run counts in brackets). No answer on either side was
graded wrong.

| Set | Questions | v1 correct | v2 correct | Δ | Pass (within 2) |
|---|---|---|---|---|---|
| fiction | 15 | 7 [6,7,7] | 8 [8,8,8] | +1 | yes |
| sales_collateral | 15 | 11 [11,12,10] | 12 [12,11,13] | +1 | yes |
| **All** | 30 | 18 | 20 | +2 | yes |

| Set | Musts met per run, v1 | Musts met per run, v2 | Must-not hits per run, v1 | Must-not hits per run, v2 | Correct in ≥ 2 of 3, v1 / v2 |
|---|---|---|---|---|---|
| fiction | 62 / 64 / 63 of 75 | 66 / 65 / 64 of 75 | 2 / 2 / 2 | 2 / 1 / 0 | 6 / 8 |
| sales_collateral | 85 / 85 / 88 of 93 | 89 / 90 / 91 of 93 | 3 / 0 / 5 | 1 / 2 / 0 | 12 / 12 |

v2 is ahead on every measure except one: sales_collateral questions correct in ≥ 2 of 3 runs are
equal. The fiction partials on both sides are mostly missing detail (ages, family relations),
not wrong facts. v2 never gets Q609 right (partial 3 of 3), while v1 always does. v2 always gets
Q512 and Q508 right, and v1 rarely does.

### Extraction recall

`extraction check --sample 30`, seed 0. Each domain has fewer than 30 chunks, so every chunk was
scored (28 per side; 0 failed). Chunking matches here, unlike banking: 15 of the 28 chunks have the
same text in both vaults. The like-for-like row re-weights the recorded per-chunk shares on those
15 chunks, with no new calls.

| Domain | Chunks | v1 claims | v2 claims | v1 roles | v2 roles | v1 dates | v2 dates |
|---|---|---|---|---|---|---|---|
| fiction | 8 | 0.60 | 0.59 | 0.71 | 0.63 | 0.14 | 0.16 |
| sales_collateral | 7 | 0.50 | 0.49 | 0.52 | 0.59 | 0.49 | 0.42 |
| general | 5 | 0.68 | 0.46 | 0.56 | 0.38 | 0.63 | 0.42 |
| project_governance | 2 | 0.72 | 0.72 | 0.91 | 0.77 | 0.79 | 0.64 |
| technical_paper | 6 | 0.54 | 0.45 | 0.47 | 0.40 | 0.10 | 0.29 |
| **Same-text chunks** | 15 | 0.60 | 0.57 | 0.73 | 0.64 | 0.41 | 0.39 |

Pass (v2 ≥ v1 on claims, roles and dates): **no**. Like for like, v2 is 3 points lower on claims,
9 on roles and 2 on dates. The domains are small (2-8 chunks; dates rest on 8-53 items), so a few
items move a share a lot.

### Drop log

1,197 items; 19 dropped, 3 adjusted. No reason above 5 %.

| Reason | Items | Share | Documents | Explanation |
|---|---|---|---|---|
| unlinked_endpoint | 9 | 0.75 % | 3 | under threshold |
| described_not_who | 4 | 0.33 % | 1 | under threshold |
| not_admitted | 3 | 0.25 % | 2 | under threshold |
| bad_link | 2 | 0.17 % | 2 | under threshold |
| undeclared_relationship | 1 | 0.08 % | 1 | under threshold |
| downgraded | 1 | 0.08 % | 1 | adjusted, kept |
| unstorable_value | 1 | 0.08 % | 1 | adjusted, kept |

### Cost and time

| | Documents | Ingest wall time | Benchmark cost (USD, per run) |
|---|---|---|---|
| v1 | 10 | not measured (old ingest) | fiction 5.14 / 5.89 / 5.83; sales 4.28 / 4.98 / 5.09 |
| v2 | 10 | 49 min first sync (with conversion) + 16 min `--reextract`; 10 / 10 ok both times | fiction 5.59 / 6.16 / 6.31; sales 4.17 / 5.28 / 5.30 |

### Views

v1 has no saved views; nothing to compare.

### Findings

- **Images over 5 MB lose their description.** In `general/Stock market investments.pptx`, 5 image
  descriptions failed because the provider (Bedrock through LiteLLM) rejects images over 5 MB
  (one was 7.7 MB). The deck was extracted without them. Not checked whether v1 had them.
- **The vocabulary warning shows with pending entries.** `ingest sync` warns that sales_collateral
  has "no vocabulary yet" while it holds 8 pending entries. The check counts only accepted
  entries, but linking also uses pending ones.
- **Single-document domains get no vocabulary.** fiction (one novel) got no entries from
  `propose`, because names must recur across documents.
- **The v1 baseline was made fresh**, with old code plus the cherry-picked harness. The other P9
  baselines are stored runs.

## brain01 → brain01-v2

Status: run 2026-12-14/15, benchmarked on a **patched** graph (see "Narrator links" below).
Private vault: counts, question ids and class names only. v1 baselines are the stored runs
8573bf4e, 68439594, f21999c5 (classic, claude-sdk, 2026-11-14/21). v2 runs: old set 9d5c1655,
03e9c4ef, e13feadc; acceptance e3db786c, 875ba563, e143d170. Vocabulary as reviewed by the user
before ingest (680 accepted, 79 rejected, 741 pending at the start).

### Narrator links (patched for this benchmark)

The vocabulary had no narrator entry. The narrator lives in the plan config
(`domains/plan/personal_journal.yaml`); `domain_config.narrator` falls back to it, but
`linking.candidates.build` reads only `vocab.narrator()`, and neither carry-over nor `propose`
writes the entry. So no call-1 prompt offered a narrator candidate, the model filed first-person
spans as `described` (1,240 of 1,250), the check refused them (`not_admitted`, 1,241) and every
role that pointed at them (`unlinked_endpoint`, 4,540 of 4,782). The narrator entity had 7 edges
(v1: about 10,200) and no HAPPENING had the narrator as a participant.

For the benchmark only, the graph was patched without LLM calls: the logged call-1 answers
(1,759 chunks) were replayed through `check_links` with a narrator candidate, first-person spans
linked to it, and only edges touching the narrator kept; each occasion end was matched to its
staged observation (same chunk, name; 4 ambiguous skipped). 4,052 `RELATES_TO` edges were MERGEd,
tagged `_patch: 'p9-narrator'` (PARTICIPATES_IN 3,645, ATTENDED 136, HAS_PLAN 117, ORGANISED 67,
WITNESSES 55, other 33); 4,052 of 6,405 happenings now have the narrator. Staging is unchanged,
so the extraction check and drop log below describe the unpatched extraction, and a re-extract
replaces the patch. A real re-extract gives the model the candidate, which can change other
answers too, so scores on the patched graph may differ slightly from it.

### Old benchmark (29 questions)

| Section | Questions | v1 correct | v2 correct (median of 3) | Δ | Pass |
|---|---|---|---|---|---|
| All | 29 | 7 [9, 7, 5] | 9 [11, 9, 8] | +2 | yes |

| | v1 per run | v2 per run |
|---|---|---|
| Musts met | 132/171, 124/171, 119/173 | 146/173, 141/169, 151/177 |
| Wrong | 0, 1, 0 | 0, 0, 0 |
| Ungraded | 1, 1, 1 | 1, 1, 0 |

Questions where v2 is correct in at least 2 more of 3 runs: Q07, Q17, Q18, Q21, Q22. Where v1
is: Q16, Q28.

### Acceptance (journal set, 15 questions)

| Musts | Answered in ≥ 2 of 3 | Must-nots hit | Pass |
|---|---|---|---|
| 66 | 53 | 0 / 1 / 0 | no |

Correct per run 8 / 7 / 10; wrong 1 / 1 / 0 (Q312 each time it is wrong). The misses gather in
two questions:
- **Q312** (overnight trips per year): misses its 4 count Musts in all 3 runs. The mart
  `whole_trip` table has 0 rows in v2 (v1: 167): the trip rule reads LOCATION `place_type`
  against `home.away_place_types`, and the v2 journal schema no longer declares `place_type`
  (P8b moved it to `type_examples`, which extraction left empty on all 2,357 LOCATION
  observations). The agent counts trips from text and over-counts.
- **Q307** (plans that did not happen): 3-5 of 6 Musts missed per run. Note 12's path was PLAN
  `status` free text; v2 PLAN is an occasion with closed types, and no failed-plan type or
  property is read for it.

### Extraction recall

`extraction check --sample 30`, seed 0, each side its own chunks (v1 2,091 chunks, v2 1,759; only
1 of v1's 30 sampled chunks has the same text in v2, so no like-for-like row).

| Domain | Sample | v1 claims | v2 claims | v1 roles | v2 roles | v1 dates | v2 dates | Pass |
|---|---|---|---|---|---|---|---|---|
| personal_journal | 30 / 30 | 0.92 | 0.88 | 0.96 | 0.94 | 0.88 | 0.92 | no (claims, roles) |

v2 is 4 points lower on claims and 2 on roles, 4 higher on dates; all within a few items on 30
chunks. The v2 check reads unpatched staging, so the missing narrator roles count against it.

### Drop log

58,212 items; 7,037 dropped, 30 adjusted.

| Reason | Items | Share | Documents | Explanation |
|---|---|---|---|---|
| unlinked_endpoint | 4,782 | 8.2 % | 1,309 | **over threshold**: 4,540 in the documents with a first-person `not_admitted`; the missing narrator entry (above) |
| not_admitted | 1,247 | 2.1 % | 1,241 | 1,241 are first-person spans, same cause |
| bad_link | 296 | 0.5 % | 258 | under threshold |
| undeclared_relationship | 291 | 0.5 % | 202 | under threshold |
| bad_class | 247 | 0.4 % | 63 | under threshold |
| ambiguous_relationship | 83 | 0.1 % | 78 | under threshold |
| described_not_who | 48 | 0.1 % | 44 | under threshold |
| span_missing | 43 | 0.1 % | 40 | under threshold |
| downgraded | 30 | 0.1 % | 25 | adjusted, kept |

Without the first-person drops the remaining reasons total about 1,250 (2.1 %).

### Cost and time

| | Documents | Wall time | LLM calls | Est. cost (USD) |
|---|---|---|---|---|
| v1 | 1,734 | not measured (no ingest jobs left in the registry) | not measured | not measured |
| v2 | 1,756 (0 failed) | 14.3 h (`ingest sync`, one file at a time) | 7,174 chat + 22,580 embedding; plus 99 `propose` | not measured |

### Views

| View | v1 rows | v2 rows | Pass |
|---|---|---|---|
| meetings_in_range (2023-2026) | 829 | 0 | no |
| trips_by_year | not run (needs `place`) | not run | — |

Both views name v1 classes (`EVENT`, `ACTIVITY`) or v1 predicates (`WENT_TO` through
`ASSERTS_RELATION`); v2 has one HAPPENING class. They need porting (`docs/schema-port-guide.md`),
as the mart declaration was.

### Graph shape

| | v1 | v2 (before the patch) |
|---|---|---|
| Documents | 1,734 | 1,756 |
| Chunks | 2,091 | 1,759 |
| Entities | 10,076 | 9,578 |
| Entity edges | 20,482 | 16,355 |
| Entities per document (median / max) | 9 / 82 | 9 / 46 |
| Edges per entity (median / p90 / max) | 2 / 5 / 9,102 | 2 / 5 / 976 |
| Observations per entity (mean / max) | 1.95 / 2,035 | 1.80 / 378 |
| Entities in 2+ documents | 1,067 | 1,103 |
| Isolated entities | 433 | 634 |
| Largest connected component | 9,591 (95 %) | 8,240 (86 %) |
| Classes in use | 11 | 8 |
| Relationship types in use | 160 | 49 |

- **Same size, fewer kinds.** Entities fall 5 %; EVENT (2,833) and ACTIVITY (2,417) become one
  HAPPENING class (6,405); IDEA 508 → 166, EMOTION 320 → 12 (a category class now), OBJECT
  864 → 452, PLAN 514 → 281; PERSON, LOCATION and ORGANIZATION change little.
- **Relationship types 160 → 49**, from the closed role vocabulary. v1's top types were
  PARTICIPATES_IN, PERFORMS, WENT_TO, SPENDS_TIME_WITH; v2's are PARTICIPATES_IN, OCCURS_AT,
  FOLLOWS_FROM (1,500, new: happening → happening), INVOLVES, IS_AFFECTED_BY, ABOUT_IDEA.
- **The narrator hub** (v1 max degree 9,102, the narrator) is the missing piece in v2 (max 976);
  the patch adds it back, with 4,052 edges.
- **Cross-document identity grew** slightly (1,067 → 1,103 entities in 2+ documents).

### Cutover

Not done. Needs the user's agreement (plan Task 6), and the narrator fix and the user's schema
and vocabulary work (IDEA narrowed, PROJECT added) first, then a re-extract.

### Findings and fixes

- **Narrator entry missing from the vocabulary** (above). Fix in code: carry-over or the first
  `propose` writes an accepted narrator entry from the plan config's narrator, or
  `linking.candidates.build` falls back to `domain_config.narrator`. Not yet built.
- **LOCATION `place_type` dropped by P8b** breaks the mart trip rule (Q312). Either declare the
  property again or make the rule read LOCATION `type` and fill `type_examples` at extraction.
- **Saved views and the mart declaration need porting** to v2 classes; the mart was ported by hand
  before ingest, the two views were not.
- **PLAN outcome** (Q307): a closed type or property for "did not happen" (cancelled, postponed,
  on hold) would make it answerable from the graph.

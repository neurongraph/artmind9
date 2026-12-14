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
| Old benchmark | `artmind benchmark run --questions benchmarking/<file> --runs 3`, then `artmind traces compare --baseline <v1 runs> --variant <v2 runs> --baselineVault <v1> --grade` | per section, v2 within 2 answers of v1 |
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

## brain01 → brain01-v2

Status: not run. Counts only.

### Old benchmark (29 questions)

| Section | Questions | v1 correct | v2 correct (median of 3) | Δ | Pass |
|---|---|---|---|---|---|

### Acceptance (journal set, 15 questions)

| Musts | Answered in ≥ 2 of 3 | Must-nots hit | Pass |
|---|---|---|---|

### Extraction recall

| Domain | Sample | v1 claims | v2 claims | v1 roles | v2 roles | v1 dates | v2 dates | Pass |
|---|---|---|---|---|---|---|---|---|

### Drop log

| Reason | Items | Share | Documents | Explanation |
|---|---|---|---|---|

### Cost and time

| | Documents | Wall time | LLM calls | Est. cost (USD) |
|---|---|---|---|---|
| v1 | | | | |
| v2 | | | | |

### Views

| View | v1 rows | v2 rows | Pass |
|---|---|---|---|

### Cutover

Not done. Needs the user's agreement (plan Task 6).

### Findings and fixes

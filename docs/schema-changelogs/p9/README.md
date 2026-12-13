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

Status: not run.

### Old benchmark (36 questions)

| Section | Questions | v1 correct | v2 correct (median of 3) | Δ | Pass |
|---|---|---|---|---|---|

### Acceptance (Q201-Q216)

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

### Findings and fixes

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

# 10 — Banking pilot: today's pipeline vs closed task vs chunks only

2026-12-10. Experiment only; nothing committed. The banking corpus is public, so names and question
titles appear here. Pilot vaults are `--localOnly` and never pushed.

## Arms

Arm letters do **not** mean the same as in the brain01 pilot (note 08):

| Arm | Brain01 pilot (note 08) | Banking pilot (this note) |
|---|---|---|
| A | today's pipeline | today's pipeline (installed master code) |
| B | closed task, reviewed vocabulary | closed task, proposed vocabulary (639 entries) |
| C | closed task, proposed vocabulary | chunks only (`graph_extraction: false`) |

So the brain01 pilot compared vocabularies; this pilot is the first to compare a graph with no graph.

| Arm | Vault | Neo4j |
|---|---|---|
| A | `kgx_bank_a` | :7697 |
| B | `kgx_bank_b` | :7698 |
| C | `kgx_bank_c` | :7699 |

Each vault got a copy of banking_corpus's 63 markdown documents, 5 csv tables and the tables README,
the domain config (8 `banking.*` schemas, metadata, mart, topic plans), the vault mappings and
`questions.md` as `benchmarking/pilot_questions.md` (36 questions). Arm C's copy prepends
`graph_extraction: false` to each `banking.*` schema. Arm B runs the worktree code with
`ARTMIND_EXPERIMENT_CLOSED=<vocab>`; A and C run master.

### Arm B's vocabulary

The note-09 proposal re-grouped from the cached raw answers (no LLM calls) with fixes 1–2 applied
(`vocab_propose_banking.py --guards --institution "FirstUK Bank|FirstUK=ORGANIZATIONAL_UNIT"`):

- `is_value`: a form with £, $, € or % and at most one word of 3+ letters outside the value words is
  dropped (the first version dropped whole names containing %, e.g. a product with a rate in its name).
- `bad_form`: wiki-links, values, deictic first words (this/that/these/those), generic heads, bare
  `tier|level|band|grade|step|stage|phase|scenario N`, numeric-only forms.
- `gkey`: union-find key treats hyphens as spaces and singularises the last word (> 4 chars, ends in
  s but not ss).
- The institution entry is added unless an entry already carries the name.

Without `--guards` the re-run reproduces note 09's 659 entries exactly. With them: 639 entries,
143 forms dropped. The AML and Complaint Handling policies split; Fixed Rate Bonds merged with
Fixed-Rate Bond; FirstUK Bank added; the "Scenario N" headings gone. Most rate entries fell below
df 2 (INTEREST_RATE_TIER 7 → 1): values had been inflating their df. The vocabulary spans 8 schemas,
so `closed_task.py` now offers only candidates of the chunk schema's classes (`_candidates(...,
classes)`), which replaces note 09's "load per domain" advice.

## Ingest

| Arm | Files OK | Time | Notes |
|---|---|---|---|
| A | 68/68 | 259 min | Haiku 5.5 rejects `temperature=0`, so A's extraction is not reproducible; schema gap: "dropped nested-object property `response_time`" |
| B | 68/68 | 126 min | 122 chunks: 1,931 linked, 186 new, 3 weak links, 8 dropped, 0 role_new; 3,103 candidates offered |
| C | 68/68 | 11 min | no LLM extraction; chunks, passages, summaries |

**Chunk sizes differ from banking_corpus.** The pilot vaults have 122 chunks (median 6,711 chars);
banking_corpus has 1,530 staged chunks (median 337 chars; 1,406 current DocChunk nodes), staged before section packing (commit
1095d2a8, 2026-10-25) and with `ARTMIND_KG_CHUNK_SIZE=7500` now. Fair between the three arms, but the
scores below are **not comparable with earlier banking_corpus benchmarks**.

## Shape (staging, all 63 documents)

| | banking_corpus | A | B | C |
|---|---|---|---|---|
| Observations | 10,648 | 4,198 | 2,120 | 0 |
| Entity keys | 7,493 | 3,315 | 910 | 0 |
| Classes used | 67 | 65 | 62 | 0 |
| Keys seen once | 86 % | 85 % | 51 % | — |
| Relations | 13,256 | 6,634 | 451 | 0 |
| Relation types | 429 | 382 | 97 | 0 |
| Generated text ÷ source | 8.0× | 3.4× | 0.3× | 0 |

B's graph has a quarter of A's entity keys and a fifteenth of its relations; half of B's keys recur,
against 15 % of A's. banking_corpus is larger than A mostly because of its small chunks (more
extraction calls over the same text).

### No supersession data in any arm

banking_corpus's graph has 5 SUPERSEDES edges (5 DocumentHistory nodes, 58 current documents),
76 CONFLICTS_WITH and 24 SAME_AS. All 5 supersessions are curation records with `detected_by:
adjudicator`: they came from the post-ingest refinement step, which also wrote 87 adjudicated
conflicts and 564 syntheses. **None of the pilot vaults was refined**: each has 63 current
documents, no SUPERSEDES, no DocumentHistory, no CONFLICTS_WITH, no SAME_AS. A and B carry only the
property-level `Conflict` nodes the projection makes (520 and 464).

So the benchmark's time/supersession and conflict sections ran with no supersession machinery in any
arm; the agent had to find the newer document from the text alone.

## Benchmark

3 runs per arm × 36 questions = 108 answers per arm; all turns `done`, none errored. Graded with
`traces compare --grade` (correct = 1, partial = 0.5).

| Arm | Score | Correct | Partial | Wrong | Mean answer time |
|---|---|---|---|---|---|
| A | 0.648 | 32 | 76 | 0 | 45 s |
| B | 0.639 | 31 | 76 | 1 | 33 s |
| C | 0.644 | 31 | 77 | 0 | 34 s |

By section (answers per arm in brackets):

| Section | A | B | C |
|---|---|---|---|
| A. Baseline service and operations (18) | 0.556 | 0.556 | 0.639 |
| B. Time, authority and supersession (27) | 0.741 | 0.722 | 0.741 |
| C. Conflicts and evidence reconciliation (18) | 0.722 | 0.694 | 0.694 |
| D. Cross-cutting investigation and governance (30) | 0.633 | 0.633 | 0.600 |
| E. Structured store + graph (15) | 0.533 | 0.533 | 0.500 |

Every gap is 1–2 answers: noise at 3 runs. 17 questions were partial in all 9 runs (Q01, Q06, Q09,
Q11, Q15–Q18, Q20–Q23, Q25, Q27, Q32, Q33, Q35): no arm answers them fully, so their limit is in
retrieval, the agent or the question's breadth, not extraction. B's one wrong answer is Q36 in one run.

## Refined re-run: supersessions and adjudicated conflicts (2026-12-10)

**Supersessions.** `ingest detect-supersession` (no LLM) on every `banking.*` domain found the same 5
pairs banking_corpus has, in every arm including chunks only: the documents declare them (4 by
"Supersession Notice" / metadata rows, 1 by title family). In banking_corpus 2 of the 5 had been
recorded by the adjudicator; the declarations cover all 5. Each arm now has 58 current documents and
5 DocumentHistory.

**Conflicts.** `ingest detect-conflicts` on A and B, mirroring banking_corpus: each domain alone
(intra-domain pairs), then all 8 together (cross-domain), default caps (200 pairs, 0.75 similarity);
dry run to a file, then `--fromFile`, so each pair is judged once. About 75 min per arm.

| | A | B |
|---|---|---|
| conflicting_claims | 55 | 13 |
| same_entity_consistent (review queue only, not merged) | 1,029 | 356 |
| superseded verdicts | 2 | 2 |
| CONFLICTS_WITH edges after | 108 | 30 |
| adjudicator supersessions applied | 1 (wrong) | 2 (both wrong) |

**The adjudicator's supersessions were wrong.** A and B both retired `policy_aml.md` under
`policy_customer_identification_v2.md`; B also retired `product_pricing_guide_2026.md`
(banking.products) under `interest_rate_schedule_2026_03.md` (banking.reference). Neither is a newer
version of the other: they share a topic. A retired document leaves vector search, so both were undone
before benchmarking (A and B back to the 5 declared). Its same-entity verdicts are over-eager too
(e.g. Proceeds of Crime Act 2002 with Terrorism Act 2000).

**artmind gap: a cross-domain supersession cannot be undone from the CLI.** `ingest unsupersede`
resolves both names inside one `--domain`, so the adjudicator's cross-domain record fails from either
side. Undone by id through `temporal.unapply_supersession` (`scripts/bank_unsupersede_ids.py`); that
path also skips the embedding sweep for multi-domain restores (`embed-passages` afterwards: nothing
needed).

**Benchmark: sections B and C only** (15 questions, `pilot_questions_bc.md`), 3 runs per arm, 45
answers each, all turns done:

| Arm | Before refinement (same 15) | After | Change |
|---|---|---|---|
| A: today's pipeline | 0.733 | 0.700 | −0.033 |
| B: closed task | 0.711 | 0.678 | −0.033 |
| C: chunks only | 0.722 | 0.744 | +0.022 |

Refinement helped no arm. Per-question swings are as large as the arm differences and run both ways
with no change to the graph that could explain them: C's Q12 went 3/0/0 → 1/2/0 and Q26 2/1/0 →
3/0/0 with only five supersessions added; B's Q07 3/0/0 → 0/3/0. With 3 runs, a ±0.04 change on 45
answers is noise. B's two wrong answers (Q15, account closure with an open fraud investigation) say
no rule bars closure: the account-closure SOP's precondition was not retrieved, not a conflict misread.
Q09, Q11, Q16, Q25, Q27 stay partial in all 18 runs (before and after, every arm).

## Verdict

- On this benchmark the entity graph does not pay for itself: today's pipeline takes 23× the ingest
  time of chunks only and makes answers about 30 % slower, for the same score. The closed task halves
  A's ingest time and keeps the same score with a far smaller graph.
- With supersessions (all arms) and adjudicated conflicts (A, B) in place, the supersession and
  conflict sections still do not separate the arms: A 0.700, B 0.678, C 0.744. Supersession here is
  declared by the documents and needs no entity graph; the adjudicated conflicts did not help, and the
  adjudicator's own supersessions were wrong and had to be undone.
- Together with note 08 (brain01: A 0.762, B 0.774, C 0.780): the closed task with a proposed
  vocabulary matches today's pipeline on both corpora at a fraction of the cost.

## Open

1. ~~Refine A and B, re-run sections B and C~~ done (above): no gain in any arm.
2. artmind fixes found here: `ingest unsupersede` across domains; the adjudicator's `superseded`
   verdict retiring a document that is not a version of the other (require a shared title family or
   a declaration, or make it a proposal for review instead of applying it).
3. Questions a graph should win and chunks cannot: counts and lists over entities, multi-hop chains,
   "every X that Y". The 36 questions have few of these.
4. The 17 always-partial questions: look at one trace each to see what the answers miss.
5. A's `response_time` nested-object property: a schema gap, not a pilot result.

## Files

Scratchpad `/private/tmp/claude-501/s/449199334035/scratchpad/` (a reboot can clear it):
`pilot_bench.py` (`PILOT=bank`), `pilot_bank/bench_runs.json` (run ids), `bank/` (copy, ingest,
vocabulary wrapper, probes, logs, `report_all.txt`). The scripts worth keeping are copied into
`scripts/` (see its README).

# 11 — Does the lean graph regress any function? (banking, A vs B)

2026-12-10. Experiment only; nothing committed. Banking corpus is public. Vaults `kgx_bank_a` (today's
pipeline) and `kgx_bank_b` (closed task + proposed vocabulary) after refinement (note 10: 5 declared
supersessions in both, adjudicated conflicts, wrong adjudicator supersessions undone). Every probe is
read-only and makes no LLM call.

## Why the benchmark could not see it

The benchmark agent hardly reads the entity graph. Per arm, about 470 `artmind` calls over 108 answers:
survey ~180, orient ~170, find ~140, `graph pattern10` ~80, chunks/vector-text ~40, text2sql ~20;
entity-resolve, pattern1 and pattern7 together fewer than 5. `survey`, `find`, `chunks` and
`vector-text` rank passages and summaries; `pattern10` returns the document's **chunk text** (same
28,082 chars for the complaints policy v2.0 in A, B and C), not entity facts. So the scores in notes 08
and 10 measure retrieval over text, and the earlier guess that B's Q07 drop came from its thin graph
is wrong: B's agent had the same text in front of it (note 10, Q07 traces).

## Scenarios and outcome

| Scenario (feature) | Depends on entity graph | A | B | Outcome |
|---|---|---|---|---|
| Text retrieval (survey, find, vector-text, chunks, pattern10) | no | — | — | same |
| Supersession, document history | no (document level) | 5 / 58 current | 5 / 58 current | same |
| Structured tables (text2sql, db) | no | — | — | same |
| Find a named thing (entity-resolve, 40 names from the expected answers) | yes | 34 / 40 | 30 / 40 | **regress**: B lacks Incident Commander, Fiona MacLeod, Fee Dispute, Risk Appetite Statement; B finds none A lacks |
| One thing, one entity (exact-name entities for the 40 names) | yes | 97 | 65 | **gain**: fewer splits; documents per entity median 3 vs 1.5 |
| Lists (entity-listing) | yes | longer, duplicated ("Fixed Rate Bond/Bonds/Fixed-Rate Bond") | canonical, shorter | mixed: B misses items (systems, Business Continuity Plan, Incident Response Plan, Data Retention Policy) and lists filenames as policies (`policy_aml`) |
| Relationships (entity-context connections, 30-34 found names) | yes | median 9.5 | median 2; 10 with none | **regress** |
| Who owns document X (63 metadata Owner rows) | yes | 49 (34 as a relation) | 42 (24 as a relation) | **regress** |
| Declared properties (property-audit, 839 declared keys) | yes | 660 keys used, 14,036 values | 574 keys, 6,266 values | **regress** in volume; per observation the same (3.3 vs 3.0) |
| Rule-like things (POLICY_PROVISION, PROCESS_STEP, CONTROL_MEASURE, COMPLIANCE_OBLIGATION, METRIC_TARGET, DECISION_POINT) | yes | 237/218/148/110/115/78 | 17/44/31/8/20/14 | **regress** (7-32 % kept) |
| Happenings (`query happenings` fraud/payment/audit/complaint) | yes | 6/7/11/1 | 0/0/0/0 | **regress**: B's occasions are named by their type label |
| Mart (`mart build --dryRun`) | yes | happening 65, mention 411, dim_type 44 | 6, 116, 5 | **regress** |
| Entity descriptions | yes | present | none (by design) | expected; answers read chunks |
| Insights, views | yes | not configured for banking | — | untested |

## Root causes (all in the closed task, all fixable)

1. **Coverage is capped by the vocabulary.** B's entity count per class tracks the vocabulary's entries
   for that class (POLICY_PROVISION 17 entries → 17 entities, COMPLIANCE_OBLIGATION 8 → 8, classes
   with 0 entries → near 0; a class can exceed its entries only where one entry is linked in several
   domains). NEW is rare: 186 NEW against 1,931 links over 122 chunks. The prompt allows NEW only
   for "a proper name or a specific named thing, not ... a generic noun", and the code accepts NEW only
   for `identity: name` classes. Things that are described rather than named (provisions, steps,
   controls, obligations, targets) are therefore dropped unless the vocabulary already holds them.
   Note 09 item 7 flagged these classes.
2. **Occasions have no name.** The prompt asks an occasion for class, type, date, who and where; the
   code names it by its type, so every "detection" is called `detection` and term search finds none.
   The brain01 pilot never tested happenings, so this probably applies there too.
3. **Few relationships.** 451 relations against 6,634; median connections 2 vs 9.5. The closed task
   states facts with declared predicates only, from linked mentions only, so a relation needs both
   ends linked.
4. Smaller: filenames in the vocabulary (`policy_aml`) become POLICY entities; 4 of 40 named things
   are missing because the proposal kept only df ≥ 2 and the closed task did not add them as NEW.

## What this means

The lean graph keeps everything the agent uses today: retrieval, history, supersession and tables are
the same, and the benchmark scores match. It regresses the features that read entities directly:
lists, relationships, rule-like facts, happenings and the mart. None of those is exercised by the
current benchmarks, so their loss would not show in a score until someone asks for them.

The fixes keep the cost gain:

- **Described and occasion classes go to the open extractor; named classes stay closed.** The
  closed task's value is identity (stable names, fewer splits), which matters only for named classes.
  Rule-like and occasion classes are per-document by nature and gain nothing from a vocabulary.
- **Occasions carry a short name** (what happened), as A's do.
- **Allow NEW for named things the vocabulary missed** (a named role or plan in one document), with
  the existing class check.
- **Drop filename forms** from the vocabulary proposal.

The cost of the hybrid lies between A and B: the six rule-like classes alone are 906 of A's 3,073
entities (29 %), and the occasion classes add more, so it gives back part of B's speed. That has to be
measured, not assumed.

## A deterministic alternative for rule-like classes (2026-12-10)

Sending rule-like classes back to the open extractor would bring back the instability the closed task
removed. Check: where do A's 1,377 rule-like observations (POLICY_PROVISION, PROCESS_STEP,
CONTROL_MEASURE, BUSINESS_RULE, METRIC_TARGET, RISK_METRIC, COMPLIANCE_OBLIGATION, DECISION_POINT,
ESCALATION_LEVEL, ELIGIBILITY_RULE) come from? For each, the structural unit of its chunk holding at
least 60 % of its name's words (`scripts/bank_structure_probe.py`):

| Unit | Observations | Share |
|---|---|---|
| list item (numbered or bulleted) | 432 | 31 % |
| heading | 124 | 9 % |
| table row | 119 | 9 % |
| prose sentence only | 160 | 12 % |
| no unit holds the name | 542 | 39 % |

- **About half sit in document structure.** PROCESS_STEP is mostly headings and list items, METRIC_TARGET
  mostly table rows, CONTROL_MEASURE and BUSINESS_RULE mostly list items.
- **39 % have names the text does not hold**: the open extractor coined a label ("Fraud Loss Tolerance").
  These are the unstable part, the thing to avoid rather than recover.
- Structure over-supplies: the chunks hold 7,423 list items, 1,900 headings and 1,856 table rows, far
  more than there are rules. Candidates need a filter.

**Structure-anchored closed task** (proposal, unbuilt):

1. **Candidates from structure, in code**: every heading section, list item and table row of a chunk,
   plus prose sentences that state a rule (a modal such as must/shall/may only/required, or a figure,
   period or amount). Deterministic, no LLM.
2. **Identity from position, in code**: document reference (`COM-POL-006`) + header path + item number
   or the row's first cell. Stable across runs; across versions, matched by text similarity, as
   supersession already pairs versions.
3. **The LLM only classifies and fills**: per chunk, the numbered units go out with the rule-like
   classes' descriptions; for each the model returns a class or `none`, plus the class's declared
   properties from that unit's text. It names nothing: the name is the unit's own heading, leading
   phrase or first cell. Mentions of named things inside a unit link through the closed task's
   vocabulary as now, which gives the relations (owner, performed by, applies to).
4. **Tables with a recognisable header** (threshold, limit, approver, deadline columns) can skip the LLM:
   a markdown-table mapping like `table2graph`'s, from the schema.

Cost is one call per chunk, as the closed task's. What it gives up: a rule stated only across several
sentences of prose becomes one sentence unit or none, and the coined summary names go. Test before
building: run-to-run agreement of the class choice, recall of the mart's `type` families
(limit / authority / obligation), and the banking benchmark sections that ask for thresholds and
approvers.

Also worth asking first: does anything need these as entities? Text retrieval answers the rule
questions today. The consumers are the mart (mention facts, `dim_type`) and listing questions ("all
approval thresholds"); both could read structure-anchored units directly.

## How the mart reads mentions, and what it gets (2026-12-10)

`mart/graph.py mentions()` reads every observation of the declaration's `facts: mention:` classes, one
row per observation: id, entity key, class, `_valid_from`, the observation's `type`, doc and chunk ids,
and `sentence` (first context line). `mart/tables.py assemble()` adds `type_family` from the
declaration's `type.families` (or a reviewed record) and writes `fact_mention`; the text2sql metadata
says to count trends there. No LLM. Assembled in memory (`scripts/bank_mention_rows.py`):

| | Banking A | Banking B | Journal A | Journal C |
|---|---|---|---|---|
| Mention rows | 411 | 116 | 722 | 319 |
| Rows without a type | 0 | 116 | 0 | 84 (EMOTION) |
| Rows in a declared family | 79 (19 %) | 0 | 364 (50 %) | 173 (54 %) |
| Rows with a sentence | 411 | 116 | 722 | 231 |
| Distinct things | 382 | 59 | 681 | 253 |

- Banking's mention facts underdeliver even in A: 81 % of rows carry a type outside the declared
  families, and some families are wrong (the AML Policy itself as an "obligation" BUSINESS_RULE).
- A's `sentence` is usually the structural unit already: a list item, a bold heading, a reference line.
- B gives banking's mart nothing usable: named-class entities get no `type`, so no row has a family.
- A structure unit supplies every field `mentions()` reads; only `type` needs judgement, and a closed
  choice from the class's declared list would put every row in a family.

## Test this before formalising

A graph-feature check set, run read-only against A and any new arm, so a regression shows without the
benchmark: the 40-name resolve probe, the 63 ownership facts, per-class counts, property-audit totals,
happenings for 5 terms, mart dry-run rows, and the three entity lists. Scripts:
`scripts/bank_entity_probe.py`, `bank_owner_probe.py`, `bank_prop_audit.py`, `bank_class_counts.py`,
`bank_list_probe.py`, `bank_occ_names.py`, `bank_run_in_arms.sh`. A few benchmark questions that need
the graph (lists, counts over entities, who-owns, what happened when) would make the benchmark see it too.

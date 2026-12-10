# 13. Why the closed task states so few relationships (register E6)

<!-- Meant for docs/kg-extraction-study/13-relations-cause.md; written here because this session may not
write into the study worktree. Move it there as is. -->

2026-12-10. Evidence only, no fix. Counts, class and predicate names only (the journal vault is private).

**Question.** The closed task (`artmind/experiments/closed_task.py`) stages far fewer relationships than
today's pipeline. Where are they lost: prompt, code, or fewer endpoints?

**Data.** Staged `relationships.json` / `observations.json` of the four pilot vaults (`EXTRACTED_FROM` edges
not counted), and the raw closed-task answers in each closed vault's `logs/llm_calls.log` (one answer per
chunk). `logs/extraction-debug/` holds nothing for the closed task, because the call does not go through
`_step`. Every logged answer was replayed through the validation in `closed_task.extract`, with the vocabulary
used at ingest and the vault's schemas, and each dropped fact was given a reason. The staged counts are
slightly above the graph counts quoted before (journal 2,702 / 898 staged vs 2,592 / 796 in the graph).

| | banking A | banking B (closed) | journal A | journal C (closed) |
|---|---:|---:|---:|---:|
| chunks | 122 | 122 | 129 | 129 |
| entity observations | 4,198 | 2,120 | 1,911 | 1,280 |
| of which occasions | 181 | 27 | 681 | 245 |
| relations (staged) | 6,634 | 451 | 2,702 | 898 |
| relations per observation | 1.58 | 0.21 | 1.41 | 0.70 |
| model | haiku-5-5 | haiku-5-5 | haiku-5-5 | haiku-5-5 |

## 1. The code drops almost nothing

Replaying the logged answers (banking 122 chunks, journal 129, all parsed, none cut off: the longest answer
is 3,682 / 2,275 characters):

| stage | banking B | journal C |
|---|---:|---:|
| facts the model wrote | 430 | 295 |
| dropped: endpoint missing (mention rejected) | 0 | 4 (NEW mention given an occasion class) |
| dropped: predicate not declared for the pair | 8 (declared for another pair) | 0 |
| **facts kept** | **422** | **291** |
| occasion participant/place edges the model wrote | 31 | 621 |
| dropped: no predicate declared for the pair | 2 | 14 |
| **occasion edges kept** | **29** | **607** |
| **total kept = staged** | **451** | **898** |

Mentions: banking 2,117 written, 2,117 kept (3 weak links fell back to NEW); journal 966 written, 955 kept
(10 NEW mentions with an occasion class, 1 span not in the text). No occasion and no label was rejected.
Nothing is lost after extraction either: staged relations equal the replayed kept counts exactly. The
`identity: name` gate (line ~264), `_filter_valid_items`, id rewriting, observations and projection drop nothing.

Code accounts for 10 of the 6,183 lost banking relations and 18 of the 1,804 lost journal ones.

The predicate filter would not matter even if the model tried: 96 % of arm A's banking relations
(6,385 / 6,634) and 98.5 % of the journal's (2,662 / 2,702) already use a predicate declared for their
class pair. Only 9 banking A relations use an undeclared predicate.

## 2. The model states far fewer facts per entity (the prompt)

Most relations lost are between named entities. The number of relations per entity collapses even in
classes where the closed arm has as many entities as arm A:

| class | entities A / closed | relations touching each entity, A / closed |
|---|---:|---:|
| banking ROLE_ACTOR | 164 / 171 | 2.2 / 0.1 |
| banking PRODUCT | 73 / 78 | 4.2 / 0.7 |
| banking AML_SCREENING | 81 / 74 | 2.4 / 0.1 |
| banking ACCOUNT | 39 / 42 | 4.9 / 0.3 |
| journal PERSON | 513 / 477 | 4.3 / 1.6 |
| journal ORGANIZATION | 105 / 105 | 1.3 / 0.6 |

In banking, 46 of 122 chunks (38 %) have no fact at all, 44 of them with two or more linked mentions. Facts per
mention: banking 0.20, journal 0.31. Arm A gives 54 relations per banking chunk, the closed task 3.5. Long
chunks do not help: the 70 banking chunks over 6,000 characters give 1,522 mentions and 353 facts (A:
2,846 entities and 4,637 relations on the same chunks).

Endpoint-matched check (names normalised, aliases included, same document): of the A relations whose
two endpoints both appear in the closed arm, the closed arm relates the same pair in 297 / 1,169 cases
(25 %) in banking and 279 / 840 (33 %) in the journal. So even when both entities are present, it misses
at least two relations in three.

The two prompts ask for different things. The model is the same, and the answer format is not the limit:
the median closed answer is 1,140 characters, while arm A's relations call returns much larger answers,
with a description and properties for each edge.

| | open relationships call (`meta.yaml` `relationships`) | closed task (`_render`) |
|---|---|---|
| framing | "identify and extract **all meaningful** relationships" | "You **link mentions** ... Do not invent names." |
| what counts | "Extract both directly stated relationships **and those clearly implied**" | "A fact links two mentions ... **only when the text states it**" |
| volume cue | "MULTIPLE EDGES ALLOWED"; checklist "Does each entity have **AT LEAST one** relationship?" | none; "One entry per distinct entity per chunk" (about mentions, but it is the only count instruction) |
| call | its own call, with the extracted entity list and document context | the last key of one answer, after mentions, occasions and labels; no document context |

Reading: the closed prompt's "stated only" rule and its linking-first framing make facts an afterthought,
and nothing asks for coverage. This is a prompt effect, not a parsing or validation one.

## 3. Fewer endpoints

Each loss split between fewer endpoints and fewer relations per endpoint (density). Relations =
endpoints × relations per endpoint, averaged over both orders of the split:

| loss | lost | fewer endpoints | lower density | impossible by design |
|---|---:|---:|---:|---:|
| banking name–name | 5,812 | 1,687 | 4,125 | – |
| banking occasion edges (incl. 49 occasion–occasion) | 371 | 253 | 118 | 49 of them |
| journal name–name | 853 | 124 | 729 | – |
| journal name–occasion | 754 | 976 | −222 | – |
| journal category (EMOTION) edges | 155 | – | – | 155 |
| journal occasion–occasion | 41 | – | – | 41 |
| code drops (§1), inside the rows above | 10 / 18 | | | |

Totals: banking lost 6,183: ~68 % lower density, ~31 % fewer endpoints, ~1 % impossible by design.
The journal lost 1,804: ~28 % lower density, ~61 % fewer endpoints (mostly occasions), ~11 % impossible by design.

Where the endpoints go (no code drop involved; the model writes fewer):

- **Rule-like banking classes**: POLICY_PROVISION 327 → 29, PROCESS_STEP 238 → 65, COMPLIANCE_OBLIGATION
  114 → 12, CONTROL_MEASURE 175 → 69, DECISION_POINT 87 → 18, WARNING_SIGN 54 → 12, RESPONSE_ACTION 67 → 1,
  COMPLIANCE_CHECKPOINT 57 → 5. In A they are hubs (PROCESS_STEP 1,027 relations, POLICY_PROVISION 1,014).
  The closed prompt says a NEW mention must be "a proper name or a specific named thing", which these
  descriptive units are not, and the vocabulary holds few of them. These are the D1 structure units.
- **Occasions**: banking 181 → 27, journal 681 → 245 (the model wrote 28 and 265; none rejected). Per
  occasion the closed task is as dense as A (journal 2.5 vs 2.0 edges), so the journal's name–occasion loss
  comes entirely from fewer occasions.

## 4. Impossible or flattened by the output format (code design)

- **Label classes have no edges.** `labels` are bare `{class, label}`, and nothing ties them to a person or
  occasion. Journal A had 155 EMOTION edges (`experiences`, `evokes`, `is_affected_by`); the closed arm has 0.
- **Occasions cannot relate to occasions, and facts cannot touch an occasion**: `facts` index mentions only,
  and occasions are not mentions. A had 49 occasion–occasion edges in banking and 41 in the journal.
- **One predicate per (class, occasion class) pair.** Occasion edges take `preds[0]`, the first predicate
  declared for the pair. The count is unaffected; the variety is not. Banking occasion edges use 84 predicates in A and 7 in B
  (60 pair shapes, 38 of them with more than one predicate, vs 8 shapes, none with more than one); journal 41 vs 8. For example, journal
  `went_to` falls from 331 to 36 and `takes_place_at` from 163 to 34, while `participates_in` (listed first) holds at 369 → 348.
- 288 banking predicates in A are absent from B (2,681 relations). This follows from the above, not from
  a filter: the model in B was offered them and rarely used them.

## 5. Causes, summarised

| cause | kind | banking | journal |
|---|---|---:|---:|
| model states fewer facts between entities it did link (stated-only rule, linking-first framing, no coverage cue, facts last in one answer) | prompt | ~4,240 | ~510 (729 name–name − 222 occasion density gain) |
| fewer entities: rule-like units not proposed as mentions | prompt (mention definition) + vocabulary | ~1,690 | ~120 |
| fewer occasions written | prompt | ~250 | ~980 |
| label and occasion–occasion edges cannot be expressed | output format (code design) | 49 | 196 |
| validation drops (undeclared pair, rejected endpoint, no pair predicate) | code | 10 | 18 |
| predicate variety on occasion edges collapsed to the first declared | code (`preds[0]`) | variety only | variety only |

## 6. What this implies for the design (no implementation)

1. **Relations need their own instruction, not a key at the end of the answer.** Validation is not the problem (≤ 1 % dropped).
   The spec should either give relations a separate closed call over the linked mentions (as the open path
   does, with the entity list and document context), or keep one call but ask for coverage explicitly
   ("every linked pair the text relates", implied relations allowed, several edges per pair). Measure the
   choice against the endpoint-matched recall above (25 % banking, 33 % journal). Splitting costs one more
   call per chunk.
2. **Decide "stated only" vs "clearly implied" on purpose.** The open pipeline's relation count depends on
   implied edges; the closed task's precision depends on leaving them out. The spec should say which the graph
   wants per domain (contracts and SOPs likely stated, journal participation implied). The benchmark
   regressions (notes 11, 12) show which relations the questions need.
3. **Structure units (D1/D1a/D1c) restore most banking endpoints.** The lost rule-like hubs are exactly the
   headings, items and rows that D1 makes in code. Their relations (step → role, provision → obligation, item →
   list) then need a source. Membership and order can come from the structure, in code (`followed_by` was
   204 in A and 7 in B); the rest from the relations call over units plus linked mentions.
4. **Occasions need a recall target of their own.** The journal loses more to missing occasions than to
   anything else. Validation rejected no occasion type, so the model is asked for too little, not filtered too hard.
5. **Let the output format express what the schema declares.** Labels need a subject (who felt it, which
   occasion), occasions need to be fact endpoints (occasion–occasion predicates), and occasion edges need
   the model to choose among the declared predicates instead of `preds[0]`.
6. **Instrument the closed call.** It bypasses `_step`, so nothing reaches `logs/extraction-debug/`, and the
   per-chunk stats line counts mention, fact and occasion drops together in one `dropped`. The spec's extractor
   should log drops by reason (the replay here had to reconstruct them).

## Scripts

`e6_scripts/` beside this note (shared notes folder), also in this session's scratchpad:
`staged_counts.py` (relations by predicate and class shape for each vault), `ident.py` (class identity kinds), `replay.py`
(replays the closed-task validation over the `llm_calls.log` answers, with drop reasons), `declared_share.py`
(declared-predicate share of arm A, endpoint-matched recall), `per_chunk.py` (facts per chunk against chunk
length), `decomp.py` (endpoints vs density split). Run with the artmind tool's Python. Vocabularies used:
banking `/private/tmp/claude-501/s/449199334035/scratchpad/bank/banking_vocab.json`, journal
`/private/tmp/claude-501/s/449199334035/scratchpad/pilot/vocab_c.json`.

# 12 — Lean graph on the personal journal: views, mart, insights, retrieval

2026-12-10. Experiment only; nothing committed. **Private corpus: counts only.** Vaults `kgx_brain_a`
(today's pipeline), `kgx_brain_b` (closed task, reviewed vocabulary, extracted **before** the predicate
and occasion-prompt fixes of note 08), `kgx_brain_c` (closed task, proposed vocabulary, after the
fixes). C is the current closed task; B shows the older one. 129 notes each.

The pilot vaults had only the schemas. For this check brain01's two saved views
(`meetings_in_range`, `trips_by_year`), its mart declaration and its insights config were copied into
all three (definitions only). Every probe is read-only except `insights refresh --noNarrate`, which
writes a snapshot in each pilot vault and makes no LLM call.

## The journal agent reads the graph

Unlike banking (note 11), the journal agent uses entities heavily. Per pilot arm (14 questions × 3 runs,
about 200 calls): orient ~50, entity-resolve ~36, entity-context ~31, survey ~33, chunks ~16,
pattern10 ~11, find ~10, happenings 3-7, pattern1/7/8 ~8. Over brain01's whole trace history it also
runs `views list` 153, text2sql 145 (the mart), text2cypher 114, pattern7/8/9, insights and happenings.
The pilot benchmark had no views, mart or insights, so it could not use them.

## Outcome by feature

| Feature | A | B | C | Outcome for the lean graph |
|---|---|---|---|---|
| Entity lookups the agent made (17 references from A's traces, replayed) | 17 found | 17 found | 17 found | same |
| Evidence returned per entity (entity-context, median chunks / documents) | 2 / 2 | 7 / 7 | 12 / 12 | **gain**: one entity gathers more evidence |
| Connections per looked-up entity (median) | 7 | 4 | 6 | slight loss |
| View `meetings_in_range` (all dates) | 48 rows | 0 | 0 | **broken** |
| View `trips_by_year` (narrator × 5 most-mentioned shared places, 2023-26) | 2 trips | 0 | 0 | **broken** (few rows even in A) |
| `query happenings` trip/dinner/meeting/doctor/birthday | 24/20/14/5/12 | 0/0/0/0/0 | 0/0/0/0/0 | **broken** |
| `query happenings` visit/work | 53/119 | 41/7 | 31/32 | match only where the term is a type label |
| Occasions (EVENT, ACTIVITY, PLAN, STATE_CHANGE) | 680 | 199 | 245 | fewer; in B and C every one is named by its type |
| WENT_TO relations | 330 | 91 | 37 | **regress** |
| Relations / relation types | 2,592 / 74 | 1,119 / 42 | 796 / 38 | regress |
| Persons; with no relation | 177; 0 | 144; 31 | 134; 24 | regress |
| Mart: happening / mention facts | 279 / 722 | 174 / 366 | 163 / 319 | regress (about half) |
| Mart: wholes (trips, life events) | 2 / 58 | 6 / 47 | 4 / 43 | built; counts similar |
| Insights findings | 16 kinds, 117 | 11 kinds, 56 | 12 kinds, 52 | mixed, below |

Insights per detector (A / B / C): open_loops 25 / 0 / 6, brokers 2 / 0 / 2, outcome_lift 1 / 0 / 0,
open_conflicts 1 / 0 / 0, split_signal 1 / 0 / 0, type_trend 24 / 13 / 4, relationship_usage 7 / 4 / 1,
attribution_suspects 3 / 1 / 0; same_as_candidates 25 / 15 / 12 and vocabulary_sprawl 8 / 3 / 3
(fewer is better: less duplication); dormancy 3 / 8 / 10 (more, plausibly from fewer mentions per
entity); communities, salience_trend, fragments, transitions about the same.

B also still holds 341 relations of the malformed predicate
`PARTICIPATES_IN__PROPERTIES___ROLE__...` (the bug fixed in note 08; B predates the fix).

## Why

1. **Occasions have no name** (note 11 cause 2). The closed prompt asks an occasion for class, type,
   date, who and where; the name becomes the type. Three effects:
   - name-based retrieval fails: the meetings view matches name words, happenings matches names;
   - occasions collapse: identity is name + date, so two visits on one day become one entity
     (part of 680 → 245);
   - downstream counts shrink: mart happening facts, type trends.
2. **Fewer relations.** The closed task states declared predicates between linked mentions only. The
   trips view needs person–WENT_TO–place: 330 → 37 in C. Open loops need PLAN (48 → 10 in C, 0 in B).
3. **What does not regress is identity-led retrieval.** Every entity the agent looked up was found,
   and each returned more evidence, because one entity now gathers what A spread over several.
   That is why the journal benchmark scores held (A 0.762, B 0.774, C 0.780) while the agent used
   entity-context in a third of its calls.

## What it means for knowledge retrieval

- **Question answering through entity lookup: no regression, a gain in evidence per entity.**
- **Saved views, happenings and the parts of insights and the mart that count occasions and
  relations: real regressions.** A user asking "meetings in March", "trips with X to Y", "what did I
  plan and not do", or a mart query over happenings, gets less or nothing from the lean graph. The
  agent runs views first when one covers the question (views-first in artmind-query), so a broken
  view returns 0 rows that the agent must notice and route around.
- Both causes are in the closed task's occasion and relation output, not in its identity step.

## Implications for the hybrid (note 11)

The journal confirms the banking diagnosis and narrows the fix:

1. **Name every occasion** with a short phrase of what happened (A's style); keep type as the label.
   This restores views, happenings, occasion identity and the mart's happening facts.
2. **Occasions and relations may need the open extractor, or a richer closed pass**, with entities
   linked from the vocabulary: WENT_TO, PARTICIPATES_IN and PLAN are what views, open loops and
   wholes read. Measure whether naming occasions alone is enough before adding cost.
3. **Keep the closed task for named classes** (PERSON, LOCATION, ORGANIZATION, OBJECT): that is
   where the evidence-per-entity gain comes from.
4. Re-run both check sets (note 11 for banking, this note for the journal), not the benchmarks alone.

## Is WENT_TO necessary? (2026-12-10)

Corpus-wide (note, place) pairs where the graph puts the narrator at a LOCATION, by path, matched across
arms by note name and normalised place name (`scripts/brain_trip_pairs.py`, `brain_trip_cover.py`).
Reference: A's WENT_TO ∪ VISITS pairs, 226 pairs in 92 notes (A's own judgement, not checked against
the text).

| Path(s) | A pairs | B covers ref (pairs / notes) | C covers ref (pairs / notes) |
|---|---|---|---|
| WENT_TO | 163 | 56 / 44 | 28 / 25 |
| + VISITS/VISITED | 226 | 83 / 63 | 63 / 56 |
| + narrator PARTICIPATES_IN an occasion AT the place | 235 | 89 / 67 | 73 / 59 |
| + any occasion in the note AT the place | 289 | 99 / 79 | 87 / 75 |
| place extracted at all (mention) | 352 | 141 / 85 | 152 / 82 |

- **WENT_TO is not a necessary relation.** In A it is one of several interchangeable predicates: 63 of
  A's 226 pairs are only VISITS. The trips view reads WENT_TO alone, so it misses a third of A's own
  trips too. The same outcome needs "narrator at place in this note" from any of WENT_TO, VISITS,
  VISITED, or an occasion with the narrator AT the place.
- **With the combined paths, C finds 75 of A's 92 trip notes (82 %)**, against 25 with WENT_TO alone.
  At the pair level it is lower (87 / 226), because C names some places differently or not at all
  (mention covers only 152 / 226 pairs).
- The occasion path without a stated participant (`occ_any`) adds coverage but not certainty that the
  narrator was there; in a first-person journal it usually holds.
- So the retrieval outcome does not need a dedicated WENT_TO edge. It needs (a) the view to read the
  presence paths together and (b) occasions to carry their place and the narrator as participant,
  which the closed prompt already asks for (who, where) and which fix 1 makes more reliable.

## Fixes to claw the functionality back

Extraction (closed task, `artmind/experiments/closed_task.py`):

1. **Name every occasion** with a short phrase of what happened; keep `type` as the label. Restores
   happenings by term, the meetings view, occasion identity (no same-day collapse), the mart's
   happening facts, type trends. Smallest change, largest effect.
2. **Turn every occasion's who/where into relations, always**: PARTICIPATES_IN for each participant
   (the narrator for first-person occasions) and OCCURS_AT for the place. This is the presence path
   the trips view and the mart's trip wholes can read.
3. **Plans as occasions** (PLAN class): C has 10 against A's 48; open loops read them. The note-08
   prompt fix helped (0 → 10); check whether fix 1 lifts it further.
4. **Described classes go to the open extractor** (banking: provisions, process steps, controls,
   obligations, targets; journal: none critical). Or let the closed task add them as NEW with a key
   phrase. Banking only.
5. **NEW for named things the vocabulary missed**, with the class check: 4 of 40 banking names missing.
6. **More relations between linked mentions**: banking 451 vs 6,634, journal 796 vs 2,592. Find out
   whether the prompt caps them or the code drops them before deciding.
7. **Vocabulary proposal drops filename forms** (`policy_aml` as a POLICY).
8. B's 341 malformed predicates are pre-fix; re-extract B if it is kept.

Views and retrieval (help every graph, today's included):

9. **Views should not hang on one predicate or on name words.** `trips_by_year`: presence =
   WENT_TO | VISITS | VISITED | narrator in an occasion AT the place. `meetings_in_range`: also match
   occasion types (work_event, conversation, appointment). These are brain01's own views (vault data),
   so the change is the user's; the `artmind-create-view` skill could warn against single-predicate
   and name-substring views.
10. **Mart**: no change; it follows fixes 1-2.

Verification, before formalising:

11. Re-run the check sets of notes 11 and 12 on a new arm, then the two benchmarks.
12. Add benchmark questions that need the graph (meetings in a month, trips with a person, open
    plans, lists and counts, who owns X), so a later regression shows in a score.
13. Measure ingest time and cost of the fixed arm against A and C: fixes 2, 4 and 6 add output tokens.

## Files

Scratch `/private/tmp/claude-501/s/449199334035/scratchpad/pilot/`: `brain_probe.py`, `probe_cmp.py`,
`occ_types.py`, `dump_places.py` + `trips_run.py` (place names stay in scratch), `rel_types.py`,
`replay_resolve.py` (references read from A's trace DB, never printed), `insights_run.sh`,
`insights_kinds.py`; results `probe_*.json`, `replay_*.json`, `insights_*.json`. Copied to
`scripts/` as `brain_*`.

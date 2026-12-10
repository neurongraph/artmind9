# 07 — Closed-task experiment on the step-0 chunks (2026-12-09)

Experiment only: scratch harness (`closed_run.py`, `closed_compare.py`, `link_kinds.py` in the
session scratchpad), scratch `ARTMIND_HOME`, graphs read-only, no repo code. Design from note 05,
simplified:

- **One call per chunk** (Haiku 5.5): mentions linked to candidate ids or NEW (class from the
  schema), facts with a declared predicate for the class pair, occasion tags (class + `type`
  from the schema's `type_examples` + date as written).
- **Candidates per chunk**: narrator (brain01, always C1, "I/me/my"), entries whose name or
  alias occurs in the chunk, kin-group matches; cap 60. No embedding (nearest-name) source.
- **Arms**: `graph` = the vault's existing entities, leave-one-document-out (an entity seen only
  in the test document is not offered); `vocab` (brain01 only) = the reviewed my_life identity
  seed (673 entries).
- **Validation in code**: span must be in the chunk, id must be offered, NEW class must exist
  and not be an occasion class, a link needs lexical support (name/alias containment, first
  person for the narrator, kin word), predicate declared, occasion type in the list.
- Each arm run twice; agreement = mean per-chunk Jaccard on (link key | NEW name, class),
  (subject, predicate, object) and (occasion class, type). The open floor is recomputed from
  step 0's A1/A2, split by class identity, so it is like for like.

## brain01 — 10 notes

| | Open (A1~A2) | Closed, graph | Closed, seed vocab |
|---|---|---|---|
| named-entity agreement | **0.84** | **0.95** (links 0.97, NEW 0.87) | **0.87** (links 0.99, NEW 0.56) |
| relation agreement | 0.35 | **0.60** | 0.53 |
| happenings agreement | 0.31 (free-named entities) | **0.72** (class + type) | 0.63 |
| named entities per run | 106 | 106 (85 linked) | 78 (58 linked) |
| relations per run | 226 | **40** | 34 |
| happenings per run | — | 15 | 17 |
| median seconds per chunk | 40.6 (3 calls) | **10.6** (1 call) | 8.1 |
| median candidates / prompt chars | — | 20 / 6.3k | 5.5 / 5.3k |
| validation drops (2 runs) | — | 1 | 3 |

Link support (both runs): graph arm 87 exact, 36 alias/kin, 19 first person, **30 partial**;
seed arm 48 / 24 / 18 / **29 partial**. Partial links are the false-merge risk. Inspected:

- seed arm: all partials are a first name linked to a reviewed full name — plausible, not
  verifiable without knowing the people (two people with one first name would merge silently);
- graph arm: the same first-name links, plus **generic nouns linked to generic graph entities**
  (a room, a gift, an airport, a hospital): about 5 of 172 links, ~3 %, above note 05's 2 %
  bar. They come from the graph holding generic "entities"; a reviewed vocabulary has none.

## banking — 8 chunks (~7k characters)

| | Open (A1~A2) | Closed, graph |
|---|---|---|
| named-entity agreement | 0.23 | **0.54** (links 0.56, NEW 0.48) |
| relation agreement | 0.06 | 0.11 |
| entities per run | 322 | 139 (108 linked) |
| relations per run | 710 | 20 |
| median seconds per chunk | 145 (3 calls) | **19.5** |
| candidates | — | cap of 60 hit in **every** run; prompt 22k chars |

Links: 114 exact, 59 alias, 45 partial. The partials show the graph's own noise: one bank
name exists as two classes and the two runs picked different ones; a passport linked to a
"Passport Verification" entity; a council tax letter to a KYC-verification entity. Linking
to a noisy graph copies its noise.

## Against note 05's go/no-go

| Measure | Bar | Result |
|---|---|---|
| Named-entity agreement | ≥ 0.85 brain01, ≥ 0.60 banking | **pass** (0.95 / 0.87); banking 0.54, **miss** |
| Relation agreement | ≥ 0.50 brain01, ≥ 0.30 banking | **pass** (0.60 / 0.53); banking 0.11, **miss** |
| False merges | ≤ 2 % | graph arm ~3 % (generic nouns), seed arm ~0 seen (first-name risk unmeasured) |
| Recall of recurring entities | ≥ 95 % | not measured |
| Cost | ≤ open | **pass**: 4× faster on brain01, 7× on banking; one call per chunk |

## Reading

1. **A correction to note 04**: on named classes the open task was already fairly stable on
   brain01 (0.84). The headline instability came from happenings (0.31) and relations (0.35).
   The closed task's biggest gains are exactly there: happenings 0.31 → 0.72 by naming them
   with a type from a list, relations 0.35 → 0.60 with declared predicates.
2. **It is much faster**: one call instead of three in a row, 10 s instead of 41 s per journal
   note. This alone would cut a full brain01 ingest by roughly three quarters.
3. **It extracts far fewer relations** (40 vs 226 per run on brain01). Part of that is the point
   (only declared predicates, only stated facts, no relations of happenings named by
   sentences), but whether answers lose anything must be tested on questions, not assumed.
4. **The vocabulary's quality is the ceiling.** The seed arm links almost perfectly (0.99) but
   offers few candidates (median 5.5), so more mentions go NEW, and NEW is where disagreement
   lives (0.56). The graph arm offers more but carries generic and mis-classed entities into
   links. This supports note 06: a reviewed vocabulary with good coverage, not the raw graph.
5. **Banking is not a linking problem.** Agreement improves (0.23 → 0.54) but the candidate cap
   is hit every time and relations stay unstable. As note 05 predicted, banking needs structure
   (provisions, steps) and a term layer, not a longer candidate list.

## Recall of recurring entities

Recurring set, per chunk: graph entities of named classes seen in ≥ 2 documents (one of them
another document) whose name or alias matches an entity either open run extracted from the
chunk. A run finds one when a mention's text, or its linked candidate's name, matches the
entity's name or aliases. The set is defined from the open runs, so open recall is favoured;
the graph arm is also favoured (its candidates are the same graph entities).

| | brain01 all named | brain01 without EMOTION | banking |
|---|---|---|---|
| recurring mentions (× 2 runs) | 286 | 262 | 596 |
| open recall | 0.96 | 0.97 | 0.77 |
| closed, graph | **0.91** | **0.98** | 0.66 |
| closed, seed vocab | 0.69 | 0.76 | — |

- **brain01 graph arm**: 21 of its 25 misses are EMOTION. Emotions are mostly implied, not
  named, so a task that requires a verbatim span drops them. Without EMOTION, recall is 0.98;
  the other misses (5) were offered and not linked. Emotions need their own form: a category
  tag per chunk from the label list (as occasions), not a span.
- **brain01 seed arm** (64 misses without EMOTION, 32 distinct items × 2 runs), by kind:
  generic nouns the seed leaves out on purpose (home, villa, car, hospital, airport, pizza,
  medical items): 42; named things missing from the seed (a person, two car models, five city
  airports): 16; kin phrases ("X's father"): 4; IDEA: 2. So the seed's gap is **coverage of
  named things**, about 6 % of recurring mentions; the rest is a choice about generic nouns
  (keep them out of the graph, or allow them as NEW).
- **banking**: misses are generic roles and terms (customer, manager, standing order, address
  verification, AML screening). 76 of 200 were offered and not linked, the rest were cut by
  the 60-candidate cap or match duplicate entities of other classes. A term layer problem.

## First-name ambiguity (seed arm)

The seed has 279 people; **39 first names (or alias first words) are shared by 84 of them**.
In these 10 notes the seed arm made 63 one-word person links and **none** fell on a shared first
name, so no wrong merge occurred here, but the risk is real for the full corpus. The rule it
needs: when a mention matches several offered people, the model must choose using context, and
if it cannot, the mention stays unlinked and goes to the review queue, never to the most
frequent person.

## Round 2: labels for EMOTION, widened seed, shared-first-name rule (brain01)

Changes: category classes (EMOTION) became **labels** chosen from a list (names in ≥ 2
documents, up to 80, no span); a prompt rule sends a short name that fits several known
entities to NEW unless context settles it; a third arm **seed + 379 graph names** seen in
≥ 2 documents that are not a single dictionary word (a crude stand-in for note 06's proposal
pass) and not already in the seed. Each arm again run twice.

| | Open | Closed, graph | Closed, seed | Closed, seed widened |
|---|---|---|---|---|
| named-entity agreement | 0.84 | 0.89 (r1: 0.95) | **0.94** (r1: 0.87) | **0.94** |
| links / NEW agreement | — | 0.92 / 0.82 | 1.00 / 0.79 | 0.99 / 0.72 |
| relation agreement | 0.35 | 0.40 (r1: 0.60) | 0.34 (r1: 0.53) | 0.29 |
| happenings agreement | 0.31 | 0.58 (r1: 0.72) | 0.75 | 0.79 |
| emotion-label agreement | — | 0.95 | 0.73 | 0.92 |
| entities per run (linked) | 106 | 101 (78) | 77 (58) | 82 (70) |
| NEW per run | — | 23 | 19 | 12 |
| median seconds per note | 40.6 | 9.8 | 7.5 | 8.0 |
| recall, all / without EMOTION | 0.96 / 0.97 | 0.89 / 0.92 | 0.75 / 0.77 | 0.77 / 0.79 |

Readings:

1. **The agreement figures themselves move by 0.1–0.2 between rounds** (graph arm relations
   0.60 → 0.40, happenings 0.72 → 0.58) on 10 notes × 2 runs. Entity agreement is the only one
   that holds steady above the open floor in every arm and round (0.87–0.95 vs 0.84). Relation
   agreement is **not** reliably better than open (0.29–0.60 vs 0.35). Conclusions need more
   notes and runs before any build.
2. **Labels recover emotions**: recall of recurring emotions rose from about 13 % to about
   58 %, and label agreement is 0.92–0.95 with a graph-derived list (0.73 in the seed arm).
3. **Widening the seed links more and coins fewer NEWs** (linked 58 → 70, NEW 19 → 12 per run)
   with linking agreement unchanged (0.99). Recall barely moves (0.77 → 0.79) because the
   remaining misses are mostly not real misses: generic nouns the dictionary filter drops on
   purpose (home, villa, car, hospital), names the open task **inferred** rather than read
   ("<city> Airport" where the note says "the airport"), and a seed entry whose canonical name
   differs from the graph's (linked correctly, scored as a miss). The recall measure is rough
   and favours the open task.
4. The graph arm's recall dropped (0.98 → 0.92 without EMOTION); its 21 misses were all
   offered and not linked, consistent with the new shared-name rule sending short names to
   NEW, plus run variance.

Overall: the closed task with a vocabulary reliably gives **stable entity identity** and is
**4–5× faster**; relations and happenings are better on average but not reliably, at this
sample size. The vocabulary's coverage, not the model, decides how much is linked.

## Next (experiment)

- A larger sample (e.g. 40 notes, 3 runs) to put error bars on relation and happening
  agreement before any design decision.
- A seed arm with better coverage: seed + names seen in ≥ 2 documents (note 06 step 2).
- Answer-level test on a few brain01 questions before any design work.

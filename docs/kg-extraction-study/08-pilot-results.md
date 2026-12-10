# 08 — brain01 pilot results: closed task vs today's pipeline (2026-12-09)

Experiment only. Two fresh `--localOnly` vaults made from the same 129 brain01 notes, chunked by
today's splitter, queried by master's query code. Counts only: the vaults are private.

| Arm | Vault (Neo4j) | Extraction |
|---|---|---|
| **A — today** | `kgx_brain_a` (:7694) | the vault's schemas and `meta.yaml`, unchanged: entities, properties, relationships, canonicalisation (3+ calls per chunk) |
| **B — closed task** | `kgx_brain_b` (:7695) | `artmind/experiments/closed_task.py`: one call per chunk, mentions linked to the reviewed my_life vocabulary or NEW, facts with declared predicates only, occasions tagged with a schema type, emotions from a list (note 07) |

B differs from note 03's "lean prompts" arm: after note 07 it became the closed task, which also
drops descriptions and context. So B tests the closed task and the reviewed vocabulary together;
the two are not separated here (see "Not settled").

## 1. Time

| | A | B |
|---|---|---|
| Ingest, 129 notes | 130 min | 44 min (first run); 75 min re-run after a predicate fix, overlapping A |
| Errors | 0 | 0 |

## 2. Graph shape (staging, same 129 notes)

| | brain01 (open, older run) | A | B |
|---|---|---|---|
| entity keys | 1,170 | 1,379 | **729** |
| keys seen in one observation only | 91% | 92% | **80%** |
| relation types | 88 | 74 | **38** |
| generated text ÷ source text | 9.8× | 12.4× | **2.0×** |
| person keys | 174 | 177 | 144 |
| person keys sharing a first word | 27 | 25 | 31 |

The last row looked worse for B, but it measures nothing useful. Checked group by group (locally):

- every group is either different people with a common first name or the "Dr." prefix;
- under "Dr.", A splits **2** people into a surname-only key and a full-name key; B has **no** split;
- B's higher count comes from naming more people in full (more full-name pairs), not duplicates;
- one concern in B: a generic "narrator's child" key with 8 observations, which may merge more
  than one person. The closed prompt lets NEW take a role description as a name.

Happenings: B put 174 in EVENT and 25 in ACTIVITY, none in PLAN or STATE_CHANGE (A: 253 / 353 / 48 /
27). The closed prompt showed type lists without class descriptions; underneath, EVENT and ACTIVITY
overlap in the schema itself (00-status Findings, parked schema rework).

## 3. Benchmark

14 questions (7 from the brain01 benchmark with evidence in the pilot notes, 7 descriptive and
relationship-pattern questions added for the pilot, Q101–Q107), 3 runs per arm through the admin
console, graded by `traces compare --grade` (correct = 1, partial = 0.5).

| | A | B |
|---|---|---|
| **mean score** | **0.762** | **0.774** |
| wrong answers | 0 | 0 |
| questions, same result in all runs of both arms | 10 of 14 | |
| better in this arm (c/p/w over 3 runs) | Q14 3/0/0 vs 2/1/0; Q107 1/2/0 vs 0/3/0 | Q24 2/1/0 vs 0/3/0; Q105 1/2/0 vs 0/3/0 |

Q02, Q03, Q10 and Q27 are partial in every run of both arms: the limit is retrieval or evidence
outside the 129 notes, not extraction. The per-question differences are one or two grades out of
three: within run-to-run noise.

## 4. Vocabulary proposal pass (no seed, no graph)

10 Haiku calls over the 129 notes; code groups variants and keeps things seen in 2+ notes.
523 proposed → 114 kept; 94% of the kept match a reviewed entry. It recovers 89% (74/83) of the
recurring reviewed seed entries and 21/53 graph-derived ones (mostly generic places and objects),
92% of alias forms; 4 splits, 7 over-merges. Its happening types share none of the schema's examples;
7 of its 20 emotion labels are in the reviewed 80.

## 5. Verdict

On this subset the closed task with a vocabulary **loses no answer quality** (0.774 vs 0.762, no
wrong answers either side) while the graph is about half the entities and relation types, a sixth
of the generated text, and ingest a third of the time. Identity is at least as clean (no "Dr."
splits). A vocabulary good enough to start from can be proposed from the documents alone in a few
calls.

That is enough to keep going, not enough to formalise. What it does not settle:

- **Vocabulary vs closed task.** B used the reviewed my_life vocabulary. Arm C (closed task with the
  proposed `vocab_c.json`) shows whether an unreviewed proposal is enough; arm A + seed separates
  the vocabulary's effect from the closed task's.
- **Happenings.** The closed prompt collapsed PLAN and STATE_CHANGE; the benchmark did not probe
  them. Needs the prompt fix and probably the schema rework first.
- **Role-named people** ("narrator's child"): NEW should refuse a bare role as a name, or link it to
  a kin entry.
- **Another corpus.** brain01 is a first-person journal with a reviewed vocabulary; banking
  (public, document-heavy, no vocabulary) is the harder test.
- **Sample size.** 14 questions × 3 runs; a difference under ~0.05 is noise.

## 6. Suggested order

1. Arm C on the same 129 notes (closed task + proposed vocabulary), same benchmark.
2. Closed-prompt fix for occasion classes and role-named people, then a happenings-focused check.
3. Banking pilot, three arms (today, closed + proposed term vocabulary, chunks-only).
4. If C and banking hold: design the vocabulary stage as an ingestion step (note 06).

## 7. Closed-prompt fix (after the pilot, same day)

Two changes in `closed_task.py`, checked on the 12 pilot notes with the most planning language
(12 chunks, one run, Haiku; `scripts/prompt_fix_check.py`, `scripts/occ_same_notes.py`):

- **Occasion classes.** The prompt now gives each occasion class its schema description, not only
  its type list, and the rule says to pick the class by description (happened / intended / changed).

  | same 12 notes | EVENT | ACTIVITY | PLAN | STATE_CHANGE |
  |---|---|---|---|---|
  | B as staged | 20 | 0 | 0 | 0 |
  | B, fixed prompt | 18 | 6 | 4 | 1 |
  | A (open) | 37 | 31 | 9 | 4 |

  All four classes are used now; the closed task still records fewer happenings than the open
  pipeline (29 vs 81), which tags more of them.
- **Role-named people.** The "narrator's child" key did not come from the prompt: it is an entry in
  the reviewed vocabulary taken from brain01's graph ("<narrator>'s Child", aliases "Children",
  "Kids"). Loading the vocabulary now drops PERSON entries named only by group or role words (2 of
  1,052) and junk `\N` aliases; in code, a NEW person made only of kin, role and filler words
  ("my son", "the kids") is refused (`role_new`, 0 in the check run).

Lesson for the vocabulary stage: entries derived from an existing graph carry that graph's
invented group entities; the proposal pass should not propose a group as a person, and review
should catch it.

## 8. Arm C: closed task + proposed vocabulary (2026-12-10)

Vault `kgx_brain_c` (:7696), same 129 notes. Closed task with the §7 prompt fix, and the vocabulary
from the proposal pass (`vocab_c.json`: 101 entries, PERSON 41) instead of the reviewed one. Two
fixes to the pass first: kin forms now join a group (Dad and Mom had appeared as 8 and 7 separate
entries), and a person's "first name + surname initial" form is added when exactly one full name
yields it (the user writes names that way; about 40 uses in brain01, none in the pilot notes).

**Ingest.** 43 min (2,578 s), 516 LLM calls, one transient 403 retried; 0 errors.

**Shape** (staging, 129 notes):

| | brain01 | A | B | C |
|---|---|---|---|---|
| entity keys | 1,170 | 1,379 | 729 | 689 |
| seen once | 91% | 92% | 80% | 84% |
| relation types | 88 | 74 | 38 | 38 |
| generated text vs source | 9.8x | 12.4x | 2.0x | 1.8x |
| person keys | 174 | 177 | 144 | 134 |
| persons sharing a first word | 27 | 25 | 31 | 22 |
| EVENT / ACTIVITY / PLAN / STATE_CHANGE | 241 / 235 / 50 / 8 | 253 / 353 / 48 / 27 | 174 / 25 / 0 / 0 | 160 / 72 / 10 / 3 |

**Benchmark** (14 questions x 3 runs, correct=1, partial=0.5; c/p/w per question):

| qid | A | B | C |
|---|---|---|---|
| Q02 | 0/3/0 | 0/3/0 | 1/2/0 |
| Q03 | 0/3/0 | 0/3/0 | 0/3/0 |
| Q04, Q101-Q104, Q106 | 3/0/0 | 3/0/0 | 3/0/0 |
| Q10 | 0/3/0 | 0/3/0 | 0/3/0 |
| Q105 | 0/3/0 | 1/2/0 | 1/1/0 (one ungraded) |
| Q107 | 1/2/0 | 0/3/0 | 1/2/0 |
| Q14 | 3/0/0 | 2/1/0 | 1/2/0 |
| Q24 | 0/3/0 | 2/1/0 | 0/3/0 |
| Q27 | 0/3/0 | 0/3/0 | 1/2/0 |
| **mean** | **0.762** (42) | **0.774** (42) | **0.780** (41) |

No wrong answers in any arm. The three means are within one answer's worth of each other; the
per-question moves (C up on Q02 and Q27, down on Q14 and Q24) are run-to-run noise at 3 runs.

The first C benchmark scored 0.0: all 42 turns failed in 49 s on a 403 from the agent gateway (a
service-control-policy deny on Sonnet 5.5 behind ICA). The deny lifted within hours; the rerun above
had no errors. Failed run ids kept in the scratchpad (`bench_runs.c_failed_403.json`).

**Verdict.** A vocabulary proposed by a fast pass over the documents, never reviewed, does as well
as the reviewed one: C is the leanest graph so far with the same answer quality. So the reviewed
vocabulary was not what made B work; the closed task is. Caveat: C differs from B in both the
vocabulary and the prompt fix. Next: the banking pilot, where the text is public and documents are
longer and more varied, with the per-domain proposed vocabulary (note 09).

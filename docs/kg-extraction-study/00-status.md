# KG extraction study: status and to-dos

The one place that says what is running, what is next and what was decided. Update it whenever an
item starts, finishes or changes. Findings go in the numbered notes; this file only points at them.
Counts and ids only: no journal text or names (brain01, my_life and the pilot vaults are private).

Branch `worktree-kg-extraction-review`, nothing committed. Experiment code: `artmind/experiments/closed_task.py`
plus four `# EXPERIMENT` hooks in `artmind/ingest.py`. Scratch scripts and results live in the session
scratchpad, which a reboot can clear: copy anything worth keeping into a note.

## In flight

- [x] Benchmark: 3 runs per arm over 14 questions, graded and reported; admin-uis stopped.
- [x] Arm A ingest (today's pipeline), vault `kgx_brain_a`: 129 notes, 130 min, 0 errors.
- [x] Arm B ingest (closed task): first run 44 min; re-extraction after the predicate fix 75 min (overlapped A), 0 errors.
- [x] Vocabulary proposal pass: 10 calls; scored (see Findings).
- [x] Arm C ingest (closed task + proposed vocabulary), vault `kgx_brain_c`: 129 notes, 43 min, 0 errors; benchmarked
  (first attempt lost to a gateway 403, rerun clean); admin-ui stopped.
- [x] Banking pilot (2026-12-10, note 10): `kgx_bank_a` (today's pipeline, :7697), `kgx_bank_b` (closed task +
  proposed vocabulary with note 09 fixes 1-2, 639 entries, :7698), `kgx_bank_c` (chunks only, :7699); 68/68 files
  each; 3 benchmark runs x 36 questions per arm, graded; admin-uis stopped. `closed_task.py` now offers only
  candidates of the chunk schema's classes (multi-schema vocabulary).

## Next, in order

1. ~~Arm C~~ done 2026-12-10 (note 08 §8): C ≈ B ≈ A on answers, leanest graph.
2. ~~Banking pilot~~ done 2026-12-10 (note 10): A 0.648, B 0.639, C 0.644; no vault had supersession data.
3. ~~Refine banking A and B, re-run sections B and C~~ done 2026-12-10 (note 10): A 0.700 / B 0.678 / C 0.744 on the 15
   questions, no gain in any arm. artmind fixes found: cross-domain `ingest unsupersede`; adjudicator `superseded` verdicts
   retired unrelated documents (note 10 Open 2).
4. ~~Lean-graph regressions~~ measured 2026-12-10 (notes 11, 12); open actions below.

## Open actions (register, 2026-12-10)

Status: [ ] open, [~] proposed design, [?] needs a user decision. Notes in brackets.

**Spec** (2026-12-10): full draft written, `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md`
(§1-§14). Draft choices C1-C11 all decided with the user 2026-12-11 (C2: two calls, note 17). G1, G3, G4 are written into
the spec (glossary §2, identity §7, occasion contract §7.4); G2 is a verification item (§13).

**Decisions for the user**
- [x] D1 Rule-like classes: **decided 2026-12-10, option a: structure only.** Code makes the units
  (headings, list items, table rows); the LLM picks class or none, a declared type, and declared
  properties; it names nothing. Prose-only rules are left to text retrieval (measure via V2/V4 before
  adding rule sentences). Not chosen: rule sentences by word list, leaving the classes out, the open
  extractor.
- [x] D1a **Named clauses and named lists are extracted deterministically** (user, 2026-12-10, for
  contracts and the like). Named clause: a numbered heading with a title (`12.3 Cap on Liability`) or an
  item opening with a bold title (`**Termination for Convenience.** ...`): name = its title, boundaries =
  up to the next sibling or higher heading, key = document + number/title. Named list: a heading or a
  line ending in `:` followed directly by items: one unit named by the lead-in, its items as members.
  The LLM still chooses type and fills properties (closed). Banking has them too: 185 numbered headings,
  833 bold-titled items, 438 named lists holding 1,943 items (median 4) (`scripts/bank_named_units.py`).
- [x] D1b **Decided 2026-12-10: yes.** A numbered clause is keyed on contract + clause number. It is the
  "clear and strong identifier" of D2a, so (1) the same number and title in a later version of the same
  document keep the key (clause-level history across versions; a changed title or number starts a new
  key), and (2) citations from other documents ("Clause 12.3 is deleted and replaced") resolve to it
  deterministically (AMENDS / REFERS_TO), the contract found through `document_entity`. Risks to test:
  citations to the wrong contract when "the Agreement" is ambiguous; renumbered frameworks.
  Question was: does a numbered and titled clause count as the "clear and strong identifier" of D2a (key kept
  across versions when number and title both match)? Contract amendments cite clauses by number.
  Evidence from nbs_audit_2026 contracts (private; counts only, `scripts/contract_*.py`): 343 documents;
  8,998 numbered headings against 3,411 other headings; 1,690 bold-titled items; 5,161 named lists
  (25,828 items, median 2); 15,626 table rows. Re-issued versions are rare (1 file-name family of 3
  documents), but 137 documents are amendment-like by name and 198 cite clauses by number (4,102
  citations; 5,182 schedule citations). So in contracts a clause number matters less for version history
  than as a **cross-document reference**: an amendment or change note citing "Clause 12.3" can be linked
  to the framework's clause unit (AMENDS / REFERS_TO), resolving "the Agreement" through
  `document_entity`. Reframed question: key a numbered clause on contract + clause number so citations
  resolve to it?
- [x] D1c **Decided 2026-12-10: members.** Each item is linked to its list unit; an item naming a vocabulary
  entity links to it, any other item becomes a unit. Question was: named-list items: each a member entity linked to the list (via the vocabulary when named,
  else a unit), or a list-valued property of the list unit?
- [x] D2 Where structure units live: **decided 2026-12-10, option 1: ordinary observations and
  entities**, so rules join the graph (relations to roles/systems/products, entity-history across
  versions, listings, mart unchanged). Guard: a new schema identity kind `identity: unit` that
  entity-resolve, same-as proposals, adjudicator pairing, the vocabulary proposal and insights'
  identity detectors skip (as `category` is skipped today). Not chosen: `:DocUnit` nodes, parquet.
- [x] D2a Clause identity across versions (decided 2026-12-10, replacing "same rule, revised"): **a
  clause keeps its key across versions only when the document gives it a clear and strong identifier**
  (its own code, e.g. CTL-017). Otherwise the key is version-scoped and rule history is read at document
  level (`document-history`, supersession closes the old version's rules). No matcher, no REVISES links.
  Check: of ~11,000 headings, list items and table rows in banking, ~230 hold any code, and nearly all
  are document IDs, references to other documents or regulations, or "Step N" (a position, not an
  identity); real clause identifiers are close to none. So in banking every unit key is version-scoped.
- [x] D3 **Decided 2026-12-10: option c.** Finish G1 first; then write the view equivalents (presence and
  type family read from declarations, not predicate names or name words) and test them against the old
  benchmark before touching brain01. brain01's views stay unchanged until then. Was: brain01's views (vault data): `trips_by_year` reads WENT_TO only and misses a third of A's own
  trips; `meetings_in_range` matches name words only. Change them to presence paths and occasion types?
- [x] D4 **Decided 2026-12-10: design everything first, as one spec; no implementation until it is
  agreed.** Build order is decided after the spec. Investigations that only gather evidence for the
  design (E6's cause, unit-classification stability on a sample) may run during design; nothing is
  built into artmind. Was: order of work, occasions first or structure units first.

**Before design** (added by the user 2026-12-10)
- [x] G1 (built 2026-12-11/12: identity kinds, roles, type families, identifier keys in P1; readers in P6, legacy fallbacks deleted in P8) Generalise the patterns so they are not hard-coded to the banking and personal-journal schemas;
  they should be concepts useful across many or most schemas. E.g. "rule-like class" → a schema-declared
  extraction mode (`identity: unit` + where its units come from); "occasion" → `identity: occasion`
  classes with name, who, where, type; "narrator" → `domain_config.narrator`; presence paths and type
  families → declared in the schema / mart declaration, never predicate names in code. Output: a
  short concepts note mapping each pattern to a schema-level declaration, checked against every
  packaged schema in `artmind/domains/schemas/`.
- [x] G3 (done: spec glossary §2) **Naming** (user, 2026-12-10): the spec is a core artmind enhancement, so it uses artmind's own
  vocabulary (observation, entity class, identity kind, occasion, category, document entity, happening,
  canonicalisation, vocabulary retrieval, mart facts) and drops the study's tactical names ("closed
  task", "arm", "NEW", "rule-like", "presence path", "unit" until chosen). The spec opens with a
  glossary: each new concept, its artmind name, the existing term it extends, and the study name it
  replaces.
- [x] G5 **Identity kinds and naming (decided 2026-12-10).** One schema setting per class: identity decides
  how its entities are found; no separate extraction switch. `name` (vocabulary-linked), `category` (a
  shared label, e.g. EMOTION, theme, skill; vocabulary-linked; no conflicts/same-as), `occasion` (same name
  at the same time; kept as the identity rule; covers events, decisions, findings, transactions, plans),
  new `part` (found by document structure; key = stated number, else place in the document version).
  Any kind: a declared identifier property, when present, is the key (generalises D1b; e.g. transaction
  id, SAR reference, contract number). Occasion identity gives name + when only; who/where are roles a
  class declares. "Happening" = an entity of an occasion class everywhere; EVENT is an ordinary class.
  Names agreed so far: domain vocabulary, vocabulary linking, proposed name, part, numbered section,
  titled list + members, relation family, type family.
- [x] G4 (built P4a: code-resolved dates, `_valid_time_source`, undated stays undated) **Occasions carry when** (user, 2026-12-10): an occasion is what (name, type), when, who, where.
  "When" is valid time (`_valid_from`/`_valid_to`, precision, time of day, relative dates resolved by
  `temporal.parse_valid` against the document date), not a relationship; it is already the occasion's
  key token. The spec makes all four explicit parts of the occasion contract.
- [ ] G6 (→ roadmap P8) **Schema rework** (user, 2026-12-10; part of the spec and its rollout): redo every domain schema to
  the new rules. 17 packaged (`artmind/domains/schemas/`: 8 banking.*, banking, contracts, fiction,
  general, personal_journal, project_governance, research_papers, sales_collateral, technical_paper) and
  the vault-only ones (contracts_vector, team_responses in nbs_audit_2026; performance_management in
  my_work; writings in my_writings). Per class: identity kind (name / category / occasion / part) and an
  identifier property where the documents state one; occasion classes declare who/where roles; every
  relationship name declares its role (who / where / about / why) where it touches an occasion; every
  declared type names its family; free-text properties of parts removed (text read by span); prompts
  rewritten for vocabulary linking and part classification; extraction-era workarounds (e.g. "skip
  boilerplate", coined-name guidance) removed. `domains validate` gains the checks; `create-schema` skill
  and its references updated; vault schemas reach vaults only via `artmind init --force` or by hand
  (user's committed files), so the spec includes a per-vault migration step and re-extraction.
- [x] G7 **Rollout = a new v2 vault per existing vault** (user, 2026-12-10): copy the documents, take the new
  schemas, run the full pipeline cleanly; no in-place migration. Spec §12 lists what does not come from the
  documents and how each is carried or rebuilt (curation records, same_as.yaml, name_corrections, views,
  topic plans, insights/mart config, table mappings + structured tables, preprocess bindings, benchmark
  labels, review dossiers), the cutover for note vaults edited live in Obsidian, and whether the new
  artmind must still serve v1 vaults during the parallel run.
- [ ] G2 (→ P6 Task 7 warnings + guidance; the two brain01 views rewritten in P9) View equivalents (from D3): `trips_by_year` and `meetings_in_range` rewritten on G1's
  declarations; compared with the current views on today's graph (must find at least what they find)
  and on the lean arm; then the old journal benchmark re-run with them.

**Pre-design steps** (added 2026-12-10)
- [x] P1 (done 2026-12-10, note 15) Map of what artmind already has: the current extraction pipeline and every existing mechanism a
  design concept would extend (chunk `header_path`, `canonicalize.retrieve_vocabulary`, occasion keys,
  `document_entity`, `table2graph`, identity kinds, mart, views, insights), with their names (feeds G3).
  Note 15.
- [x] P2 (done 2026-12-10: `acceptance/`; 46 questions, banking Q201-Q216 in repo, journal Q301-Q315 in kgx_brain_a and contracts Q401-Q415 in shadow_audit_2026, private) Acceptance questions written before the design (V2 brought forward): questions only the graph
  answers, each tagged with the concept it tests and an expected answer with evidence. Banking in the
  repo; journal and contracts stay in local vaults (private).
- [x] P3 **Decided 2026-12-10.** Third pilot corpus: contracts in shadow_audit_2026 (33, baseline graph).
  Plus a new local vault `kgx_story_sales` (Neo4j :7700): fiction (The Adventure of the Copper Beeches,
  `fiction` schema) and four sales decks (`sales_collateral` schema), ingested with today's pipeline
  (fiction 11 min, 195 observations, 565 relationships; decks 24 min, 336 / 965). Public test data, so
  its acceptance questions can go in the repo. Paper check against every packaged schema in the spec.
- [x] S1 Answered by B2 (derivation tag; readers default to stated).
- [x] S2 **Decided 2026-12-10: a.** A titled list is one part; its items are not offered for classification
  separately and become its members (D1c).
- [x] S3 Answered by B4's carve-out (part free text filled by code from the part's text).
- [x] S4 Answered by B3 (type -> family declared in the schema; no force).
- [x] S5 **Decided 2026-12-10: one structure parse, used twice.** A pass over the whole markdown body (not
  chunks; not docling's model) builds a tree: sections by heading level, numbered clauses (incl. plain
  "12.3 Text" lines, depth from the dots), lists + items, tables + rows, each with its span, path, number
  and title; staged as `structure.json` (no text). (1) **Passages follow the structure** for any document
  that has it: cut at clause/item/section boundaries, a short clause kept whole, each passage carrying its
  clause number and path (`SPLIT_VERSION` bump; rebuilt by the sweep, no LLM). (2) **Parts** are built from
  the same tree for domains with `identity: part` classes; classification batched by section, about one
  call per chunk (banking pilot ~10-15 min / ~$1.6; contracts ~60-90 min / ~$12; none for domains without
  part classes; parse 0.3 s for all of banking). Chunk packing for LLM calls unchanged. **Clause lookup**
  by document + clause number in scope (passages give the text, parts the identity). No duplication: a
  part stores name, class, type, measures, number and span, never its full text (readers fetch it by span;
  refines B4's carve-out); a class is found one way only (vocabulary linking never offers part classes).
  Cheaper variant to measure, not decide: classify parts inside the vocabulary-linking call.
- [x] B1 **Decided 2026-12-10: option a, closed role list: who / where / about / why.** Each relationship
  name in the schema declares one role; code copies it onto the edge (`role`) at commit; the LLM still
  picks the relationship name. Entities unchanged. "What happened" = the occasion's name and type; "when"
  = valid time. "who" covers agent, participant and affected (the name keeps the nuance); presence =
  who + where of one occasion, or a direct `where` edge. `why` kept (mostly occasion -> occasion);
  stability checked in V1. Not chosen: roles replacing names; per-schema relation families.
- [x] B2 **Decided 2026-12-10.** `_derivation: stated | inferred | interpreted` on every relationship
  (incl. B1's role edges) and on occasion observations only (named entities, categories and parts are
  stated by construction; identity merges are recorded by canonicalisation/SAME_AS). The model proposes
  stated/inferred, code checks (word overlap downgrades to inferred; preprocessed or repaired text is
  `interpreted`). Stored in staging, on `:Observation` / `ASSERTS_RELATION`, merged on `RELATES_TO` and
  occasion `:Entity` (stated if any document states it, plus counts), and as a mart column. Extraction
  still asks for implied facts; **readers (views, mart, queries) default to stated only**, inferred on
  request. Property values keep property-audit's overlap measure. Answers S1.
- [x] B3 **Decided 2026-12-10: no "force" facet.** Each declared type names its family in the schema
  (e.g. `approval_threshold: {family: authority}`), so every part's type (a closed choice, note 14) maps to a
  family deterministically; fixes mart coverage (R3) and replaces per-vault family declarations. Force
  (must / must_not / may / decides) parked until V2 questions need cross-schema modality filtering.
- [x] B4 **Dropped 2026-12-10** (little retrieval value: 3 of 46 acceptance questions; owners come from
  direct relationships; mart keeps `from_properties`). Kept for stability (answers S3): free-text
  properties of parts are filled by code from the part's own text, never paraphrased by the model.
- [x] B5 **Dropped for now 2026-12-10.** A later attribution pass (shaped like `ingest
  backfill-properties`: one call per chunk with facts, from staged text) can add it if a use case
  (e.g. insights) needs it. Constraints kept now: `_derivation` open to a later `reported` value;
  relationships keep their chunk and a context sentence; the spec says whether such a pass re-runs
  after re-extraction or is stored as an overlay.
- [x] B6 **Decided 2026-12-10: c + b.** Citation resolution ("the Agreement") uses the citing document's
  own reference to the framework it amends (`document_entity` already extracts it); no document-scoped
  vocabulary. Definitions sections are titled lists (D1a) whose members are the defined terms,
  searchable, not used for linking.
- [x] B7 **Decided 2026-12-10: b.** A described, unnamed person (e.g. "man in grey suit") is accepted only
  when it fills an occasion's `who` role (B1): a document-scoped entity named by its description, kept
  out of the domain vocabulary and review queue; document canonicalisation links it to the named person
  with a same-as edge when the same document reveals who it is. Test on the fiction questions.
- [x] B8 **Dropped 2026-12-10.** Dates are enough; no ordering rule, position property or NEXT edges.
- [x] B9 **Decided 2026-12-10: a.** A drop log on every ingest (each item code rejects, with its reason:
  undeclared relationship, unlinked endpoint, undeclared property, parse failure), counts per reason in
  `job-status`; plus an on-demand, sampled reconstruction check (a model that never saw the source
  regenerates a chunk's claims from the graph; share of claims, roles and dates that survive), run like
  `retrieval eval`, not part of ingest. Gives V1/V3 an extraction-recall number. (built P7: `artmind extraction drops`, `artmind extraction check`)
- [x] B10 **Decided 2026-12-10: b, no prose mode.** Behaviours hang off existing declarations: identity kinds
  (part, occasion), roles (B1, B7), preprocess bindings (condensing). `create-schema` guidance says which
  to use for dense, narrative and promotional text.
- [x] E1 (built P4a: linking prompt names what happened) Name every occasion (short phrase of what happened; type stays the label). Restores happenings
  by term, meetings view, same-day occasion identity, mart happening facts (note 12).
- [x] E2 (built P4a as who/where/about/why role edges) Always emit occasion who/where as PARTICIPATES_IN / OCCURS_AT (narrator for first person): the
  presence path; C already reaches 82 % of A's trip notes with presence paths (note 12).
- [x] E3 (types declared and checked in P4a/P5a; built P6 Task 4: mart rows take `family` from the schema's `types:` map, declaration overrides) Type for every mart mention: EMOTION has none in C (84 rows); named-class entities get none in
  banking B (all 116 rows null family) (note 11).
- [x] E4 (built as parts, P5a/P5b) Structure-anchored rule units (D1, D2) (note 11).
- [x] E4b ~~Cross-version unit matcher~~ dropped by D2a; only units with their own code key on it.
- [x] E4c (built P1 as `identity: part` + `identity_tools_apply`) `identity: unit` in schema validation and the identity tools' skip lists.
- [x] E5 (built P4a/P4b: proposed names, document-scoped, promoted) NEW for named things the vocabulary missed (banking 4 of 40 missing) (note 11).
- [x] E6 (done 2026-12-10, note 13: code drops <=1 %; the prompt asks for few facts per linked pair (2.2 vs 0.1 per ROLE_ACTOR); fewer endpoints (banking ~31 %, journal ~61 %); labels and occasion-to-occasion cannot be endpoints; occasion edges take the first declared predicate) Find why relations are few (banking 451 vs 6,634; journal 796 vs 2,592): prompt cap or code
  drop (notes 11, 12).
- [ ] E7 (→ P9 verification, acceptance sets) Plans: C 10 vs A 48 (open loops); re-check after E1 (note 12).
- [x] E8 (built P4a: occasion `context`; stated needs it in the chunk) Context line per occasion (C: 88 mention rows without a sentence) (note 11).
- [x] E9 (built P3 `vocabulary.propose`) Vocabulary proposal drops filename forms (`policy_aml` as POLICY) (note 11).
- [x] E10 (dropped 2026-12-12: study arm superseded by the built pipeline) Re-extract journal B if kept (341 malformed predicates, pre-fix) (note 12).

**artmind bugs found** (outside the study; not fixed, user said not now 2026-12-10)
- [x] F1 (built P6 Task 10: `--domain` repeatable, `--id RECORD_ID`, restore with the document's own domain) `ingest unsupersede` cannot undo a cross-domain supersession (note 10).
- [x] F2 (built P6 Task 9: `ingest supersession-proposals list|accept|reject`; `list --applied` for earlier ones) Adjudicator `superseded` verdict retires unrelated documents (3 of 3 wrong); make it a proposal
  or require a declaration / title family (note 10).
- [x] F3 (built P6 Task 11: `{value, unit}` flattens to one value; schema declaration still in P8) Banking schema: nested-object property `response_time` dropped (note 10).
- [x] F4 (built P6 Task 7: `views validate|test|save` lint warnings; create-view guidance) `create-view` skill: warn against single-predicate and name-substring views (note 12).

**Verification and benchmarks**
- [ ] V1 (→ P9 verification) Re-run the check sets of notes 11 (banking) and 12 (journal) on every new arm.
- [~] V2 (questions written: `acceptance/`, 5 sets; run in P9) Benchmark questions that need the graph: meetings in a month, trips with someone, open plans,
  lists and counts, who owns X, all approval thresholds (note 10 Open 3).
- [ ] V3 (→ P9, C10 cost lines) Ingest time and cost of each fixed arm vs A and C.
- [x] V4 (done 2026-12-10, note 14: class kappa 0.87 banking / 0.96 contracts; flips are list-vs-member granularity; types overlap 17-25 %; free-text properties churn; <=205 units per chunk fits one call; gateway caches identical prompts) Run-to-run agreement of the structure-unit classification (if E4 is built).
- [ ] V5 The 17 banking questions partial in all runs: one trace each (note 10 Open 4).

**Housekeeping**
- [ ] H1 Study scripts take paths as arguments; delete each once moved into code or `test/`.
- [ ] H2 Scratchpad results not yet in notes are lost on reboot (run ids, probe JSON); notes hold the numbers.
- [ ] H3 Pilot vaults (`kgx_bank_*`, `kgx_brain_*`) and their Neo4j containers stay until the study ends;
  brain pilot vaults now hold copied views/mart/insights config and an insights snapshot.

## Later / parked

- Schema rework for happenings (see Findings): one happening class with non-overlapping `kind`s,
  area of life as a property, PLAN apart, STATE_CHANGE folded in, PERSON's relation to the narrator
  as a relation, IDEA as a category or dropped. Test: two runs put the same text in the same place.
- Arm A + seed: today's pipeline with the reviewed vocabulary, to separate vocabulary from closed task
  (lower priority now that C shows the reviewed vocabulary is not needed).
- Re-run B with the fixed prompt, to separate the prompt fix from the vocabulary in C vs B (optional).
- Larger stability sample (10 notes x 2 runs is too small for relationships and happenings).
- Vocabulary stage UX: CLI `artmind vocab ...`, admin Curate pane, plugin (note 06).

## Decisions

- Everything here is an experiment; formalise only if the pilot shows it pays (user, 2026-12-09).
- A vocabulary built by a fast LLM pass over the documents to ingest, then human approval, is the
  candidate ingestion step; approval must not block extraction (note 06).
- New pilot vaults, `--localOnly`, never pushed; existing vaults are not reused.
- glm-5-3 dropped (stalled); gpt-6-luna done (note 04).
- Study scripts are kept in `scripts/` only until moved into code or `test/`; then deleted (user, 2026-12-09).

## Findings so far (details in notes)

- Named-entity identity was already fairly stable (0.84); happenings and relationships are the unstable parts (note 07).
- Closed task: stable identity (0.87-0.95), 4-7x faster per chunk; relationship and happening gains not reliable at this sample size (note 07).
- Pilot run: B (closed) 44 min vs A 130 min for 129 notes; B's graph has a third fewer entities, 35 vs 82 relation types, generated text 2x the source vs 9.7x.
- B put happenings in EVENT and none in PLAN or STATE_CHANGE: the closed prompt showed type lists without class descriptions. Underneath, EVENT vs ACTIVITY splits on judged significance and their type lists measure different things; the open pipeline's two runs disagree too.
- Final shape, 129 notes (brain01 / A / B): entity keys 1,170 / 1,379 / 729; seen once 91% / 92% / 80%; relation types 88 / 74 / 38; generated text 9.8x / 12.4x / 2.0x the source; persons sharing a first word 27 / 25 / 31.
- Proposal pass (no seed, no graph): 523 proposed things -> 114 kept (in 2+ notes), 94% of them match a reviewed entry. Recovers 74/83 (89%) of recurring reviewed seed entries and 21/53 graph-derived ones (mostly generic places and objects); 92% of alias forms; 4 splits, 7 over-merges. Happening types it invents share nothing with the schema's examples; 7 of its 20 emotion labels are in the reviewed 80.
- Persons sharing a first word is not a duplicate signal: all groups are different people or the "Dr." prefix; A splits 2 doctors (surname-only + full name), B none (note 08).
- Benchmark (14 questions x 3 runs, correct=1, partial=0.5): A 0.762, B 0.774. No wrong answers in either arm. Identical on 9 questions; B better on Q24 (2/1/0 vs 0/3/0) and Q105 (1/2/0 vs 0/3/0), A better on Q14 (3/0/0 vs 2/1/0) and Q107 (1/2/0 vs 0/3/0). Q02, Q03, Q10, Q27 partial in every run of both arms: a retrieval or question limit, not extraction. A third of the graph and a sixth of the generated text cost no answer quality.
- Prompt fix (12 plan-heavy notes): occasions EVENT/ACTIVITY/PLAN/STATE_CHANGE went from 20/0/0/0 (B staged) to 18/6/4/1; A has 37/31/9/4 on the same notes. The role-named person came from a graph-derived vocabulary entry, now dropped at load.
- Arm C (closed task + proposed, unreviewed vocabulary): 43 min; entity keys 689, seen once 84%, 38 relation types, generated text 1.8x, persons sharing a first word 22; occasions 160/72/10/3. Benchmark 0.780 (41 graded) vs A 0.762, B 0.774; no wrong answers. The reviewed vocabulary is not what made B work (note 08 §8).
- Benchmark runs depend on the agent gateway: one C attempt lost all 42 turns to a 403 policy deny on Sonnet 5.5; check turn `status` before reading a score.
- Banking pilot (note 10; arm letters differ from brain01: here C = chunks only): A 0.648 / B 0.639 / C 0.644 over
  108 answers each, every section within 1-2 answers; ingest 259 / 126 / 11 min; answers 45 / 33 / 34 s.
  B: 910 entity keys vs A 3,315, 451 relations vs 6,634, generated text 0.3x vs 3.4x the source.
  17 of 36 questions partial in all 9 runs. No pilot vault was refined, so none had the 5 adjudicator
  supersessions banking_corpus has: the supersession and conflict sections did not test the graph.
- Banking refined (note 10): the 5 supersessions are declared by the documents (`detect-supersession`, no LLM, works for
  chunks only too). Adjudicator: A 55 / B 13 conflicts; its 3 applied supersessions were all wrong and were undone.
  Supersession and conflict sections after refinement: A 0.700, B 0.678, C 0.744 (before 0.733 / 0.711 / 0.722): noise.
- Lean graph, banking (note 11): the benchmark agent barely reads entities (`pattern10` returns chunk text), so scores
  cannot show graph loss. Read-only probes: B finds 30/40 named things vs 34, owners 42/63 vs 49, median connections
  2 vs 9.5, rule-like classes 7-32 % kept, happenings 0 (occasions named by type), mart happening facts 6 vs 65;
  B has fewer duplicates. Cause: coverage capped by the vocabulary (NEW only for proper names).
- Lean graph, journal (note 12): agent uses entity-resolve/context in ~1/3 of calls; all 17 replayed lookups found
  in every arm, evidence per entity up (median chunks 2 / 7 / 12). Broken in B and C: both brain01 views,
  happenings by term, open loops; occasions all named by type (680 / 199 / 245). B still has 341 malformed
  predicate relations (pre-fix).
- Bug found and fixed: a declared relation with a property note (`participates_in (properties: ...)`) was used whole as the predicate.

## Notes

01 review, 02 NVIDIA Auto Ontology, 03 pilot plan, 04 step-0 results, 06 vocabulary step, 07 closed-task results, 08 brain01 pilot results, 09 banking vocabulary, 10 banking pilot, 11 lean-graph regressions, 12 lean graph on the journal.

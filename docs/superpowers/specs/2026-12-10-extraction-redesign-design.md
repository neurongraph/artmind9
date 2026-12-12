# Schema-led extraction: domain vocabulary, identity kinds, occasions and parts

Status: draft for review, 2026-12-10. Design only: nothing here is built (decision D4). Evidence and
every decision referenced as D/G/B/S/E/V are in `docs/kg-extraction-study/` (register `00-status.md`,
notes 06-16; acceptance questions in `acceptance/`).

Privacy: two of the study corpora are private (a personal journal, contracts). This spec carries counts
only from them; examples use the public banking corpus and the public test documents (a Sherlock Holmes
story, four sales decks).

---

## 1. Why

Extraction today asks the LLM, chunk by chunk, to find and name entities, properties and relationships
openly, then repairs identity afterwards (canonicalisation, same-as review). Measured on a banking corpus
(63 documents) and a personal journal (129 notes):

- **Names drift.** 39 % of banking's descriptive entities (provisions, steps, controls) carry names the
  text does not hold; re-extraction renames them.
- **Identity work is crowded.** 1,029 same-entity proposals in banking; 91 % of journal entities are seen once.
- **It is slow and costly.** Banking 259 min, journal 130 min; generated text 3.4x (banking) and 9.8x
  (journal) the source.

An experiment that instead **links** mentions to a reviewed or proposed list of known names kept answer
quality on both benchmarks (banking 0.648 vs 0.639; journal 0.762 vs 0.780), was 2-3x faster, and gave
stable identity (0.87-0.95). But it lost graph features the benchmarks did not test (notes 11, 12):
named happenings (all occasions named by their type), presence (who went where), plans, rule-like
classes (POLICY_PROVISION 237 → 17), relationships (banking 6,634 → 451) and mart coverage.

This design keeps the gain and recovers the features, in a way that is declared by each domain's schema
rather than written for two corpora.

## 2. Glossary

New concepts use artmind's existing terms where one exists (G3). Study names are listed so the notes can
be read against this spec; none of them appear in code.

| Concept | artmind name | Extends | Study name it replaces |
|---|---|---|---|
| A domain's reviewed list of known things: names, aliases, class | **domain vocabulary** | `canonicalize.retrieve_vocabulary` (per-document ANN list), identity seed | vocabulary stage, vocabulary json |
| Linking each mention in a chunk to a domain-vocabulary entry | **vocabulary linking** | entities step + canonicalisation | closed task |
| A name the vocabulary does not hold yet, captured and queued for review | **proposed name** | canonicalisation's "keep as is" | NEW |
| How a class's entities are found and keyed | **identity kind**: `name`, `category`, `occasion`, `part` | `identity:` (`schema_validate.class_identity`) | — |
| A shared label, not an individual (EMOTION, theme, skill) | `category` (existing) | — | label class |
| Something that happened: what, when, who, where (about, why) | **occasion**; an entity of an occasion class is a **happening** | `identity: occasion`, `query happenings`, mart `fact_happening` | occasion |
| A piece of a document found by its structure | **part** (`identity: part`) | — | unit, rule-like class |
| A numbered heading with a title; a heading or lead-in followed by items | **numbered section**; **titled list** and its **members** | — | named clause, named list |
| The document's own structure below the chunk | **structure tree** (`structure.json`) | `header_path` | structure pass |
| A stated identifier that keys an entity whatever its kind | **identifier property** | `aggregate_key(identity=)` | strong identifier |
| One of four fixed roles an occasion edge plays | **role**: `who`, `where`, `about`, `why` | mart `rel_type` as role | presence path |
| A schema-declared grouping of type labels | **type family** | mart `dimensions.type.families` | — |
| Whether the text says a fact or the model concluded it | **derivation**: `stated`, `inferred`, `interpreted` | property-audit `inferred` share | — |
| The first-person author of a domain | **narrator** (existing) | `domain_config.narrator` | — |

## 3. Goals and non-goals

Goals
- **Stable output**: the same text gives the same entities, names, keys and roles run to run.
- **Declared, not hard-coded**: every behaviour follows from the schema; no class, predicate or word
  list for one corpus in code (G1; the current hard-coded assumptions are listed in §9.6).
- **Recover every measured regression** (§4), checked by the acceptance questions (§13).
- **Keep the cost and time gain** of vocabulary linking.
- **Every schema** reworked to the new rules (§11); rollout to fresh v2 vaults (§12).

Non-goals
- Changing retrieval ranking (survey, vector-text, orient), except passage boundaries (§6.2).
- The artmind bugs found during the study (F1-F4): fixed separately.
- Speaker attribution ("who claims it"), a cross-schema modality facet, occasion ordering: considered and
  dropped or parked (B5, B3, B8; §14).

## 4. Requirements

| # | Requirement | Measured gap (today → vocabulary-linking experiment) | Where |
|---|---|---|---|
| R1 | Every occasion named by what happened | happenings by term 24/20/14/5/12 → 0; meetings view 48 → 0 | §6.4 |
| R2 | Occasions state when, who, where explicitly | narrator-at-place via WENT_TO 163 → 31 pairs | §6.4, §7.4 |
| R3 | Every mart fact in a declared type family | banking mention rows in a family 19 % → 0 % | §7.5, §9.1 |
| R4 | Descriptive classes found by document structure, stably | POLICY_PROVISION 237 → 17; 39 % of today's names coined | §6.5 |
| R5 | Numbered sections keyed on document + number; citations resolve | new (contracts: 4,102 clause citations in 198 documents) | §7.3, §8.3 |
| R6 | Titled-list items as members | new | §6.5 |
| R7 | Names the vocabulary misses still captured | banking 4 of 40 named things missing | §6.3, §10 |
| R8 | Relationships not lost | banking 6,634 → 451; journal 2,592 → 796 | §6.6 |
| R9 | Plans kept | 48 → 10 | §6.4, §11 |
| R10 | A context sentence on every occasion and relationship | 88 mention rows without one | §6.4, §6.6 |
| R11 | Vocabulary proposal without filename forms | `policy_aml` proposed as a POLICY | §10 |
| R12 | Views, mart, insights and happenings read declarations, never predicate names or name words | trips view misses a third of trips even today | §9 |
| R13 | Extraction loss measurable | none today; note 13 needed a replay of logs | §6.8, §13 |

## 5. Decisions this design rests on

| Id | Decision |
|---|---|
| D1, D1a | Descriptive classes are found by document structure; numbered sections and titled lists deterministically. Prose-only rules are left to text retrieval. |
| D1b | A numbered section is keyed on document + number; a later version with the same number and title keeps the key; citations from other documents link to it. |
| D1c, S2 | A titled list is one part; its items are its members, not classified separately. |
| D2, D2a | Parts are ordinary observations and entities, guarded from identity tools by their identity kind. Without a stated identifier a part's key is scoped to its document version. |
| G5 | Four identity kinds; identity decides how entities are found; a declared identifier property overrides. |
| G4 | Occasions carry what, when (valid time), who, where. |
| B1 | Closed role list `who / where / about / why`; each relationship name declares its role. |
| B2 | `_derivation` on relationships and occasions; readers default to stated. |
| B3 | Each declared type names its family; no modality facet. |
| B4 | Concept-valued properties stay properties; parts' free text is read from the document, never paraphrased. |
| B6 | "the Agreement" resolves through the citing document's own reference; definitions are a titled list. |
| B7 | A described, unnamed person is accepted only as an occasion's `who`. |
| B9 | A drop log on every ingest; an on-demand sampled reconstruction check. |
| B10 | No prose mode; behaviours hang off identity kinds, roles and preprocess bindings. |
| S5 | One structure parse used twice: passage boundaries and parts. Clause lookup in scope. |
| G6, G7 | Every schema reworked; rollout to fresh v2 vaults with a full ingest. |

## 6. Pipeline

### 6.1 Order for one document

| # | Step | LLM | Changed? |
|---|---|---|---|
| 0 | Conversion, preprocess | as today | no |
| 1 | **Structure tree** from the markdown body | no | **new** (§6.2) |
| 2 | Chunking (packing for LLM calls) | no | no |
| 3 | Chunk dates, document context (summary + outline) | 1 per document | no |
| 4 | **Candidate names** per chunk from the domain vocabulary | no | **new**, replaces per-document ANN retrieval (§6.3) |
| 5 | **Vocabulary linking**: mentions, occasions (with their role edges), categories, per chunk | 1 per chunk | **replaces** the entities prompt |
| 5b | **Relationships** over the validated mentions and occasions, per chunk | 1 per chunk | **replaces** the relationships prompt (§6.4) |
| 6 | **Part classification**: class, type, measures per part, by section | ~1 per chunk, part domains only | **new** (§6.5) |
| 7 | Properties for linked entities and occasions (schema-only keys) | 1 per chunk with declared properties | kept |
| 8 | **Code checks**: spans, links, roles, derivation, dates; drop log | no | **new** (§6.8) |
| 9 | Document-level identity: described people, document entity fold, citations | 0-1 per document | narrowed (§6.7) |
| 10 | Observations, loss guard, summaries, staging, commit, projection, embeddings | as today | new fields only |
| 11 | **Passages cut on the structure tree** | no | **changed** (§6.2) |

A chunks-only domain (`graph_extraction: false`) runs 0-3 and 10-11 as today, plus the structure tree.

### 6.2 Structure tree

One deterministic pass over the whole markdown body (not chunks, not docling's model, which exists only
for converted files and is deleted after rendering). It yields a tree whose nodes are:

| Node | Recognised by |
|---|---|
| section | markdown heading (any level); its number and title split off (`12.3 Cap on Liability`) |
| numbered section | a heading with a leading number, or a plain line opening with a clause number (`12.3 The Supplier...`); depth = count of number segments |
| titled item | a list item or paragraph opening with a bold title (`**Termination for Convenience.** ...`) |
| titled list | a heading, or a line ending in `:`, followed directly by list items |
| item | a list item (nesting kept) |
| table, row | a markdown table; each body row with its first cell |

Each node records: kind, span (`char_start`, `char_end` in the body), path (titles from the root, e.g.
`12 Liability › 12.3 Cap on Liability`), number if any, title if any, parent. No text is stored (the body
holds it). Staged as `<doc>/structure.json` with `STRUCTURE_VERSION`; cheap (0.3 s for all of banking).

The tree is used twice:

1. **Passages follow it** (every domain, every document with structure). `passages.split` cuts at node
   boundaries, keeps a node shorter than the passage size whole, packs small siblings, and splits a long
   node at sentence ends as today. Each passage carries the path and number of the node it starts in.
   `SPLIT_VERSION` bumps; the sweep rebuilds passages with no LLM. A search hit is then a whole clause.
2. **Parts are built from it** for domains whose schema has `identity: part` classes (§6.5).

Chunk packing for LLM calls is unchanged (changing it would re-key every chunk cache and summary). A part
or passage that straddles two chunks names both chunks (`chunk_ids`).

### 6.3 Candidate names (replaces per-document retrieval)

For each chunk, code builds the candidate list the linking call may use:

1. **Exact forms**: every domain-vocabulary entry (accepted or pending) any of whose normalised forms
   (name, aliases, derived forms such as first name + surname initial) occurs in the chunk.
2. **The narrator**, first, when the domain declares one.
3. **Document-scoped names** already linked earlier in the same document (so a later "she" or "the
   Supplier" has a target).
4. Capped (60 today; tuned in V3). A cap hit is logged.

No ANN retrieval on the critical path. The candidate list is deterministic for a given vocabulary and
chunk, which is what makes re-extraction stable.

### 6.4 Vocabulary linking and relationships (two calls per chunk)

Input: the chunk with its document-context block, the candidates (numbered), the classes by identity
kind with their descriptions and declared types, the declared relationship names with their roles.
Part classes are **never offered** here (a class is found one way only).

**Call 1, linking.** The model answers, compactly:

- **mentions**: each a span, linked to a candidate number, or `proposed` with a name and class
  (§10 admission rule), for `name` classes; for `category` classes, a label from the class's list.
- **occasions**: each with
  - `what`: a short name of what happened (never just the type) and a type from the class's list;
  - `when`: the date phrase as written, or none (code resolves it, §8.1);
  - `who`, `where`, `about`, `why`: mention references (or another occasion for `about`/`why`), each
    with the relationship name the schema declares for that role and pair;
  - `context`: the sentence it came from;
  - `derivation`: `stated` or `inferred`.

Code validates call 1 (§6.8) before call 2.

**Call 2, relationships.** Input: the chunk, its document-context block, the **validated** mentions and
occasions by id, and the declared relationship names per pair. Output, compact: source id, target id,
relationship name, `derivation`, context sentence. The instruction asks for **coverage**, with today's
relationships-prompt cues: every pair the text relates, mention by mention, several names per pair,
implied relationships allowed and tagged, at least one relationship per mention where the text gives
one. Occasions may be related to each other (`about`, `why`). Occasion role edges stay in call 1.

Rules the prompt carries (from the schema, not hard-coded):
- An occasion class's declared `who`/`where` are required when the text gives them; a first-person
  occasion's `who` includes the narrator.
- A described, unnamed person ("a man in a grey suit") is accepted **only** as an occasion's `who`
  (B7): it becomes a document-scoped entity named by its description.
- Plans are occasions of a plan class with a future `when` or none; the prompt names them as such (R9).
- Category labels attach to a subject (who felt it, which occasion), so they can be relationship
  endpoints (note 13).

Why two calls (decided C2, measured in note 17, 30 chunks per corpus, two runs): endpoint-matched recall
against today's relationships call on its own entities was journal 0.847 (one call) / 0.906 (two) vs
0.861, banking 0.721 / 0.773 vs 0.849. One call misses the 10 % rule on banking; two calls pass in both.
The second call adds 40-45 % to this stage's cost (banking ~$0.6, contracts ~$7 per full corpus) and no
wall time (the single call's long answer was the slow tail). The larger remaining banking gap is missing
endpoints (21 % of today's relationships have both ends among the new entities), which parts (§6.5)
address; recall is measured again once parts exist.

### 6.5 Parts

For domains with part classes:

1. **Candidates from the tree.** Every numbered section, titled item, titled list, section, item outside
   a titled list, and table row is a candidate part. A titled list is one candidate; its items are
   **not** offered (S2) and become its members.
2. **Classification call**, batched by section (≤ ~400 candidates, ≤ 20 k answer chars per call; note 14):
   for each numbered candidate the model returns a part class or `none`, a type from that class's
   declared list, and the class's declared **measure and closed-value** properties (amount, period,
   currency, threshold...). It answers only for classified candidates, by number. It names nothing.
3. **Name** = the node's title, else its leading phrase (to the first sentence end, ≤ 12 words), else the
   row's first cell. Computed by code.
4. **Text** is never copied into a property: readers fetch it by span (B4; no duplication with chunks
   and passages). Free-text properties are not declared on part classes (§11).
5. **Members**: each item of a titled list is linked to the list part (`HAS_MEMBER`, reserved). An item
   that names a vocabulary entry links to that entity; any other item stays a member node of the list
   (a part of the same class family, unclassified, keyed by position).
6. **Links from parts**: mentions inside a part (a role, a system, a regulation) are linked by the same
   vocabulary candidates (§6.3) in the same call, with a declared relationship name, so a provision
   links to its owner and the regulation it applies.

Cost: about one call per chunk in part domains (banking pilot ~10-15 min, ~$1.6; contracts ~60-90 min,
~$12); none elsewhere. A variant classifying parts inside the linking call is measured in V3, not decided.

### 6.6 Relationships and roles

- Every relationship name in the schema declares its **role** when it has an occasion at one end:
  `who`, `where`, `about`, `why` (§11). Code copies the role onto the relationship at commit.
- Relationships between non-occasions (OWNS, REPORTS_TO, AMENDS) carry no role.
- Each relationship keeps its chunk and context sentence (R10; and B5's constraint, so a later
  attribution pass can find the sentence).
- Code adds structural relationships deterministically: `HAS_MEMBER` (titled list → item), and
  `CITES` / the schema's citation name (§8.3).

### 6.7 Document-level identity

- **Proposed-name variants, by code first**: within a document, proposed names that differ only in case,
  spacing, a title (Mr, Dr, Ms), or as surname vs full name of the same class are folded deterministically.
- **Canonicalisation call, only for the rest**: described people (B7: link to the named person the same
  document reveals, as a same-as edge, never a merge) and variants code leaves ambiguous. Zero calls when a
  document has neither.
- **Document entity fold** (`document_entity.py`): unchanged.
- **Citations** (§8.3): resolved in code.

### 6.8 Code checks and the drop log

Every model answer is checked in code before staging; each rejection is recorded with its reason:

| Check | On failure |
|---|---|
| span occurs in the chunk | drop (`span_missing`) |
| candidate number exists; class matches | drop (`bad_link`) |
| proposed name passes the admission rule (§10) | drop (`not_admitted`) |
| relationship name declared for the pair and role | drop (`undeclared_relationship`) |
| endpoint resolves to a mention or occasion of this document | drop (`unlinked_endpoint`) |
| type in the class's declared list | type cleared (`undeclared_type`), entity kept |
| property declared for the class; measure parses | property dropped (`undeclared_property`) |
| declared property's value can be stored (not a nested object that is not a measure; no nested/empty list items) | value removed, entity kept (`unstorable_value`) |
| label's class is an occasion class and its value one of the class's types | kept as an occasion with no date (`label_as_occasion`); any other value is `bad_class` |
| `stated` but the content words are not in the chunk | derivation set to `inferred` (`downgraded`) |
| text came through preprocess or page repair | derivation set to `interpreted` |
| answer does not parse | chunk step fails (loss guard applies) |

The drop log is written per document to `logs/extraction-debug/<domain>/<doc>/drops.json` (private,
like all extraction debug), with counts per reason on the job's file row and in `job-status`.

## 7. Identity and keys

### 7.1 Identity kinds

One setting per class, `identity:`; it decides how the class's entities are found and keyed. There is no
separate extraction switch.

| Kind | Two mentions are the same when | Found by | Key | Identity tools |
|---|---|---|---|---|
| `name` | same name, same class | vocabulary linking | `name\|class\|domain` | all |
| `category` | same label (a shared concept, not an individual) | vocabulary linking, closed label list | `label\|class\|domain` | no conflicts, no same-as (as today) |
| `occasion` | same name at the same time | vocabulary linking (occasions) | `name~<date token>\|class\|domain` | same-as only within one date token (as today) |
| `part` | same stated number, else same place in the same document version | structure tree + classification | §7.3 | **none**: skipped by entity-resolve twins, same-as proposals and clustering, conflict pairing, vocabulary proposal, insights identity detectors |

Defaults stay as today (`recurrent` → `name`, `occurrent` → `occasion`); `part` and `category` are always
explicit. `schema_validate.class_identity` stays the one reader; the skip sites listed in note 15 §3 call
one helper, `identity_tools_apply(cls)`, instead of inline checks.

### 7.2 Identifier property (any kind)

A class may declare one property as its identifier:

```yaml
TRANSACTION:
  identity: occasion
  identifier: transaction_id
  properties:
    transaction_id: {description: "The transaction reference as written"}
```

When an observation has a value for it, the key is `<identifier value>|class|domain` (normalised: case,
spaces, leading zeros by the same rule as `document_entity`'s reference), whatever the identity kind.
Without a value, the kind's own key applies. `domains validate` checks that the identifier is a declared
property. Examples: transaction id, SAR reference, contract number, policy code.

### 7.3 Part keys

In order:

1. the class's identifier property, if the part states one (a control code `CTL-017`);
2. for a **numbered section**: `<document identity>#<number>`, where document identity is the
   document entity's reference when the schema declares one (contracts), else the document key's stem
   without version. The same number in a later version of the same document keeps the key **only if the
   title also matches** (normalised); otherwise the key gains `@<doc_version>`;
3. otherwise: `<document key>@<doc_version>#<path>`, path = node titles and positions
   (`Escalation Matrix/row:3`). Version-scoped (D2a): history is read at document level.

Member items: `<list key>/item:<n>`.

### 7.4 Occasion contract

| Part | Stored as | Required |
|---|---|---|
| what | `name` (what happened, short) + `type` (from the class's list) | name always; type when declared |
| when | valid time (§8.1); never a relationship | when the text gives one; undated stays undated |
| who | relationships with role `who` | when the text gives them; narrator for first person |
| where | relationships with role `where` | when the text gives one |
| about | relationships with role `about` (to an entity or another occasion) | optional |
| why | relationships with role `why` (usually another occasion) | optional |

"Presence" (who was where) = a `who` and a `where` of the same occasion, or a direct relationship whose
role is `where` from a person. Readers query this, never a predicate name.

### 7.5 Types and families

A class declares `types:` as a closed list (`type_examples:` stays accepted for classes with no part or
mart role, with a validate warning). Each type may name its family:

```yaml
types:
  approval_threshold: {family: authority}
  operational_limit: {family: limit}
  meeting: {family: work}
```

The family travels to observations (`type_family`) and the mart reads it (replacing per-vault
`families` / `families_by_name`). Overlapping types within a schema (17-25 % disagreement between
neighbouring classes, note 14) are a schema task (§11), not a code rule.

### 7.6 Derivation

`_derivation: stated | inferred | interpreted` on every relationship and every occasion observation
(named entities, categories and parts are stated by construction). The model proposes, code corrects
(§6.8). Stored in staging, on `:Observation` and `ASSERTS_RELATION`; merged on `RELATES_TO` and occasion
`:Entity` as `stated` if any document states it, with `stated_count` / `inferred_count`; a mart column.
The value list stays open to a later `reported` (B5).

## 8. Time, versions, amendments

### 8.1 When

An occasion's `when` is returned as the phrase written plus the model's own resolution. Code resolves the
phrase first: `temporal.parse_valid` for absolute forms, and a fixed set of relative patterns (weekdays,
last/next/this, N days/weeks/months ago or later, yesterday/tomorrow, month names; English by default,
overridable per schema) against the anchor date (`temporal.relative_anchor_date`), chaining only when the
phrase names its reference ("two days after the interview"). When code cannot resolve the phrase, the
model's resolution is used and marked `_valid_time_source: model`, so readers can tell derived dates from
concluded ones. Precision, ranges and time of day as
today. An occasion with no date keeps precision `none` and is never given the document date (so counts
per month stay honest).

### 8.2 Versions

Parts with version-scoped keys close with their document version: superseding v2 closes v2's parts and
v3's start (existing supersession machinery, `_valid_to_by`). Parts keyed by number and title carry over
and gain entity history across versions. `document-history` shows parts side by side by path.

### 8.3 Citations and amendments

Code finds clause citations in any document of the domain: `Clause|Section|Schedule|Paragraph <number>`
(the word list declared per schema under `citations:`, defaulting to the English list), resolved:

1. to the cited document: an explicit reference near the citation, else the citing document's own
   reference to the document it amends (`document_entity` extracts it), else unresolved (logged);
2. to the part keyed `<document identity>#<number>` (§7.3).

Resolved citations become relationships from the citing part (or document) to the cited part, named by
the schema (`AMENDS`, `REFERS_TO`; a citation phrase list maps "deleted and replaced", "amended" to
`AMENDS`, everything else to `REFERS_TO`). Unresolved citations stay in the text.

## 9. What reads the graph

### 9.1 Mart

- `mentions()` and `happenings()` read observations of declared classes as today; parts are ordinary
  observations, so no new query.
- `type_family` comes from the observation (§7.5); per-vault family declarations become optional overrides.
- The `sentence` column reads the part's text by span, or the occasion's context sentence.
- Person and place links read relationships by **role** (`who`, `where`) instead of `seed.edges` lists;
  `from_properties` and `same_chunk` stay as fallbacks. Default classes come from the schema (the classes
  that are targets of `who` / `where` relationships), not `"PERSON"` / `"LOCATION"`.
- A `derivation` column; facts default to stated.

### 9.2 Views

- `artmind-create-view` guidance and `views validate`: a view should read roles, families and identity
  kinds; a view matching one predicate name or words in names gets a warning (F4).
- brain01's `trips_by_year` and `meetings_in_range` are rewritten on roles and families, and must find at
  least what today's views find on today's graph (G2, §13).

### 9.3 Queries

- `query happenings`: classes from `classes_with_identity(occasion)`; participants and places by role
  (replaces `HAPPENING_PEOPLE_CLASSES` / `HAPPENING_PLACE_CLASSES`); stated by default, `--inferred`.
- `entity-context`, patterns: show `role` and `derivation` on relationships; part rows show their path and
  number, text fetched by span.
- **Clause lookup**: `artmind query part --document D (--number 12.3 | --path P) [--domain]` returns the part (a clause, step, row or any part)
  (identity, class, type, measures, members, citations in and out, versions) and its passages. Proxied,
  traced, read-only.
- `entity-resolve` skips part classes (identity tools do not apply).

### 9.4 Insights

- Identity detectors skip part classes (§7.1).
- `transitions` reads occasions whose type is in the `transition` family (joined, left, moved, married,
  promoted...: a change has a when, a who and often a where), not `TRANSITION_VERBS`; the old list survives
  only as `create-schema` guidance for which types belong in that family.
- `profile` anchor: the domain's narrator, not "the single PERSON with type self".
- `communities`, `same_as`, `narrate`: classes from the schema (the `who` / `where` target classes)
  instead of `PERSON` / `LOCATION` / `ORGANIZATION`.

### 9.5 Answerability and reviews

`reviews/answerability.py` pattern list reads roles instead of `WENT_TO`, `PERSON`, `LOCATION`.

### 9.6 Hard-coded assumptions removed

From note 15 §9: mart defaults `PERSON` / `LOCATION`; `HAPPENING_*_CLASSES`; insights `PERSON` / `self`
anchor, `kinship_ok`, `narrate` specials; `TRANSITION_VERBS`; answerability `WENT_TO`. English word lists
(`DOCUMENT_TYPE_WORDS`, occasion-date regexes, kinship lists) stay as defaults but become overridable per
schema. The experiment module (`artmind/experiments/closed_task.py`) and its journal word lists are
deleted; nothing from it is merged.

## 10. Domain vocabulary in production

### 10.1 Contract

One committed file per domain: `<ARTMIND_HOME>/domains/vocabulary/<domain>.yaml` (beside schemas; not
seeded). Entries: `id` (stable, given at proposal), `name`, `class`, `aliases`, `status`
(`accepted | pending | rejected`), `documents` (count), optional `disambiguator` (surname, role),
`source` (proposal, graph, user). The narrator and preprocess `name_corrections` read from it. Kin words split by kind: generic
language (mum, amma, mother) stays a shipped word list (`mart/data/kinship.yaml`, overridable per vault),
used only to **propose** aliases; who "Mum" is in this vault is an alias on her vocabulary entry, set by
review. `insights/aliases.yaml` and the mart's kinship lookup read the vocabulary's aliases instead of
their own lists. Category label lists and occasion type lists
stay in the schema (they are declarations, not discoveries).

### 10.2 Proposal

`artmind vocabulary propose --domain D [--match GLOB] [--dryRun]`: one short call per document (names, class,
variants; no descriptions, no relations), code-first where possible. Admission rules (R7, R11):
- a proposed name must occur in the text as written (span check);
- filename forms (lowercase with `_`, the document's own file stem) are dropped;
- a name seen in ≥ 2 documents becomes `pending`; one seen once stays out of the vocabulary and is
  linked only inside its document as a document-scoped name, unless its class is declared
  `admit: always` (e.g. ORGANIZATION in contracts, where one mention matters).
At extraction, a `proposed` mention of a name not in the vocabulary is staged as a document-scoped entity
and counted toward the next proposal.
**Promotion**: when a document-scoped name appears in a second document, it becomes a `pending` entry and
the entities in both documents are rekeyed to it in staging by the same mechanism as review (§10.3),
with no re-extraction.

### 10.3 Review does not block extraction

Linking uses accepted and pending entries. Review actions (accept, merge, rename, split, reject) are
tier-1 writes with `--dryRun` and an `effect` block naming the staged observations they rekey; links are
stored as entry ids, so a decision rewrites keys in staging deterministically, with no re-extraction.

### 10.4 Surfaces

- CLI: `artmind vocabulary propose | list | show | accept | merge | rename | split | reject`.
- Admin console: Curate → Vocabulary pane beside the same-as queue (evidence sentences, the documents a
  decision rekeys, batch actions).
- Obsidian plugin: a notice after sync with pending names; a deep link into the pane.
- `ingest sync` reports pending names; `job-status` carries the count.
- A new vault runs `vocabulary propose` over the whole corpus before its first ingest (§12).

## 11. Schema rework (G6)

Every schema is rewritten to these rules: 17 packaged (`artmind/domains/schemas/`: banking and its 8
children, contracts, fiction, general, personal_journal, project_governance, research_papers,
sales_collateral, technical_paper) and 4 vault-only (contracts_vector, team_responses,
performance_management, writings).

### 11.1 Per class

| Item | Rule |
|---|---|
| `identity` | explicit for every class: `name`, `category`, `occasion` or `part` |
| `identifier` | where the documents state an identifier |
| `types` | a closed list for every occasion, category and part class; each type names its `family` where the mart or views count it; overlapping types between neighbouring classes merged |
| properties | part classes: measures and closed values only (no free-text statement or summary keys); concept-valued properties stay properties |
| `admit` | `always` for name classes where one mention matters |
| prompts | per-class `guidance` rewritten for linking (what a mention of this class is) or classification (what makes a part this class); no naming guidance for parts |

### 11.2 Per relationship name

Each `relates_to` entry touching an occasion declares its role:

```yaml
relates_to:
  PERSON: [{name: PARTICIPATES_IN, role: who}, {name: ORGANISED, role: who}]
  LOCATION: [{name: OCCURS_AT, role: where}]
  EVENT: [{name: CAUSED_BY, role: why}]
```

The list form (`[REL, ...]`) stays valid for relationships between non-occasions.

### 11.3 Happenings (the parked rework, folded in)

Journal-style schemas get one occasion class per kind of happening with non-overlapping types (the
EVENT / ACTIVITY overlap measured in note 08), PLAN as its own occasion class, STATE_CHANGE folded into
the happening classes as a type, a person's relation to the narrator as a relationship, IDEA as a
category or dropped. Test: two runs put the same text in the same class and type (V1).

### 11.4 Which schemas get part classes (paper check, P3)

| Schema | Part classes | Occasions | Notes |
|---|---|---|---|
| banking.* (policy, sop_guides, risk_governance, products, reference) | provisions, steps, controls, obligations, limits, escalation levels | cases, complaints, transactions (identifier) | numbered sections rare; keys mostly version-scoped |
| banking.cases, communications | — | cases, communications (identifier: reference) | |
| contracts, contracts_vector | numbered sections (terms), definitions (titled list), schedules | amendments, change notes | `document_entity`, citations |
| project_governance | decisions log rows, actions, risks (table rows) | meetings, decisions | |
| technical_paper, research_papers | sections (for clause-like lookup only); research_papers stays chunks-only | — | |
| sales_collateral | offering capability and benefit lists (titled lists) | client engagements | promotional: guidance says claims are the vendor's |
| fiction | — | scenes / events (who, where, why) | described people (B7) |
| personal_journal, writings, general | — | happenings, plans | narrator |
| performance_management, team_responses | review sections, objective tables | reviews, check-ins | |

### 11.5 Validation and tooling

`domains validate` gains: identity explicit on every class; `part` classes have closed types and no
free-text properties; roles valid and present on occasion relationships; families named; identifier is a
declared property; `citations:` word list shape; warnings for `type_examples` on part/occasion classes.
`artmind-create-schema` skill and its references are rewritten for the new rules, with guidance for
dense, narrative and promotional text (B10). Each reworked schema gets a changelog table in its PR.

## 12. Rollout: fresh v2 vaults

No in-place migration (G7). For each vault:

1. **Create `<vault>-v2`** (`artmind vault new`), local first; copy the documents (the vault's notes and
   binaries, not `.artmind/`).
2. **Carry over what the documents do not hold**:

   | Item | Action |
   |---|---|
   | reworked schemas | copy the new packaged schema, or port the vault's own by the §11 rules |
   | views, topic plans | copy; views rewritten on roles (G2) and re-tested (`views test`) |
   | mart, insights, preprocess config; table mappings + structured tables | copy; re-validate against the new class and type names |
   | same-as decisions, name corrections, narrator | seed the domain vocabulary from them (aliases, merges); same-as decisions on part or occasion entities are dropped |
   | conflict and supersession decisions | re-run `detect-supersession` (declared by documents); adjudicated ones re-proposed, not copied |
   | benchmark labels, review dossiers | copy (needed to compare v1 and v2) |
   | traces, conversations, caches, insights snapshots | left behind |

3. **Bootstrap the vocabulary**: `vocabulary propose` over the corpus, review once.
4. **Full ingest** with the new pipeline; `embed-passages`; `catalogue refresh`; `insights refresh`;
   `mart build`.
5. **Compare** v1 and v2 (§13) before switching.
6. **Cutover for note vaults edited live** (brain01, my_life): after step 5, `vault sync` the notes changed
   in v1 since the copy, then point Obsidian (and `serve`) at v2. v1 stays read-only for 30 days.

The new artmind reads v1 vaults read-only during the parallel run: query commands work; write commands
refuse with a message naming the v2 path. This is a `data_model` version bump (`CURRENT` + 1) whose gate
allows reads of the previous version; no migration pack ships.

## 13. Verification

| Check | What | Pass |
|---|---|---|
| Acceptance questions | banking Q201-Q216 (repo), journal Q301-Q315 and contracts Q401-Q415 (private vaults), fiction Q501-Q515 and sales Q601-Q615 (repo) | every Must answered in ≥ 2 of 3 runs; no Must-not; better than today's pipeline on graph questions |
| Regression check sets | notes 11 (banking) and 12 (journal) probes on v2 | each R1-R13 gap closed or explained |
| Old benchmarks | banking 36 and journal 14 questions, 3 runs each | within 2 answers of today's pipeline per section |
| Views | rewritten `trips_by_year`, `meetings_in_range` vs today's on today's graph and on v2 | ≥ today's rows |
| Stability | two runs per corpus with a per-call nonce (note 14) | identity agreement ≥ 0.9; part class kappa ≥ 0.85; role agreement measured (`why` reported separately) |
| Extraction recall | reconstruction check (B9) on 30 sampled chunks per corpus, today vs v2 | v2 ≥ today on claims, roles and dates |
| Drop log | reasons on every pilot ingest | no reason above 5 % of items without explanation |
| Cost and time | ingest wall time, calls, est. cost per corpus | ≤ 60 % of today's pipeline; ≤ 80 % for corpora with parts |

**Reconstruction check** (`artmind extraction check --domain D --sample 30`, a new `extraction` group that also reports the drop-log summary): for each sampled chunk,
a model that never saw the text writes the chunk's claims from its graph neighbourhood (observations,
relationships, roles, dates); a judge compares them with the chunk and reports shares of claims, roles
and dates recovered. On demand, like `retrieval eval`; sends sampled chunk text to the configured
provider; results under `logs/` (private).

Pilot order: banking and contracts (parts, citations), journal (occasions, roles, plans), fiction and
sales (narrative, described people, promotional lists).

## 14. Open questions and risks

### 14.1 Choices this draft makes that were not decided with the user

| # | Choice | Section |
|---|---|---|
| C1 | **Decided 2026-12-11: c.** Names seen in one document stay document-scoped unless the class says `admit: always`; when a document-scoped name reaches a second document it becomes `pending` and both documents' entities are rekeyed to the entry in staging, no re-extraction | §10.2 |
| C2 | **Decided 2026-12-11: two calls** (linking, then relationships over validated ids), every domain; note 17 | §6.4 |
| C3 | **Decided 2026-12-11: c.** Code folds obvious proposed-name variants (case, spacing, titles, surname match); the canonicalisation call runs only for what code cannot settle (described people, ambiguous variants) | §6.7 |
| C4 | **Decided 2026-12-11: a.** A numbered section keeps its key across versions only when number and title both match (normalised); a renumbering or retitling starts a version-scoped key | §7.3 |
| C5 | **Decided 2026-12-11: a.** Citation word list per schema (`citations:`, English default); "deleted and replaced" / "amended" / "substituted" → AMENDS, else REFERS_TO | §8.3 |
| C6 | **Decided 2026-12-11: c.** Code resolves the relative-date patterns it knows (English default, overridable); for an unmatched phrase the model's resolution is used, marked `_valid_time_source: model` | §8.1 |
| C7 | **Decided 2026-12-11.** `artmind vocabulary ...`, `artmind query part --document D (--number N \| --path P)`, `artmind extraction check --domain D --sample N` | §9.3, §10.4, §13 |
| C8 | **Decided 2026-12-11: b.** Transitions are occasions whose type is in the `transition` family; the detector reads the family; `TRANSITION_VERBS` survives only as `create-schema` guidance | §9.4 |
| C9 | **Decided 2026-12-11: a.** Data-model version bump; the new artmind reads v1 vaults, refuses writes naming the v2 vault, for 30 days after cutover; writing to v1 needs the `baseline/pre-schema-led-extraction` install | §12 |
| C10 | **Decided 2026-12-11: b.** Musts answered in ≥ 2 of 3 runs; benchmark within 2 answers per section; cost ≤ 60 % of today (≤ 80 % for corpora with parts); `why` kept if agreement ≥ 0.7 | §13, §14.2 |
| C11 | **Decided 2026-12-11: b.** Generic kin words stay a shipped word list (overridable per vault), used only to propose aliases; who "Mum" is in this vault is an alias on a vocabulary entry set by review; narrator, name corrections, insights aliases and the mart's kinship lookup read the vocabulary | §10.1 |

### 14.2 Open questions and risks

| # | Question / risk | Plan |
|---|---|---|
| O1 | Banking relationship recall still 9 % below today after two calls; endpoints are the cause | re-measure once parts exist (§6.4) |
| O2 | Parts classified in their own call or inside the linking call | measured in V3 (§6.5) |
| O3 | `why` is the least stable role | measured; dropped from the closed list if agreement < 0.7 |
| O4 | Prose-only rules (12 % of banking's) are not parts | left to text retrieval; revisit if acceptance questions fail on them |
| O5 | Citation to the wrong document when the amended document is ambiguous | resolved only with an explicit reference; otherwise unresolved and logged |
| O6 | A renumbered framework splits clause history | by design (number + title must match); acceptable |
| O7 | Vocabulary review effort on a large vault (brain01: 1,738 notes) | auto-accept exact and frequent names; review only ambiguous groups |
| O8 | Promotional claims stored as facts | guidance in sales schemas; attribution pass later if needed (B5) |
| O9 | Modality across schemas ("everything we must do") | parked (B3); revisit if acceptance questions need it |
| O10 | English word lists (citations, dates, kinship) | defaults, overridable per schema |
| O11 | The v1 read-only gate is new data-model behaviour | specified in §12; tested before any v2 vault |
| O12 | Gateway caching hides instability in measurements | every stability measurement uses a per-call nonce |

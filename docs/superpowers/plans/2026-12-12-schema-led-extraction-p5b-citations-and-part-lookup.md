# Schema-led extraction P5b: citations, part links and part lookup — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** finish parts. Contracts' plain `1. DEFINITIONS` headings become numbered clauses; mentions inside a
part (its owner, the regulation it applies) link to vocabulary entities in the classification call; clause
citations ("Clause 12.3 is deleted and replaced") become `AMENDS` / `REFERS_TO` edges to the cited part, in the
same document or another; `artmind query part` returns the part itself (class, type, measures, members,
citations, versions) and trims each passage to the part's span; the label a linking answer attaches to a
mention (`_label_of`) becomes a relationship; the `artmind-query` skill learns to use all of it.

**Architecture:** the structure parser gains one recognition rule (`STRUCTURE_VERSION` 2). The parts
classification prompt gains vocabulary candidates and a `links` answer (`PARTS_PROMPT_VERSION` 2). A new pure
module `artmind/parts/citations.py` finds and classifies citations in the body; each citation is stored on the
citing part's observation as `_cites` (so it travels in `observations.json`, already fingerprinted), and the
projection rebuild resolves it to the cited part's entity by key, so a citation whose target document is
ingested later resolves at the next rebuild. `query part` reads part entities through their observations.

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`), Neo4j mocked in tests (assert on Cypher
and params sent, CLAUDE.md "Testing implications" §3).

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.5 item 6, §8.3, §9.3.
**Roadmap:** `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P5 row; "Carried forward from
P2 / P4a / P5a").

---

## Scope

In:
1. Structure: a plain ordered-list line that reads as a short title (`1. DEFINITIONS`, `2. Services`) and is
   followed by clauses numbered under it (`1.1`, `2.1`) is a top-level numbered section, with those clauses
   nested under it. `STRUCTURE_VERSION` 2.
2. §6.5 item 6: the classification call is shown the vocabulary candidates found in its batch's text and may
   answer `links` from a part to a candidate with a relationship the schema declares for that pair.
3. §8.3 citations: found by code (`citations:` words, English default), classified `AMENDS` ("deleted and
   replaced", "amended", "substituted", "replaced", "inserted") else `REFERS_TO`, resolved to a document identity,
   stored as `_cites` on the innermost classified part containing the citation, projected as
   `RELATES_TO {rel_type, role: null, _derivation: "stated"}` to the cited part when it exists.
4. §9.3 `query part`: `part` (identity, class, type, family, declared measure / closed values, members,
   citations out and in, versions) beside the passages; each row's `text` trimmed to the part's span.
5. `_label_of` → a relationship when the schema declares exactly one relationship name between the label's
   class and the mention's class (either direction), else a drop `undeclared_relationship`.
6. `artmind-query` skill: when to use `query part` (clause text, history, "what amended 12.3") and how to
   answer listing questions ("all approval thresholds") from part entities by class, type or family.

Out: readers of roles, families and derivation (P6, including the query-skill items listed in the roadmap P6
row); `structure.json` in `sync_state.OPTIONAL_FINGERPRINTED_FILES` (nothing in the graph reads it yet; adding
it re-commits every folder on the next vault sync, so it waits for its first graph reader); the document call
cache and promotion across family children (roadmap, P4b items).

**Design notes (decided here, flagged to the user):**
- **Where citations live.** Not as staged relationships: a staged relationship needs both endpoints as
  observations of the same document, and a cited clause usually lives in another document. `_cites` on the
  citing part's observation, resolved at projection time, needs no stub observation and resolves late.
- **Resolution order** (§8.3), first rule that applies:
  1. an explicit document reference code within 80 characters after the citation, introduced by
     `of|to|in|under` (+ optional `the`) ("Clause 12.3 of the MSA-7", "Schedule 2 to CN-12") → that document; the
     citing document itself when the code is one of its own references (its file name's references);
  2. `of|to|in|under this <Word>` ("Clause 4 of this Agreement") → the citing document;
  3. `of|to|in|under the <Capitalised word>` with no code ("Clause 12.3 of the Agreement") → the single other
     document referenced in the citing document's first 1,500 characters (its own references removed), else
     unresolved;
  4. no qualifier: the citing document when its own parts include the cited number (an internal
     cross-reference: unqualified citations are internal by drafting convention); else the single other document
     referenced in its opening; else unresolved.

  The citing document resolves to its own document identity (P5a `keys.document_identity`, which is the folder
  when the title names two references, as a change note "CN-12 to MSA-7" does). Another document resolves to
  `<normalised reference>#<number>` (`document_entity.references` normalisation, `MSA-7` → `MSA7`), which
  matches the cited part's key when that document's parts are keyed by its reference. A cited document whose
  parts fall back to its document key is not reachable by citation; the projection counts those as unresolved.
- **The citing source** is the innermost classified part whose span contains the citation. A citation outside
  every classified part is counted (`citations.no_source`) and not stored.
- **Re-cut.** `STRUCTURE_VERSION` 2 changes the passage split key, so every vault's passages are re-cut and
  re-embedded once by the next `ingest embed-passages` / `vault sync` (the P2 rollout note applies again).

---

## File structure

| File | Responsibility |
|---|---|
| `artmind/structure.py` | Title-like ordered-list lines followed by sub-clauses become top-level numbered sections; `STRUCTURE_VERSION = 2`. |
| `artmind/parts/classify.py` | Candidates for links in the prompt; `links` checked; `PARTS_PROMPT_VERSION = 2`. |
| `artmind/parts/citations.py` | `find(body, words)`, `kind(phrase)`, `resolve(...)`. Pure. |
| `artmind/ingest.py` | `_stage_parts`: link observations and relationships, `_cites`; `_label_of` relationships; counts. |
| `artmind/projection.py` | Resolve `_cites` into `RELATES_TO` edges at rebuild; unresolved count. |
| `artmind/graph_query.py` | `part_passages` gains `part` and span trimming. |
| `artmind/skills/artmind-query/SKILL.md` | Part guidance. |
| tests | `test/test_structure_titled_clauses.py`, `test/test_parts_links.py`, `test/test_parts_citations.py`, `test/test_parts_citation_projection.py`, `test/test_query_part_identity.py`, `test/test_linking_labels.py`; extend `test/_parts.py` with a public, invented contract pair below. |

Test fixture additions (`test/_parts.py`, invented, public):

```python
MSA = """# Master Services Agreement MSA-7

1. DEFINITIONS
1.1 "Services" means the services in Schedule 2.
1.2 "Charges" means the fees in Clause 6.1.

12. LIABILITY
12.1 Each party's liability is limited as set out in Clause 12.3.
12.3 Cap on Liability. The Supplier's total liability shall not exceed £1,000,000.
"""

CHANGE_NOTE = """# Change Note CN-12 to Master Services Agreement MSA-7

1. CHANGES
1.1 Clause 12.3 of the MSA-7 is deleted and replaced with: "The Supplier's total liability shall not exceed £2,000,000."
1.2 All other terms of the agreement remain as set out in Clause 1.1.
"""
```

---

### Task 1: Title-like list lines open numbered clauses

**Files:** `artmind/structure.py`; test `test/test_structure_titled_clauses.py`.

A line matching the ordered-list form `N.` / `N)` (single number, no dot-separated parts) whose text is a short
title (at most `MAX_BARE_TITLE_WORDS` words, no sentence end inside, not a full sentence: no `.`, `;` or `:`
before the end except one trailing `.`), and which is followed, before the next such line, by at least one clause
line numbered `N.<k>`, is a `numbered_section` with number `N` and that title; the `N.<k>` clauses after it nest
under it. An ordered list whose items are not followed by `N.<k>` clauses stays a list (a plain numbered list in a
journal is unchanged). Bump `STRUCTURE_VERSION` to 2 and remove the module docstring's "Known limit, for plan
P5" sentence.

- [ ] **Step 1: failing tests:** `MSA` parses `1` "DEFINITIONS" and `12` "LIABILITY" as numbered sections with
  `1.1`, `1.2` under `1` and `12.1`, `12.3` under `12`; `--number 12` style paths read `12 LIABILITY › 12.3 Cap on
  Liability`; a plain `1. Buy milk\n2. Call Raj` list stays a list; `1. The supplier shall deliver the goods.`
  followed by `1.1 …` stays a list item (a sentence, not a title); `test/test_structure*.py` and
  `test/test_passages*.py` unchanged except the split key.
- [ ] **Steps 2-4:** run `test/test_structure*.py test/test_passages*.py test/test_query_part*.py`.
- [ ] **Step 5: commit** `feat(structure): title-like list lines open numbered clauses`.

### Task 2: Part links in the classification call (§6.5 item 6)

**Files:** `artmind/parts/classify.py`, `artmind/ingest.py` (`_stage_parts`); test `test/test_parts_links.py`.

- `prompt(batch, schema, body, context_block="", candidates=())`: when given, a `KNOWN NAMES` block lists
  `C<n> <name> (<class>)` (the vocabulary candidates `linking.candidates.build` finds in the batch's shown text,
  narrator first, cap 60) and, per part class, the relationship names the schema declares from that class
  (`relationship_entries`). The answer object may carry `"links": [{"to": "C3", "relation": "OWNED_BY"}]`.
  `PARTS_PROMPT_VERSION = 2` (the cache key changes, so cached answers are asked again once).
- `check(...)` returns per classified part a checked `links` list. Drops: `bad_link` (unknown `C<n>`),
  `undeclared_relationship` (not declared from the part's class to the candidate's class).
- `_stage_parts`: for each link, the target observation is the document's observation carrying that
  `_vocabulary_id` in the part's chunk, else in any chunk of the document, else a new mention observation of
  the entry built the way linking builds a linked mention (`_vocabulary_id`, `canonical_name`, the part's chunk,
  `_derivation: "stated"`). A relationship `{rel_type, source_observation_id: part, target_observation_id,
  chunk_id, _derivation: "stated"}` in the linking staged shape; `file_result["parts"]["links"]` counts them.

- [ ] **Step 1: failing tests:** the prompt lists `C1 Credit Committee (ROLE)` and the declared names; an answer
  linking `2.2` to `C1` with a declared name stages one relationship to the ROLE observation already linked in
  that chunk; an undeclared name and an unknown `C9` are dropped with their reasons; a candidate never linked by
  call 1 gets a new mention observation; open mode and no-part schemas unchanged.
- [ ] **Steps 2-5:** run `test/test_parts_*.py test/test_linking_*.py`; commit `feat(parts): parts link to known
  names`.

### Task 3: Finding and classifying citations

**Files:** create `artmind/parts/citations.py`; test `test/test_parts_citations.py`.

```python
@dataclass(frozen=True)
class Citation:
    start: int            # span of the citation phrase in the body
    end: int
    word: str             # Clause | Section | Schedule | ...
    number: str           # "12.3", "2"
    kind: str             # AMENDS | REFERS_TO
    reference: str | None # an explicit document reference within REFERENCE_WINDOW after it
```

- `find(body, words, *, reference_window=80) -> list[Citation]`: `<word> <number>` where word is one of
  `schema_validate.citation_words(schema)` (case-insensitive, whole word, plural forms `Clauses 3 and 4` give one
  citation per number), number `\d+(\.\d+)*` or a capital letter (`Schedule A`). `reference` = the first
  `document_entity.references(...)` match in the window after the number, when the window starts with
  `of|to|in|under` (+ optional `the`).
- `kind(body, citation)`: `AMENDS` when one of `AMEND_PHRASES` occurs in the citation's sentence after it
  ("is deleted and replaced", "is amended", "is replaced", "is substituted", "shall be amended", "is inserted",
  "is deleted"), else `REFERS_TO`. `AMEND_PHRASES` overridable per schema (`citation_amend_phrases:`; validate it
  as a list of strings).
- `resolve(citation, *, own_identity, own_references, own_numbers, opening_references) -> str | None`: the
  design note's order; returns `<identity>#<number>` or None. `own_identity` is the citing document's
  `keys.document_identity`, `own_references` the references in its file name, `own_numbers` its classified
  parts' numbers, `opening_references` the references in its first 1,500 characters.

- [ ] **Step 1: failing tests** on `CHANGE_NOTE` and `MSA`: `Clause 12.3 of the MSA-7 is deleted and replaced`
  → AMENDS, reference `MSA7`, resolves `MSA7#12.3`; `Clause 1.1` in CN-12 1.2 → internal REFERS_TO, resolves to
  CN-12's own identity (its folder, since its title names two references) `#1.1`; `Clause 12.3` inside MSA 12.1 →
  `MSA7#12.3`; `of this Agreement` → own; `of the Agreement` in CN-12 → `MSA7#…`; `Schedule 2` → REFERS_TO; a document with
  two other references and no explicit one → unresolved; `Clauses 3 and 4` → two citations.
- [ ] **Steps 2-5:** commit `feat(parts): clause citations found and classified by code`.

### Task 4: Citations staged on parts and projected

**Files:** `artmind/ingest.py` (`_stage_parts`), `artmind/projection.py`; tests
`test/test_parts_citation_projection.py`.

- `_stage_parts`: after keys, `find` over the body; for each citation, the innermost classified part whose span
  contains it is the source; resolve; append `"<rel_type> <identity>"` (e.g. `"AMENDS msa7#12.3"`) to that
  observation's `_cites`, a sorted, deduplicated **list of strings**: Neo4j stores a list of primitives as a
  node property but not a list of maps, and the `:Observation` node carries the property the rebuild reads. `file_result["parts"]["citations"] = {"found", "stored",
  "unresolved", "no_source"}`. `_cites` is a system key (`_OBSERVATION_SYSTEM_KEYS`), never an entity property.
- Projection rebuild: for each current observation with `_cites`, one batched query matches the cited entity
  `t:Entity` with `t.key STARTS WITH <identity> + '|'` in the observation's domain (family-scoped like other
  rebuild queries) and writes `(s)-[:RELATES_TO {rel_type, role: null, _derivation: 'stated', stated_count,
  observation_count, _domain}]->(t)` the way declared relationships are written, idempotently, removing
  citation edges whose source no longer cites. Unresolved targets are counted in the rebuild summary
  (`citations_unresolved`). Bump the catalogue state if the rebuild path requires it for new edge kinds
  (`test_catalogue_bump_sites.py`).

- [ ] **Step 1: failing tests:** staging CN-12 stores `_cites` on part 1.1; projection with both documents'
  entities writes one `RELATES_TO {rel_type: 'AMENDS'}` from CN-12 1.1 to MSA-7 12.3 (match the Entity key exactly as `build_observation` composes it from `_key_identity`) (assert Cypher and params);
  with only CN-12 committed the edge is absent and counted unresolved, and appears after MSA-7 is committed and
  the projection rebuilt; re-running the rebuild writes nothing new; a citation removed in a new version removes
  its edge.
- [ ] **Steps 2-5:** run `test/test_parts_*.py test/test_projection*.py test/test_linking_projection.py`, then the
  full suite once; commit `feat(parts): citations become edges to the cited part`.

### Task 5: `query part` returns the part and trims to its span

**Files:** `artmind/graph_query.py` (`part_passages`); test `test/test_query_part_identity.py`; plugin fixtures if
the JSON changes (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`, `just obsidian-plugin-test`).

- `part`: the current observation of the document with `_part_number = number` (for `--number`) or whose
  `_part_path` contains the fragment (for `--path`, the shallowest match), and its entity: `key`, `class`,
  `type`, `family` (`type_family`), declared measure / closed-value properties, `members` (`HAS_MEMBER` targets'
  names in order), `cites` and `cited_by` (citation edges: rel_type, other part's document, number, name),
  `versions` (`ObservationHistory` of the same key: `doc_version`, `_retired_at`, title). Absent when the domain
  extracted no parts (then the payload is as today).
- Trimming: when `part` has a span, each row's `text` keeps only the characters inside
  `[_span_start, _span_end)` (nested sub-clauses are inside the span, so they stay); a row wholly outside is
  dropped. Passage offsets: check whether passage `char_start` / `char_end` are body offsets or chunk-relative
  (add the chunk's `char_start` if relative) and test it. `rows_total` counts kept rows.
- Warnings: `part` found but no passages carry its span (passages predate the re-cut) → the existing
  `embed-passages` warning.

- [ ] **Step 1: failing tests** (mocked read queries, assert params): `--number 12.3` on MSA-7 returns the part
  with class, type, `amount`, `cited_by` CN-12 1.1 AMENDS, and rows trimmed so 12.1's text is gone; `--number 12`
  keeps 12.1 and 12.3; a domain without parts returns today's payload unchanged; a version history entry shows.
- [ ] **Steps 2-5:** run `test/test_query_part*.py test/test_cli_conventions.py test/test_plugin_fixtures.py`;
  commit `feat(query): part lookup returns the part and its clause text only`.

### Task 6: Labels become relationships

**Files:** `artmind/ingest.py` (where `_label_of` is mapped, ~`id_map`), `artmind/linking/check.py` if the drop is
recorded there; test `test/test_linking_labels.py`.

A label entity with `_label_of` gives one relationship from the mention to the label when the schema declares
exactly one relationship name between the two classes (`relationship_entries`, either direction; the declared
direction is used), in the linking staged shape with `_derivation: "stated"` when the label's span is in the
chunk, else `"inferred"`. None declared or several → a drop `undeclared_relationship` / `ambiguous_relationship`
(counted in `drops.json`). `_label_of` itself stays off observations, as today.

- [ ] **Steps 1-5:** tests for one declared name, none, two; open mode unchanged; commit `feat(linking): a label
  links to the mention it describes`.

### Task 7: Skill and docs

**Files:** `artmind/skills/artmind-query/SKILL.md` (and `references/` where patterns live), CLAUDE.md, roadmap.

- `artmind-query`: in the `query part` row, the new `part` block (class, type, measures, members, cites /
  cited_by, versions) and that `text` is the clause only; a short section "Clauses and rules": exact clause text →
  `query part`; "what changed / amended clause X" → `query part` `cited_by` AMENDS then the amending part's text;
  clause history → `versions`; listing questions ("all approval thresholds", "every obligation of the supplier")
  → entities of the part class filtered by type or family (`entity-listing` / `pattern1` with the class, then
  `query part` for text), not a vector search; when a domain has no part classes, fall back as today.
- CLAUDE.md: the `artmind/parts/` row (links, citations, `_cites`, projection resolution), the `structure` row
  (`STRUCTURE_VERSION` 2, title-like list lines), the `query part` text in the `artmind/structure.py` row.
- Roadmap: P5b built; "Carried forward from P5b" (unresolved citations to documents keyed by document key;
  citations outside classified parts; `structure.json` fingerprinting still waiting; the re-cut on upgrade;
  nothing run against a real vault or model).
- `uv run --group dev pytest test/test_cli_conventions.py test/test_cli_guide.py -q`, full suite once; commit
  `docs(parts): citations, part links and part lookup`.

---

## Self-review notes

- Spec §6.5 item 6 → Task 2; §8.3 → Tasks 3-4; §9.3 clause lookup → Task 5; roadmap P5b items: `1. DEFINITIONS`
  → Task 1, trim → Task 5, nesting → Task 5 (span includes nested parts), `_label_of` → Task 6, query skill →
  Task 7.
- Names across tasks: `STRUCTURE_VERSION`, `PARTS_PROMPT_VERSION`, `Citation`, `find`, `kind`, `resolve`,
  `AMEND_PHRASES`, `citation_amend_phrases`, `_cites`, `citations_unresolved`, `part` (payload block),
  `cites`, `cited_by`, `versions`, `members`.
- Risks: Task 1 changes the split key (full passage re-cut on upgrade); Task 4's `STARTS WITH` match must stay
  family-scoped and indexed (check `entity key` index use; one batched query per rebuild, not one per citation);
  Task 5's offsets (body vs chunk-relative) decide whether trimming is right — test with a two-chunk document.

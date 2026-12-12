# Schema-led extraction P6: readers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** (and, folded in, study bugs F1-F3) everything that reads the graph uses what the schema now declares — relationship roles
(who / where / about / why), type families, identity kinds, the stated / inferred tag and parts — instead
of hard-coded class names (`PERSON`, `LOCATION`), predicate names (`WENT_TO`, `TRANSITION_VERBS`) and the
`type: self` anchor; and the `artmind-query` skill teaches the agent to use them.

**Architecture:** one small set of schema readers (`schema_validate`) and one Cypher predicate for "stated"
(`graph_query`) are added first; every reader then calls them. A reader keeps its old behaviour **only as
a fallback for a schema that predates the contract** (declares no roles / no `transition` family), so
today's open-mode vaults keep working until P8 reworks the schemas; P8 deletes the fallbacks.

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`), Neo4j mocked in tests (assert on
Cypher and params sent, CLAUDE.md "Testing implications" §3).

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §9 (and §7.5 families, §10.1
C11). **Roadmap:** `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P6 row; "Carried
forward" items tagged P6 from P1, P3, P4a, P5a, P5b). **Note 15 §9** (`docs/kg-extraction-study/
15-existing-mechanisms.md`) lists every hard-coded assumption this plan removes.

---

## Design notes (decided here, flagged to the user)

1. **Legacy fallback, removed in P8.** A schema with no declared roles keeps today's reading (class lists,
   `seed_edges`, `TRANSITION_VERBS`, `type: self`). The test for "follows the contract" is
   `schema_validate.declares_roles(schema)`. Each fallback carries `# legacy: removed in P8` so P8 can find
   them all.
2. **Stated by default.** "Stated" means `coalesce(x._derivation, 'stated') <> 'inferred'`: an untagged fact
   (open mode, older staging) counts as stated, and so does `interpreted` (the text said it, through a
   rewrite). Inferred facts are shown only on request (`--inferred`), or carried with a `derivation`
   column (mart) for the reader to filter.
3. **Role classes.** The person-like classes of a domain are the targets of its `who` relationships; the
   place-like classes are the targets of `where` relationships (`role_classes`). The mart's dimensions,
   `happenings`, communities, same-as kinship and narrate read these.
4. **Part entities and `HAS_MEMBER` in readers.** Insights (co-mention, communities, brokers, relation
   triples, same-as) and mart bridges skip part classes and `HAS_MEMBER`. Catalogue relation shapes, review
   shape bundles, `entity-context` and patterns keep them (they are true structure) and label them.
5. **Name corrections stay in the plan config.** C11 moves kin groups and the narrator to the vocabulary;
   `name_corrections` (heard → canonical, for transcripts) has no vocabulary field and stays where it is.
   Kin lookups (mart kinship, insights alias groups) add the vocabulary's accepted aliases to their shipped
   word lists.

---

## File structure

| File | Change |
|---|---|
| `artmind/schema_validate.py` | `declares_roles`, `role_classes`, `family_classes_types`, `ROLE_*` docs. |
| `artmind/graph_query.py` | `stated_predicate(v)`; `happenings` by role, `--inferred`; connection rows carry `role`, `derivation`, counts; part rows carry number / path. |
| `artmind/cli.py` | `query happenings --inferred`; help text. |
| `artmind/mart/declaration.py`, `links.py`, `graph.py`, `tables.py`, `metadata.py`, `words.py` | dimension classes from roles; links by role; `derivation` column; family from the schema; part sentence by span; kinship + vocabulary aliases. |
| `artmind/insights/profile.py`, `detectors/{transitions,communities,same_as}.py`, `narrate.py`, `projections.py`, `aliases.py` | narrator anchor; transition family; role classes; part / `HAS_MEMBER` filters; vocabulary aliases. |
| `artmind/catalogue/parts.py`, `artmind/date_audit.py` | dated share counts `phrase` / `model`; relation shapes carry role. |
| `artmind/reviews/answerability.py` | `{"role": "where"}` relationship steps. |
| `artmind/kg_views/` (validate / test warnings), `artmind/skills/artmind-create-view/` | warnings for predicate-name and name-word views; guidance. |
| `artmind/skills/artmind-query/` | roles, stated / inferred, occasions, identity, families. |
| tests | one `test/test_p6_<area>.py` per task, plus updates to existing tests where output gains keys. |

---

### Task 1: Schema readers and the stated predicate

**Files:** `artmind/schema_validate.py`, `artmind/graph_query.py`; test `test/test_p6_schema_readers.py`.

```python
def declares_roles(schema: dict) -> bool:
    """True when any relates_to entry declares a role (the schema follows the contract, spec §7.4)."""

def role_classes(schema: dict, role: str) -> list[str]:
    """Classes at the far end of relationships declared with `role` from an occasion class, either
    declaration side (relates_to is one-sided), sorted by how many such declarations name them, then name.
    Part classes excluded."""

def family_classes_types(schema: dict, family: str) -> dict[str, list[str]]:
    """{class: [types whose family is `family`]} over every class (`class_types`, `type_family`)."""
```

`graph_query.stated_predicate(v: str) -> str` returns `"coalesce({v}._derivation, 'stated') <> 'inferred'"`.
A dotted child reads its family schema (`family_schema`) like the other readers.

- [ ] **Step 1: failing tests** with an invented journal-like schema (EVENT occasion; PERSON, PLACE name
  classes; `ATTENDED {role: who}` declared on PERSON → EVENT; `HELD_AT {role: where}` on EVENT → PLACE;
  types `{joined: {family: transition}, lunch: {family: social}}`): `declares_roles` true / false for a
  role-less schema; `role_classes(..., "who") == ["PERSON"]`, `"where" == ["PLACE"]`, a part class never
  returned; `family_classes_types(..., "transition") == {"EVENT": ["joined"]}`; the predicate text.
- [ ] **Steps 2-5:** run `test/test_p6_schema_readers.py test/test_schema_contract.py`; commit
  `feat(schema): role classes, families and the stated predicate for readers`.

### Task 2: `query happenings` by role, stated by default

**Files:** `artmind/graph_query.py` (`_HAPPENINGS`, `happenings`), `artmind/cli.py`; tests
`test/test_p6_happenings.py`, existing `test/test_query_happenings*.py`; plugin fixtures if the JSON changes.

- `participants`: neighbours over a `RELATES_TO` with `r.role = 'who'`; `places`: `r.role = 'where'`. For a
  schema that `declares_roles` nothing else counts. Legacy (no roles): today's class lists
  (`HAPPENING_PEOPLE_CLASSES`, `HAPPENING_PLACE_CLASSES`, kept with `# legacy: removed in P8`).
- Stated by default: matched occasions and the role edges read must satisfy `stated_predicate`; `--inferred`
  (flag, default off) lifts both filters. Each row gains `derivation` (`e._derivation`, default `stated`).
  `rows_total`, `undated`, `periods` count what the filter keeps. The payload gains `inferred: bool`.
- `--inferred` passes through the `serve` proxy like every other option (check `_entry` / `server.py` need
  nothing).

- [ ] **Step 1: failing tests** (assert Cypher fragments and params): roles schema → the role predicates and
  no class list in params; legacy schema → class lists as today; default run carries the stated predicate,
  `--inferred` does not; a row's `derivation`.
- [ ] **Steps 2-5:** run `test/test_query_happenings*.py test/test_p6_happenings.py test/test_cli_conventions.py
  test/test_plugin_fixtures.py`; commit `feat(query): happenings by role, stated by default`.

### Task 3: Roles, derivation and parts in entity rows

**Files:** `artmind/graph_query.py` (entity-context connections, `pattern3`, `pattern4`, other rows built from
`RELATES_TO`), brief rows (`artmind/brief.py` if connection rows pass through it); tests
`test/test_p6_entity_rows.py` and existing pattern / entity-context tests; plugin fixtures.

- Every relationship row built from `r:RELATES_TO` gains `role` (`r.role`), `derivation`
  (`coalesce(r._derivation, 'stated')`) and, when present, `stated_count` / `inferred_count`. Keys are added,
  never renamed (envelope rule). Brief shape: `role` and `derivation` only.
- Entity rows of a part (`e._part_number IS NOT NULL OR e._part_path IS NOT NULL`) carry `part: {number,
  path, kind}`; text stays with `query part` (rows say so in `next` when a single part is shown).
- No default filtering here: entity-context shows inferred edges tagged, so the agent can say "it appears".

- [ ] **Step 1: failing tests** for entity-context, pattern3, pattern4 rows (mocked results with and without
  the new properties; the Cypher returns the new fields).
- [ ] **Steps 2-5:** regenerate plugin fixtures (`ARTMIND_REGEN_PLUGIN_FIXTURES=1`), `just obsidian-plugin-test`
  if node is available; run `test/test_p6_entity_rows.py test/test_graph_query*.py test/test_entity_context*.py
  test/test_plugin_fixtures.py test/test_cli_conventions.py`; commit `feat(query): relationship rows show role
  and derivation; part rows show their place`.

### Task 4: Mart by role, family and derivation

**Files:** `artmind/mart/declaration.py`, `links.py`, `graph.py`, `tables.py`, `metadata.py`, `words.py`
(kinship); tests `test/test_p6_mart.py`, existing `test/test_mart*.py`.

- **Dimension classes.** When the declaration omits `class`, a roles schema gives `role_classes(schema,
  "who")` / `"where"`: exactly one → it; several → `mart validate` error naming them and asking for
  `class:`; none → legacy `PERSON` / `LOCATION` with a warning.
- **Links, source 1.** An edge whose `role` is `who` (person) or `where` (place) links the member whatever
  its `rel_type`; `seed_edges` apply only to role-less edges (legacy). The link's `role` column records the
  edge's role when it has one, else its `rel_type` as today. `HAS_MEMBER` edges and part-class members never
  link.
- **Derivation.** `fact_happening`, `fact_mention` and the bridge tables gain a `derivation` column (the
  fact's or edge's `_derivation`, default `stated`). Rows are not dropped; the generated
  `<domain>.mart.meta.yaml` gains a rule: "filter `derivation <> 'inferred'` unless the question asks for
  inferred facts".
- **Families.** A mention fact's `family` comes from the schema (`type_family` of its class declaration);
  the per-vault declaration's family map stays as an override.
- **Part sentences.** For a part observation the `sentence` column is the part's own text, read by span
  from its chunk (`o._span_start/_span_end` minus the chunk's `char_start`), capped as today; other mentions
  keep `head(o.context)`.
- **Kinship (C11).** The kin lookup adds each accepted vocabulary entry's aliases (person classes) to
  `mart/data/kinship.yaml` words; the shipped file stays the language default.

- [ ] **Step 1: failing tests** for each bullet (pure functions where possible; graph reads mocked with
  params asserted; `mart build` on a tiny in-memory fixture if the existing tests have one).
- [ ] **Steps 2-5:** run `test/test_mart*.py test/test_p6_mart.py`, then the full suite once; commit
  `feat(mart): dimensions by role, derivation column, families from the schema`.

### Task 5: Insights

**Files:** `artmind/insights/profile.py`, `detectors/transitions.py`, `detectors/communities.py`,
`detectors/same_as.py`, `narrate.py`, `projections.py`, `aliases.py` (alias groups); tests
`test/test_p6_insights.py`, existing `test/test_insights*.py`.

- **Anchor.** `domain_config.narrator(domain)` (vocabulary first) matched to an entity of its class by name
  or alias is the anchor (`rule: "narrator"`); legacy fallback: the single `PERSON` with `type == self`; then
  coverage, as today. Config anchors still win.
- **Transitions.** Explicit events are the anchor's occasions whose type is in the `transition` family
  (`family_classes_types`), the anchor joined to the occasion by a `who` edge; label `"<type> <occasion
  name>"`, date the occasion's `_valid_from`, stated only. `TRANSITION_VERBS` + `extra_verbs` only when the
  schema declares no `transition` family (legacy). The dominance and share sources are unchanged.
- **Classes.** communities: `role_classes(schema, "who")` first (legacy `PERSON`); same-as `kinship_ok`: the
  class is a `who` role class (or has `relationship_to*` properties); narrate's shared context: `where` role
  classes plus name classes that are neither `who` nor part classes (legacy `ORGANIZATION` / `LOCATION`).
- **Parts and HAS_MEMBER.** Projections and member lists skip part classes (`classes_without_identity_tools`
  or identity `part`) and `rel_type = 'HAS_MEMBER'`; the same-as detector's allow-list uses
  `identity_tools_apply` (replacing the P3 comment).
- **Stated.** Relation-based projections read stated edges only (`stated_predicate`).
- **Alias groups (C11).** `load_alias_groups` adds the vocabulary's accepted entries' aliases as groups.

- [ ] **Step 1: failing tests** per bullet with invented entities (the insights tests build `RunContext`s
  from fixtures; follow them).
- [ ] **Steps 2-5:** run `test/test_insights*.py test/test_p6_insights.py`, then the full suite once; commit
  `feat(insights): narrator anchor, transition family, role classes; parts skipped`.

### Task 6: Catalogue, date audit and answerability

**Files:** `artmind/catalogue/parts.py`, `artmind/date_audit.py`, `artmind/reviews/answerability.py`; tests
`test/test_p6_catalogue.py`, existing catalogue / date-audit / answerability tests.

- **Dated share.** `_valid_time_source IN ['property', 'phrase', 'model']` counts as dated by content (both
  the catalogue's class `dated` share and `date_audit`); `undated`, `default_ingestion` and document-dated do
  not. Bump `CATALOGUE_FORMAT` if the part's shape changes.
- **Relation shapes** carry `role` (the most common role per shape, null when none); `HAS_MEMBER` shapes are
  marked `structural: true`.
- **Answerability.** A relationship step may be `{"role": "where", "dir": "any"}` (matches any edge whose
  `properties.role` is that role); the docstring example becomes role-based; `rel` steps keep working.

- [ ] **Steps 1-5:** tests first; run the touched test files and `test/test_catalogue*.py`; commit
  `feat(catalogue): content-dated share counts resolved occasion dates; shapes carry roles`.

### Task 7: View warnings and guidance

**Files:** the `views validate` / `views test` warning path in `artmind/kg_views/` and `artmind/cli.py`;
`artmind/skills/artmind-create-view/SKILL.md` and `references/view_format.md`; test `test/test_p6_views.py`.

- Warnings (never errors), in the JSON `warnings` list both commands already return:
  - the Cypher filters relationships by a single literal `rel_type` (`rel_type = 'X'`, `{rel_type: 'X'}`,
    `rel_type IN ['X']`) and the domain's schema `declares_roles`: "reads one predicate; read the role
    instead (`r.role = 'where'`)";
  - it matches words inside names (`name CONTAINS`, `=~`, `toLower(name) CONTAINS`) on an occasion class:
    "matches words in names; read the type or its family instead";
  - it reads relationships without the stated predicate: "includes inferred facts; add
    `coalesce(r._derivation,'stated') <> 'inferred'` unless that is intended".
  Detection is textual on the masked Cypher (`kg_views.model._mask`).
- Guidance: read roles, families and identity kinds; stated by default; an example view on roles.

- [ ] **Steps 1-5:** tests first; run `test/test_kg_views*.py test/test_p6_views.py`; commit `feat(views):
  warn when a view reads one predicate or words in names`.

### Task 8: The `artmind-query` skill

**Files:** `artmind/skills/artmind-query/SKILL.md` and its `references/` (where pattern guidance lives).

From the roadmap P6 row, in the skill's style (short, imperative, no corpus text):
- **Stated vs inferred:** relationship rows carry `derivation`; "the documents state" for stated, "it
  appears that" for inferred; `query happenings --inferred` only when the question asks for what is implied.
- **Presence and participation:** "where was X", "who attended", "trips with Y" through occasions and their
  `who` / `where` roles (`query happenings`, entity-context rows with `role`), never a named predicate.
- **Occasions:** named by what happened; undated ones belong to one document; happenings by role.
- **Identity:** the narrator comes from the vocabulary; a name seen in one document is document-scoped until
  promoted, so `entity-resolve` can show a scoped twin; a described person ("the man in grey") is linked to
  a named one only by same-as review.
- **Families:** general phrasings ("obligations", "authority limits", "life changes") map to type families
  (`orient --domain` shows them), not exact type names.

- [ ] **Steps 1-3:** edit; run `test/test_cli_conventions.py` (it scans skills for option spellings) and any
  skill-text tests; commit `docs(skills): query skill reads roles, derivation, occasions and families`.

### Tasks 9-11: Study bugs F1-F3 (folded into P6, user 2026-12-12)

Full task text, evidence and design notes: `docs/superpowers/plans/2026-12-12-supersession-and-property-fixes.md`
(its Tasks 1-3), built on this branch as P6 Tasks 9-11:

- **Task 9 (F2):** the adjudicator's `superseded` verdict writes a supersession proposal (new curation kind)
  instead of retiring a document; `ingest supersession-proposals list [--applied] | accept | reject`.
- **Task 10 (F1):** `ingest unsupersede` takes several `--domain` values and `--id RECORD_ID`; the restored
  document's own domain reaches `restore_document`, so its embedding sweep runs.
- **Task 11 (F3):** a measure-shaped object (`{value, unit}`) flattens to one value instead of being dropped.

They touch `conflicts.py`, `temporal.py`, `lifecycle.py` callers, `observations.py` and the CLI, not the
reader files of Tasks 1-8, so they can be built alongside them.

### Task 12: Docs and the full suite

CLAUDE.md rows (mart, insights, `query happenings`, views, schema readers; the legacy-fallback rule; supersession
proposals and cross-domain `unsupersede` from the F plan's Task 4);
roadmap: P6 built, "Carried forward from P6" (every `# legacy: removed in P8` site, counted; nothing run
against a real vault). Full suite once; commit `docs(readers): roles, families and derivation in readers`.

---

## Self-review notes

- Spec §9.1 → Task 4; §9.2 → Task 7 (brain01's two views are rewritten in P9, G2); §9.3 → Tasks 2-3
  (clause lookup done in P5b; `entity-resolve` part skip done in P1); §9.4 → Task 5; §9.5 → Task 6;
  §9.6 → Tasks 2, 4, 5, 6 (fallbacks marked for P8); roadmap carry-forwards: dated share (P4a) → Task 6,
  part place from another document (P5a) → Task 4 reads span from the observation, HAS_MEMBER in readers
  (P5a) → Tasks 4-6, kin / narrator / name corrections (P3, C11) → Tasks 4-5 and design note 5, query skill →
  Task 8.
- Names: `declares_roles`, `role_classes`, `family_classes_types`, `stated_predicate`, `derivation`
  (payload / column), `--inferred`, `structural`.
- Risks: Task 3 changes JSON consumed by the Obsidian plugin (fixtures); Task 4's dimension default may make
  `mart validate` fail on a roles schema with several `who` targets (intended: the message says what to
  declare); Task 5 changes which entity is the anchor on vaults with a vocabulary narrator (a refresh shows
  different transitions — correct, but visible).

# 15. Existing mechanisms the design extends (pre-design step P1)

A map of the extraction pipeline as it is today and of every artmind mechanism the lean,
more deterministic extraction would extend, under artmind's own names. Purpose: the design
spec reuses these and names its concepts after them (G3). Read-only survey of the checkout at
`2e41940e` plus the experiment hooks on this branch. No corpus text.

Conventions: `file.py:function`. "Today" means master; the experiment is §7.

---

## 1. Pipeline order for one note

`extract_kg` (`ingest.py:extract_kg`) runs everything after conversion; the steps below are in
its order.

| # | Step | Where | What it does today | Data shape / artmind name |
|---|---|---|---|---|
| 0 | Conversion | `docling_render.py` (pdf/pptx), `docx_prepare.py` + `docx_convert.py` (docx), `audio_convert.py`; `preprocess/` between conversion and versioning | Produces the markdown **body**. Tables are made top-level blocks (`normalise_tables`, `tidy_tables`, `compact_tables`); docx comments become `> [!comment]` callouts; pptx speaker notes go under `**Speaker notes:**`. | markdown body; `conversion.json` (`RENDER_VERSION`, `flagged/repaired/unrepaired`) |
| 1 | Chunking | `ingest.py:_split_markdown` | LangChain `MarkdownHeaderTextSplitter` on h1-h4, then **packs consecutive sections** into one chunk up to `ARTMIND_KG_CHUNK_SIZE` (default 6000); a larger section is split with `RecursiveCharacterTextSplitter` (`\n\n`, `\n`, ` `). Chunk text is re-anchored verbatim in the body (`_locate_chunk`, `_verbatim_span`). A chunk never ends on a bare table header (`_carry_trailing_table_headers`, `_reattach_table_headers`). | chunk = `{text, char_start, char_end, header_path, block_hash}`; `header_path` = `"H1 > H2 > H3"` of the **first** section in a packed chunk (`_header_path`); `block_hash` = sha1 of chunk text. Persisted as `chunk_NNN.md` + `chunks_meta.json` (`_persist_chunks`, body stamp `_body_sha256`). |
| 2 | Chunk dates | `ingest.py:_date_chunks`, `_chunk_valid_time` | Chunks carry the document window and their own day if they have one. | `_valid_from`, `_doc_valid_from/_doc_valid_to` on DocChunk |
| 3 | Document context | `document_context.py` (`context_settings`, `build_outline`, `sample_for_summary`, `render_context`), `ingest.py:_summarise_document` | One LLM summary per multi-chunk document (cached in `document_context.json`); every chunk prompt is prefixed with metadata + a windowed **heading outline** with the chunk's position + summary + identifiers (`with_document_context`). Echoes of the context block in answers are dropped (`_drop_context_echo`). | "document context block"; sidecar `document_context.json` |
| 4 | Vocabulary retrieval | `canonicalize.py:retrieve_vocabulary`, `exact_name_hits`, `note_phrases`, `render_vocabulary` | ANN over `entity_embedding` seeded by the first 3 chunks (≤1500 chars each), ~25 names (`VOCABULARY_LIMIT`) with ≤3 short aliases; plus ≤15 **exact name hits**: 1-3-word phrases of the whole note equal to an entity name or recorded alias, ranked by observation count. Only `named_classes` (identity `name` or `category`). Failure → empty vocabulary. | `[{name, entity_class, aliases}]`; prompt section "NAMES ALREADY IN USE — REUSE THESE WHEN THEY FIT" (`prompt_builder._render_vocabulary_section`) |
| 5 | Entities prompt | `extraction.py:build_entities_prompt` → `prompt_builder.py:assemble_entities_prompt` | Template `meta.yaml prompt_templates.entities` filled with `CLASS_BLOCKS` (per class: description, kind/identity naming rule, `naming_example`, `guidance`, `type: exactly one of` for `types:` or `example type values` for `type_examples:`), `CLASS_ENUM`, `NAME_VOCABULARY`, schema `guidance.entities`. Open: the model names entities. | raw entity `{id, name, entity_class, type, description, context, aliases}` (`entity_common_properties`) |
| 6 | Properties prompt | `build_properties_prompt` → `assemble_properties_prompt`, `_render_anchor_date_section` | Only for entities of classes that declare properties (`classes_with_props`); schema-only keys; temporal properties get the DATES instruction with the **anchor date** (`temporal.relative_anchor` → `temporal.relative_anchor_date`), so relative phrases are resolved by the model into forms `parse_valid` reads. | `{id, properties:{...}}` |
| 7 | Relationships prompt | `build_relationships_prompt` → `assemble_relationships_prompt`, `relationship_pairs` | Lists every declared `relates_to` pair `A → B: REL, REL`; the model may only use extracted entity ids. Code then adds one `EXTRACTED_FROM` (entity → chunk) per entity. | `{source_id, target_id, rel_type, description, properties}` |
| — | Chunk splitting on failure | `_extract_splitting`, `_merge_*_pieces`, `_rewrite_entity_ids` | A cut-off answer re-runs on halves; ids rewritten chunk-scoped. | |
| 8 | Name candidates | `canonicalize.py:lookup_name_candidates` (via `ingest._name_candidates`) | Per extracted `named_classes` name: alias equality, then top-3 on `entity_name_embedding` above `ARTMIND_NAME_LOOKUP_MIN_SIM` (0.80), same class + domain. | `{(class, name): [existing name]}` |
| 9 | Canonicalisation | `canonicalize.py:canonicalize_document`, `build_canonicalization_prompt`, `_apply_mapping` | **One LLM call per document** over all extracted names, shown vocabulary + candidates with `type/about` detail; marks `[listed alias]`. Never raises (identity map on failure). | `raw name → canonical name` |
| 10 | Document entity fold | `document_entity.py:fold`, `own_entities`, `stamp_own_dates`, `date_labels` | Where the schema opts in (`document_entity: {classes: [...]}`), names that carry the document's **reference** (letters+digits from filename/title, `CN012`=`CN12`) and otherwise only title words, `DOCUMENT_TYPE_WORDS`, ordinals, dates are folded into the most-used variant; deictic names ("This Amendment") folded or scoped to the document. Own date stamped from a defined term or the document date. No LLM. | `canonical_names` updated; `Fold` records |
| 11 | Observations build | `ingest.py:_build_observations` → `observations.py:build_observation` | One observation per (chunk, canonical identity). Property keys normalised (`normalize_property_keys`, `property_aliases`, number variants) and filtered to declared keys (`filter_declared`, dropped counted). Fact valid time from a `temporal: valid_from` property (`_fact_valid_time`), else the document's. Occasion names lose dates (`strip_occasion_date`); occasion key gets the date token. | `:Observation {id, name, canonical_name, key, entity_class, _domain, doc_id, doc_version, chunk_id, _kind, type, description, context[], aliases[], _valid_*, _doc_valid_*, <declared props>}` |
| 12 | Loss guard | `extract_kg` (stash/restore) | Refuses to stage if a chunk step failed or a `--reextract` of an unchanged note comes back empty. | `logs/reextract-stash/` |
| 13 | Summary tree | `summary_tree.py`, `ingest._summarise_chunks` | Chunk + document summaries, every domain. | `summaries.json` → `:DocSummary` |
| 14 | Staging | `ingest.py:write_staging` | Atomic folder swap of `document.json`, `chunks.json`, `observations.json`, `relationships.json`, `summaries.json`, `document_context.json` under `<kg>/<domain>/<document key>/`. | staging folder (document key `<stem>~<12 hex>`) |
| 15 | Commit | `ingest.py:commit_to_graph` → `_commit_document_tx`, `_write_observations`, `_write_relation_observations` | Writes `:Document`, `:DocChunk` (`PART_OF`), `:Observation` (`EXTRACTED_FROM` chunk), and relationships as `(:Observation)-[:ASSERTS_RELATION {rel_type,...}]->(:Observation)`. **Endpoints resolve only against this document's own observations** (by chunk+name, then same-day undated variant, then name); unresolved → silently dropped. `source/target_observation_id` bypass (table2graph). Bumps `catalogue.state`. | |
| 16 | Projection | `projection.py:rebuild`, `merge_observations` (pure), `_sync_relates_to` | `:Entity` rebuilt deterministically from observations by aggregate key; `AGGREGATES` entity → observation; winner by latest `_doc_valid_from` (`_winner_sort_key`, kind-aware); `context` capped (`CONTEXT_CAP` 12); `:Conflict` for occurrent disagreement; `RELATES_TO {rel_type, observation_count, chunk_ids, doc_ids}` aggregated from `ASSERTS_RELATION`; `SAME_AS` member → canonical; retractions (`apply_retractions`). | `:Entity {_id = sha256(key), key = name|class|domain, ...}` |
| 17 | Embeddings | `ingest.embed_missing_entity_embeddings`, `embed_sweep.reconcile_passages` | Entity `embedding` (`name: description`) and `name_embedding` (`projection.name_embedding_text`); passages (~1200 chars) under each DocChunk carry text vectors; summaries embedded. | `entity_embedding`, `entity_name_embedding`, `entity_name_ft`, `passage_text_ft` |

Chunks-only domains (`graph_extraction: false`, `schema_validate.graph_extraction_enabled`) skip
4-10 and stage empty observations.

---

## 2. Schema concepts (`<run>/domains/schemas/*_schema.yaml`, contract in `domains/meta.yaml`)

| Concept | Key | Validated / read by | Notes |
|---|---|---|---|
| Entity class | `entity_types: {CLASS: decl}` (map; list form rejected) | `schema_validate.validate_schema` | Class label must not sanitize to `ENTITY`. |
| Kind | `kind: recurrent \| occurrent` (mandatory) | `validate_schema`; `observations.class_kind` (undeclared → occurrent) | Drives naming rule (`meta.kind_naming_rules`), winner/conflict rule. |
| Identity kind | `identity: name \| occasion \| category` (`IDENTITIES`) | `schema_validate.class_identity` (**the one reader**; default `name` for recurrent, `occasion` otherwise), `classes_with_identity`, `identity_warnings`, `temporal_warnings` | `meta.identities` prose; `identity_naming_rules.occasion` replaces the kind rule in the prompt. |
| Types | `types:` (closed list) or `type_examples:` (illustrative) | `class_types`, `type_key`, `_types_errors` | Only personal_journal uses closed `types:` (one class); every other packaged schema uses `type_examples:`. |
| Properties | `properties: {key: {description, temporal, required, keep_reason}}` | `_property_decl_errors`, `declared_property_keys`, `filter_declared`, `property_reference_report` | `temporal:` ∈ `valid_from, valid_to, due, review` (`TEMPORAL_VALUES`). Undeclared keys dropped at observation build. |
| Relationships | per class `relates_to: {TARGET: [REL, ...]}` (not a top-level `relationships:`) | `prompt_builder.relationship_pairs`; reserved names `RESERVED_REL_TYPES` (`SUPERSEDES, EXTRACTED_FROM, PRIOR_STATE, RELATES_TO, ASSERTS_RELATION, AGGREGATES`); `reserved_relationship_warnings`; `table2graph._declared_rel_types` | A rel entry may carry a property note in parentheses. |
| Naming hints | `naming_example: {right, wrong}` (recurrent only), class `guidance`, schema `guidance: {entities, properties, relationships}`, `subject`, `persona` | `prompt_builder` | |
| Property aliases | `property_aliases: {variant: canonical}` | `_property_alias_errors`, `property_alias_warnings`; `observations.property_key_rules` | |
| Document entity | `document_entity: {classes: [...]}`, date labels | `_document_entity_errors`; `document_entity.document_classes`, `date_labels` | Only `contracts_schema.yaml` opts in. |
| Chunks-only | `graph_extraction: false` | `graph_extraction_enabled`, `graph_extraction_warnings` | `research_papers_schema.yaml`. Not inherited by dotted children. |
| Preprocess | `preprocess: {audio: recipe}` or `{recipe, output: note, to}` | `PreprocessBinding`, `domain_preprocess_binding` | Not inherited. |
| Document time | `temporal.document: {valid_from, valid_to, revised, version: [labels]}`, `temporal.document_patterns` (filename / first_line), `temporal.relative_anchor: document.valid_from` | `_temporal_document_errors` (`DOCUMENT_TEMPORAL_KEYS`); `temporal.lift_document_dates`, `_match_document_pattern`, `relative_anchor_date` | |
| Family | dotted domains `banking.policy` | `schema_validate.family_schema` | A root carries its children's classes for readers. |

Outside the schema but per domain: `domain_config.narrator(domain)` (narrator entity: name,
aliases, class; read by `identity.py`), `name_corrections`/`name_rejections` (plan config),
the mart declaration (§5), insights config `domains/insights/<domain>.yaml`, table mappings.

---

## 3. Identity tools and how they skip classes

| Tool | Where | `name` | `occasion` | `category` |
|---|---|---|---|---|
| Vocabulary retrieval, exact hits, name lookup | `canonicalize.named_classes` | yes | **skipped** (keyed by day) | yes (keeps one spelling) |
| Preprocess `names` step | `preprocess/names_step.py` | `named_classes` | skipped | yes |
| Aggregate key | `observations.aggregate_key` / `observation_id` | `name|class|domain` | `name~<token>|class|domain`, token = `occasion_token(_valid_from, precision)`; read back by `split_occasion` | as `name` |
| Explicit identity | `aggregate_key(identity=...)`, `normalize_identity` | table2graph, `update confirm` link | ignored for occasion token | |
| entity-resolve twins | `identity.twin_groups` | twins warned | **skipped** | **skipped** |
| entity-resolve narrator | `identity.py`, `domain_config.narrator` | first-person reference → narrator (`matched_by: narrator`) | | |
| Same-as review | `sameas.identity_refusal` (used by `propose`) | allowed | only same date token | **refused** |
| Same-as clustering | `refine_graph._mergeable`, occasion date-slot grouping | yes | yes (by name, refused across dates) | **excluded** |
| Insights `same_as_candidates` | `insights/detectors/same_as.py:_run` | `candidate_pairs` | `_same_date_pairs`; co-mention day overlap ignored | not excluded by identity in this detector; `kinship_ok = cls == "PERSON"` or `relationship_to*` props |
| Conflict pairing | `conflicts.candidate_pairs` | yes | paired only on the same day | **excluded** (`$categories`) |
| Happenings / timeline | `graph_query` `timeline`, `happenings` | — | the **only** classes listed | — |
| Prompt naming | `prompt_builder._render_class_block` | kind rule | `identity_naming_rules.occasion` | kind rule |

So the "skip list" an `identity: unit`-style kind would join exists in ~8 places, each calling
`class_identity` / `classes_with_identity` (good: one reader), but each skip is written inline.

---

## 4. Time

- **Parser:** `temporal.parse_valid` → `ValidTime` (start, end exclusive, precision
  `PRECISIONS = day|month|quarter|half|year|none`, `time_of_day`). Never raises. It does **not**
  resolve relative phrases: the properties prompt does, given the anchor date
  (`prompt_builder._render_anchor_date_section`, `temporal.relative_anchor_date`).
- **Document valid time:** `ingest._document_valid_time` (frontmatter, `temporal.document` labels,
  `document_patterns`, ingestion default with precision `none`; `date_is_only_the_default`).
- **Fact valid time:** `ingest._fact_valid_time` from the class's `temporal:` properties
  (`temporal._entity_temporal_mapping`); `_due`, `_review` separate.
- **Fields:** valid time `_valid_from, _valid_to, _valid_precision, _valid_time_of_day,
  _valid_time_source, _valid_to_by`; document copies `_doc_valid_from, _doc_valid_to`; record time
  `_recorded_at, _retired_at, _retired_by, _revived_at, _record_time_approx`.
- **Occasion "when":** already part of identity: `occasion_token` at the date's precision, in the
  key's name part. "When" is never a relationship today.
- **Supersession:** `supersession_direction.decide` (explicit links → `Status` → `_valid_from`;
  never version strings); `temporal.apply_supersession` / `unapply_supersession` /
  `supersession_effect` with `scope` (default `document`; document-level lineage only), records in
  `supersession_records`; `ingest detect-supersession`, `ingest unsupersede`.
- **Versions:** `doc_version` on observations; `:ObservationHistory`, `:DocSummaryHistory`;
  `document-history`, `entity-history --knownAsOf`. Versioning is per document (`decide_version`);
  nothing below the document has its own version identity.
- **Retime:** `retime.py` re-derives dates, occasion keys and declared-key filtering from staging,
  no LLM.

---

## 5. Readers of the graph and their assumptions

| Reader | Where | What it assumes |
|---|---|---|
| Mart | `mart/declaration.py` (`<home>/domains/mart/<domain>.yaml`, `format: 1`), `mart/graph.py`, `tables.py`, `wholes.py`, `rules.py`, `enrich.py` | Declared: `facts: {happening: [classes], mention: [classes]}`, `dimensions.person` (`class`, default **`"PERSON"`**; `seed.property`, `words`, `collectives`, `from_properties`, `same_chunk`), `dimensions.place` (`class`, default **`"LOCATION"`**; `seed.edges` = declared predicate list), `dimensions.type` (`classes`, `property` default `type`, `families`, `families_by_name` = name-word lists), `wholes.<kind>` (`from`, `where.type_family`, `where.place: away`, `join.consecutive_days/share`, `anchor`, `match`, `window.grows_while_gap_days`), `home.city`, `home.away_place_types`. Fact→member reads **any** `RELATES_TO` (role = `rel_type`) and same-chunk co-mention (`AGGREGATES`/`EXTRACTED_FROM`). Word lists: `mart/data/kinship.yaml` (`mart/words.py`, vault override `words/<name>.yaml`); `PERSON_LEVELS`, `PLACE_LEVELS`. |
| Views | `kg_views/` (`<home>/domains/views/<name>/view.yaml`) | Arbitrary reviewed Cypher; `schema_validate.view_property_refs` checks `CLASS.key` refs only, not predicates. brain01's `trips_by_year` (one predicate) and `meetings_in_range` (name words) are vault data (note 12, D3). |
| Insights | `insights/profile.py`, `projections.py`, `detectors/*` | `profile` anchor: config, else the single **`PERSON` with `type == "self"`**, else day coverage. `communities`: **`PERSON`** if recurrent, else recurrent classes. `transitions`: `TRANSITION_VERBS` (JOINED, LEFT, MOVED_TO, MARRIED_TO, …) + config `extra_verbs` matched against `rel_type`. `narrate`: **`ORGANIZATION`, `LOCATION`** treated specially. `same_as`: `kinship_ok` = **`PERSON`** or `relationship_to*` props; `insights/aliases.yaml` kinship names. `open_loops`: configured `class` + `property`. Most detectors otherwise iterate `classes_of_kind("recurrent")`. |
| Happenings | `graph_query` `happenings` | Occasion classes via `classes_with_identity(..., "occasion")`; term match on `entity_name_ft` (name, aliases) — **needs a meaningful name**; participants/places one hop away limited to `HAPPENING_PEOPLE_CLASSES = ("PERSON",)`, `HAPPENING_PLACE_CLASSES = ("LOCATION", "PLACE")`. |
| Timeline | `graph_query` `timeline` | All occasion classes, ordered by `_valid_from`. |
| Patterns / entity-context / text2cypher | `graph_query.py`, `text2cypher.py` | Schema-driven; text2cypher prompt cites `'LOCATION'`, `'PERSON'` as examples only. |
| Review answerability | `reviews/answerability.py` | Mentions `WENT_TO`, `PERSON`, `LOCATION` (pattern matcher for dossiers). |

---

## 6. Structured / table paths

- **`table2graph`** (`table2graph.py`, format `artmind/skills/artmind-create-schema/references/table_mapping.md`):
  declarative, no LLM. `TableMapping {tables (globs), domain, row_key, row_text_include/exclude,
  valid_from, entities, relationships, skip_chunks}`; `EntitySpec {alias, entity_class, name
  (template), properties (FieldSpec + transforms), type, description, versions, when, lookup,
  aliases (+sep)}`; `RelationshipSpec {source, rel_type, target}` checked against `relates_to`
  (`validate_mapping`). Names via `render_template`; identity is **explicit**
  (`aggregate_key(identity=)`); occasion classes get dated keys (line ~717). Endpoints passed by
  observation id. Committed with `_commit_document_tx`. **This is the existing deterministic
  "row → entity + relation" mechanism.**
- **docx/docling tables:** `docling_render.tidy_tables`, `compact_tables`, `normalise_tables`
  (every table a top-level block), `docx_convert` (same tidy rules, comment callouts naming the
  row). Chunker keeps a table header with its rows (`_carry_trailing_table_headers`).
- **Page check:** `page_check.coverage`, `structural_flags`, `reversed_numerics`;
  `page_repair` (pdf only, `ARTMIND_PAGE_REPAIR`). Guards conversion fidelity, not structure.
- **Structured store:** `db` commands, `text2sql`/`sql_browser`, `table_metadata` — rows as
  DuckDB views, separate from the graph.

What does **not** exist: any record of markdown structure below the chunk. `header_path` is a
string for the chunk's first section only; list items, numbered headings, bold-titled items,
`:` lead-ins and table rows in prose documents are invisible after chunking.

---

## 7. The experiment and the study's tactical names

`artmind/experiments/closed_task.py`, switched on by `ARTMIND_EXPERIMENT_CLOSED=<vocabulary json>`
(`enabled()`). Four `# EXPERIMENT` hooks in `ingest.py:extract_kg`: (1) skip
`retrieve_vocabulary` (~l.4432), (2) replace the entities step with `closed_task.extract` (~l.4605),
(3) take relationships from that call instead of the relationships prompt (~l.4688), (4) skip
`canonicalize_document` **and** `document_entity.fold` (~l.4935). Properties, observations,
commit and projection are unchanged.

What `extract` does: `_candidates` = vocabulary entries whose normalised forms occur in the chunk
(plus kin words, narrator first, cap 60, restricted to the schema's classes); `_render` builds one
prompt with link classes (`identity: name`), occasion classes (with `type_examples`), label
classes (`identity: category` with a label list), declared predicates from `relationship_pairs`;
answer `{mentions:[{m,text,link:C#|NEW,class}], facts:[{subj,pred,obj}], occasions:[{class,type,date,who,where}], labels:[...]}`;
code validates spans, links, predicates against declared pairs, occasion types against
`type_examples`, labels against lists. Occasions are named by their **type** (the E1 gap) and
linked to who/where with the first declared predicate for the pair.

| Study name | Nearest existing artmind term | Comment |
|---|---|---|
| closed task | entities step + vocabulary retrieval + canonicalisation, merged into one call that **links** rather than names | "closed linking to the vocabulary" |
| vocabulary (json) | name vocabulary (`retrieve_vocabulary`), `named_classes`, exact name hits, `domain_config.narrator`, mart `kinship.yaml` | the study's is a pre-built list, not retrieved per document |
| candidate | vocabulary entry / name candidate (`lookup_name_candidates`) | |
| NEW | an extracted name that canonicalisation leaves as itself | today every name is "new" until canonicalised |
| link | canonical name / `SAME_AS` / explicit identity | |
| occasion (who/where/when) | `identity: occasion` class; when = `_valid_from` + `occasion_token`; who/where = `RELATES_TO` to name-identity entities | |
| label | `identity: category` class + closed `types:` | |
| rule-like class | descriptive `kind: recurrent` classes (policy, control, clause…) | no existing term; D2 proposes identity `unit` |
| unit / structure unit | DocChunk (`header_path`, `block_hash`), table2graph row entity, `document_entity` | nothing below the chunk exists |
| named clause / named list | `document_entity` reference rule (letters+digits) is the nearest deterministic naming | |
| presence path | `RELATES_TO` from an occasion to person/place; mart `place.seed.edges`, `from_properties`, `same_chunk` | mart already declares it per domain |
| type family | mart `dimensions.type.families` / `families_by_name`, `wholes.where.type_family` | |
| arm A/B/C | none (study vaults `kgx_*`) | drop |

---

## 8. Design concept → existing mechanism → gap

| Design concept | Existing mechanism it extends | Gap |
|---|---|---|
| Closed linking of named entities to a vocabulary | `canonicalize.retrieve_vocabulary` + `exact_name_hits` + `lookup_name_candidates` + `canonicalize_document` (post-hoc, LLM) | Linking happens after open naming; vocabulary is per-document retrieved (seed = first 3 chunks) not per chunk; no in-code span validation; no "new name" admission rule (E5); no narrator in vocabulary (only entity-resolve). |
| Vocabulary source | name vocabulary (graph), `domain_config.narrator`, `name_corrections`, insights `aliases.yaml`, mart `kinship.yaml` | Several word/alias stores, no single vocabulary contract; study's json is outside artmind. |
| Occasion contract what/when/who/where | `identity: occasion`, `identity_naming_rules.occasion`, `occasion_token`, `strip_occasion_date`, `happenings`, mart `facts.happening` | who/where are ordinary optional relationships; nothing requires them or a name (E1, E2); `happenings` hard-codes PERSON / LOCATION / PLACE. |
| Category labels | `identity: category`, `types:` | Labels are free entities named by the model; no closed label list beyond `types:`. |
| Type for every mention | `types:` / `type_examples:`, mart `type.families` | `type_examples` is illustrative; type missing on many classes (E3). |
| Structure-anchored units (headings, list items, table rows) | `_split_markdown` (`header_path`, `block_hash`), table-header carry, docling table normalisation, `table2graph` row → entity | No structure model below the chunk; `header_path` only first section; packing merges sections. |
| Named clauses / named lists, clause keys | `document_entity` reference + `names_document`; explicit `identity` in `aggregate_key` | No clause-number key; no list-member relation; no per-unit identity kind (D2: `identity: unit`). |
| Citation links (AMENDS / REFERS_TO to a clause) | `document_entity.fold` resolves "the Agreement"; supersession records (`Supersedes` links) | Supersession is document-level only (`scope`); no clause-level reference resolution. |
| Unit identity across versions | aggregate key + projection winner by `_doc_valid_from`; supersession closes validity | Keys are content names; D2a version-scoped keys need a key form with document scope (like `document_entity`'s scoped name). |
| Skip lists for a new identity kind | `class_identity` single reader; skips in `named_classes`, `twin_groups`, `sameas.identity_refusal`, `refine_graph._mergeable`, `conflicts.candidate_pairs`, insights `same_as` | Each skip is inline; a new kind must be added in each (E4c). |
| Predicates declared, not hard-coded | `relates_to`, `RESERVED_REL_TYPES`, mart `seed.edges` | insights `TRANSITION_VERBS`; views by predicate name (D3/G2). |
| Relations kept | `_write_relation_observations` | Endpoint must be an observation of the same document; else silently dropped (E6 candidate cause). |
| Deterministic, no-LLM steps | `document_entity`, `table2graph`, `retime`, preprocess `names` | Pattern exists; no shared "structure step" module. |
| Context sentence per mention | observation `context[]`, `CONTEXT_CAP` | Optional; the closed call fills it by `_sentence` (E8). |

---

## 9. Hard-coded schema-specific assumptions found in code

Class names:
- `mart/declaration.py`: person dimension default class `"PERSON"`, place default `"LOCATION"`.
- `graph_query.py`: `HAPPENING_PEOPLE_CLASSES = ("PERSON",)`, `HAPPENING_PLACE_CLASSES = ("LOCATION", "PLACE")`.
- `insights/profile.py`: anchor = single `PERSON` with `type == "self"`.
- `insights/detectors/communities.py`: prefers `PERSON`.
- `insights/detectors/same_as.py`: `kinship_ok = cls == "PERSON"` (or `relationship_to*` props).
- `insights/narrate.py`: `ORGANIZATION`, `LOCATION` special-cased.
- `reviews/answerability.py`: `WENT_TO`, `PERSON`, `LOCATION`.
- `text2cypher.py`: `'LOCATION'`, `'PERSON'` as prompt examples (harmless).
- `experiments/closed_task.py`: `cls == "PERSON"` for initial forms and role words.

Predicate names:
- `insights/detectors/transitions.py`: `TRANSITION_VERBS` (JOINED, LEFT, QUIT, STARTED, RESUMED,
  STOPPED, MOVED_TO, MOVED_FROM, MARRIED_TO, DIVORCED, ENROLLED_IN, GRADUATED_FROM, RETIRED_FROM,
  PROMOTED_TO), extendable by config.
- `reviews/answerability.py`: `WENT_TO`.
- Vault views (not code): `trips_by_year` on one predicate (note 12).

Word lists:
- `document_entity.DOCUMENT_TYPE_WORDS`, `_ORDINALS` (contract/document words, English).
- `observations.py` occasion-date regexes (`_MONTH`, `_WEEKDAY`, `_RELATIVE_DAY`), English.
- `temporal.py` month names, supersession notice regexes (`## Supersession Notice`).
- `mart/data/kinship.yaml`, `PERSON_LEVELS`, `PLACE_LEVELS`; mart `families_by_name` (declared, per vault).
- `insights/aliases.yaml` kinship names.
- `canonicalize.note_phrases`: capitalisation rule for one-word phrases (English-centric).
- `experiments/closed_task.py`: `FIRST`, `PRONOUNS`, `NOT_FIRST`, `ROLE_WORDS`, `FILLER`, `KIN_NOUNS`
  (journal-specific; English).

Defaults that encode a schema: `class_identity` default (`recurrent` → `name`, else
`occasion`); `class_kind` default `occurrent`; `meta.yaml identity_naming_rules.occasion`
examples ("Tennis", "Lake trip").

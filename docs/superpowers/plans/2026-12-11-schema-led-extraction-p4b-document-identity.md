# Schema-led extraction P4b: document identity and vocabulary upkeep — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** names confined to one document really are confined to it (keys carry a document token), name
variants within a document fold by code with one narrowed model call for what code cannot settle,
vocabulary decisions and promotion rewrite staging without re-extraction, and ingest reports what waits
for review.

**Architecture:** a document scope token in the aggregate key (`name#d-<10 hex>|CLASS|domain`) for
document-scoped linking entities and undated occasions; `artmind/linking/document.py` (code fold + the
narrowed call) between the chunk steps and `_build_observations`; `artmind/vocabulary/rekey.py` (pure
plan + staging rewrite + commit + one rebuild) used by every review decision and by
`artmind/vocabulary/promote.py`; promotion runs once per ingest run before the deferred rebuild.
Open-mode extraction is untouched throughout (the P4a golden test guards it).

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`), Neo4j (mocked in tests:
assert on Cypher and params actually sent, CLAUDE.md "Testing implications" §3).

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.3, §6.7, §7.1, §10.2–§10.4.
**Roadmap:** `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P4b row and the
"Carried forward from P3 / P4a" sections).

---

## Scope

In:
1. Document scope in keys: document-scoped names (`_scope: document`) and undated occasions (decided
   2026-12-11) key with a document token, so they never merge across documents.
2. §6.7 by code: proposed-name variants (case, spacing, title, surname vs full name) fold within a
   document; overridable title words.
3. §6.7 narrowed call (C3): one call per document, only when it has described people or variants code
   left ambiguous; a described person revealed by name becomes a same-as **proposal** (never a merge).
4. §10.3 rekey: `vocabulary rename | merge | split | reject` rewrite staged keys (and relationships),
   commit the changed folders, rebuild once; dry run names the observations.
5. §10.2 promotion (C1c): a document-scoped name seen in a second document (or in one, for an
   `admit: always` class) becomes a `pending` entry and both documents rekey to it; runs once per ingest
   run and as `artmind vocabulary promote`.
6. §10.4 reporting: `proposed_names` per file on the job row and in `job-status`; `ingest sync` names the
   pending entries.
7. Upkeep: dotted children read their family root's vocabulary when they have none of their own; an alias
   equal to another same-class entry's name is refused by review; `vocabulary propose` re-raises
   programming errors; open mode removes a stale `drops.json`; occasion `:Entity` carries a merged
   `_derivation`.

Out (later plans): `_label_of` reader (P5), Curate pane and plugin notice (P9), readers of roles and
families (P6), retiring `retrieve_vocabulary` from open mode (it goes when open mode goes, P8/P9; P4b
makes no new caller).

**Design notes (decided here, flagged to the user):**
- §6.3 item 3 ("document-scoped names linked earlier in the same document" as candidates) is met by keys,
  not by candidates: chunks run in parallel, so a later chunk cannot see an earlier chunk's answer
  without serialising extraction. A document-scoped name has one key across all chunks of its document
  (the scope token), and the code fold of item 2 joins its variants across chunks. Pronouns were never
  linked (P4a drops them), so nothing is lost that candidates would have given.
- Dotted child domains (`journal.work`): extraction and review read the child's own vocabulary file when
  it exists, else the family root's (`journal`). `vocabulary propose --domain journal.work` writes the
  child's file. Keys still carry the child domain, as today.

## File structure

| File | Change |
|---|---|
| `artmind/observations.py` | `SCOPE_SEP`, `scope_token(folder_name)`, `aggregate_key(..., scope=)`, `observation_id(..., scope=)`, `build_observation(..., scope=)` |
| `artmind/ingest.py` | `_build_observations(scope_token=)`; `extract_kg` linking: document fold + narrowed call, `_reveals`, `proposed_names`, stale `drops.json` in open mode; commit proposes same-as for `_reveals` |
| `artmind/linking/document.py` | new: `fold_variants`, `title_words`, `DocumentNames` |
| `artmind/linking/prompts.py` | `document_call(...)` |
| `artmind/linking/check.py` | `check_document(answer, ...)` |
| `artmind/schema_validate.py` | `name_titles:` validation |
| `artmind/vocabulary/rekey.py` | new: `plan_folder`, `rekey_domain` |
| `artmind/vocabulary/promote.py` | new: `find`, `promote_domain` |
| `artmind/vocabulary/model.py` | `load_for(domain)` (family fallback), `alias_conflicts` |
| `artmind/vocabulary/review.py` | refuse alias conflicts |
| `artmind/cli.py` | review commands rekey; `vocabulary promote`; `ingest sync` vocabulary block; propose except |
| `artmind/worker.py` | `_finalize_job` promotes before the rebuild |
| `artmind/db.py`, `artmind/jobs.py` | `proposed_names` column, per file and per job |
| `artmind/projection.py` | occasion `:Entity` `_derivation` |
| `artmind/cli_conventions.py` | `vocabulary promote` in `WRITE_COMMANDS` (tier 1) |
| `test/...` | one test file per task (names below) |

Shared test fixtures: `test/_linking.py` (P4a: `SCHEMA`, `vocabulary()`), `test/_vocabulary_cli.py`
(P3: `run`, `seed`, `voc_home`), `test/_dry_run.py`, `test/_neo4j_recorder.py`. Invented names only.

---

### Task 1: Document scope in the aggregate key

**Files:** Modify `artmind/observations.py`, `artmind/ingest.py` (`_build_observations`, its caller in
`extract_kg`). Test: `test/test_document_scope_key.py`.

The token: `SCOPE_SEP = "#"`; `scope_token(folder_name) = "d-" + sha256(folder_name)[:10]` where
`folder_name` is the document's staging folder name (its document key, stable across re-extraction and
versions). Key name part: `f"{name}{SCOPE_SEP}{token}"`; an occasion never carries both a date token and a
scope token (a dated occasion is not scoped).

- [ ] **Step 1: tests** (`test/test_document_scope_key.py`)

```python
from artmind.observations import (SCOPE_SEP, aggregate_key, build_observation, key_string,
                                  observation_id, scope_token, split_occasion)


def test_scope_token_is_stable_and_short():
    assert scope_token("2025-03-12~abc123def456") == scope_token("2025-03-12~abc123def456")
    assert scope_token("a").startswith("d-") and len(scope_token("a")) == 12
    assert scope_token("a") != scope_token("b")


def test_scoped_key_carries_the_token():
    key = aggregate_key("Raj", "PERSON", "journal", scope="d-0123456789")
    assert key == (f"raj{SCOPE_SEP}d-0123456789", "PERSON", "journal")


def test_two_documents_never_share_a_scoped_key():
    a = aggregate_key("Raj", "PERSON", "journal", scope=scope_token("note-a"))
    b = aggregate_key("Raj", "PERSON", "journal", scope=scope_token("note-b"))
    assert a != b


def test_observation_id_includes_scope():
    plain = observation_id("c1", "Raj", "PERSON", "journal")
    scoped = observation_id("c1", "Raj", "PERSON", "journal", scope="d-0123456789")
    assert plain != scoped


def test_identity_wins_over_scope():
    assert aggregate_key("x", "PERSON", "j", identity="Fixed", scope="d-0123456789")[0] == "fixed"


def test_split_occasion_ignores_a_scope_token():
    assert split_occasion("team meeting#d-0123456789") == ("team meeting#d-0123456789", None)
```

Plus, in the same file, `_build_observations` tests (pattern: `test/test_linking_extract_kg.py` builds
entities by hand; `_build_observations` is importable from `artmind.ingest`):
- a linking entity with `_scope: "document"` and `scope_token="d-0123456789"` → its observation `key` ends
  `#d-0123456789|PERSON|journal` and the observation keeps `_scope`;
- a linking occasion with `_when` and no date (undated) → key `team meeting#d-…|EVENT|journal`,
  `_valid_precision: none`, `_valid_time_source: undated`, and `_scope: "document"` is set on it;
- the same occasion with a date → key `team meeting~2025-03-10|EVENT|journal`, no scope token, no `_scope`;
- an entity with `_vocabulary_id` → no token;
- an open-mode entity (no linking keys) → key unchanged (and the P4a open golden still passes).

- [ ] **Step 2: run, see them fail.** `uv run --group dev pytest test/test_document_scope_key.py -q`

- [ ] **Step 3: implement**

In `observations.py`, beside `OCCASION_SEP`:

```python
#: Joins a document-scoped name and its document's token inside the key's name part:
#: `raj#d-0123456789` (spec 2026-12-10 §10.2; undated occasions, decided 2026-12-11). Never a
#: fourth `|` part, and never with an occasion date token.
SCOPE_SEP = "#"


def scope_token(folder_name: str) -> str:
    """`d-` + 10 hex of the document's staging folder name (its document key): stable across
    re-extraction and versions of one vault file, different for every other file."""
    return "d-" + hashlib.sha256(str(folder_name).encode("utf-8")).hexdigest()[:10]
```

`aggregate_key(..., scope: str | None = None)`: after the occasion branch, `if scope and name and not
occurs_on: name = f"{name}{SCOPE_SEP}{scope}"` (identity still returns first). Thread `scope` through
`observation_id` (same pattern as `occurs_on`; read it at line ~300-330) and `build_observation(...,
scope: str | None = None)` into both calls.

In `ingest._build_observations` add `scope_token: str | None = None`. For an entity:
`scoped = linking-entity and (entity.get("_scope") == "document" or when_undated)`; pass
`scope=scope_token if scoped else None`; when `when_undated` set `observation["_scope"] = "document"`.
`extract_kg` passes `scope_token=observations.scope_token(<staging folder name>)` in linking mode only
(find the folder via the existing `_note_staging_dir` / `_chunks_key` variables in `extract_kg`; read how
`_write_drops` locates the document's folder). Open mode passes nothing.

Check the readers of keys accept the token: `same_as._parse_key`, `sameas._parse_key` (three `|` parts:
yes), `graph_query.entity_history --key/--name` (the `=~` occasion pattern must not mistake `#d-…`), and
`projection.merge_observations` keeps the stored key (`override_key` is passed at lines ~1118 and ~1435;
confirm both rebuild paths pass it, else the token would be lost when the name is re-chosen). Add a test
that `merge_observations` of two scoped observations keeps the scoped key.

- [ ] **Step 4: run** the file, `test_linking_*`, `test_observations*`, `test_projection*`.
- [ ] **Step 5: commit** `feat(linking): document-scoped names and undated occasions key with a document token`

---

### Task 2: Variant folding by code within a document

**Files:** Create `artmind/linking/document.py`; modify `artmind/schema_validate.py` (`name_titles:`, `surname_classes:`).
Test: `test/test_linking_document_fold.py`.

Rules (spec §6.7), applied only to document-scoped entities (`_scope == "document"`, not `_described`) of
one class within one document:
1. Names equal after `normalise` (case, spacing) and after dropping leading title words are one name.
2. Only for classes the schema lists in top-level `surname_classes: [PERSON, ...]` (default none; `domains
   validate` errors on a non-list or an undeclared class): a one-word name equal to the **last** whitespace
   word of exactly one longer name of the same class folds onto it ("Fowler" → "Edward Fowler";
   "O'Neil" → "Sean O'Neil", bare "Neil" does not); equal to the last word of two or more, or also the
   first word of another name → ambiguous (left for the call). PLACE/ORG names never fold this way.
3. The fold target is the longest variant (most words, then most characters, then a mixed-case spelling over all-caps/all-lowercase, then alphabetical); a
   title-only difference keeps the variant with the title dropped ("Mr Fowler" + "Fowler" → "Fowler"
   unless a longer full name exists).
4. A name equal to a linked entity's name or alias (a candidate) is not touched here (P4a already links it).

Title words: `DEFAULT_TITLES = ("mr", "mrs", "ms", "miss", "dr", "prof", "sir", "lady", "lord")`,
overridable by a schema top-level `name_titles: [..]` (list of strings; `domains validate` errors on
another type). Read with `title_words(schema)`.

- [ ] **Step 1: tests**

```python
from artmind.linking.document import fold_variants, title_words


def ent(name, cls="PERSON", **kw):
    return {"name": name, "entity_class": cls, "_scope": "document", **kw}


def test_case_spacing_and_title_fold():
    mapping, ambiguous = fold_variants([ent("Mr Fowler"), ent("mr  fowler"), ent("Fowler")], {})
    assert set(mapping.values()) == {"Fowler"} and ambiguous == []


def test_surname_folds_onto_the_one_full_name():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Fowler"), ent("Mr Fowler")], {})
    assert mapping == {"Fowler": "Edward Fowler", "Mr Fowler": "Edward Fowler"} and ambiguous == []


def test_two_full_names_leave_the_surname_ambiguous():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Alice Fowler"), ent("Fowler")], {})
    assert "Fowler" not in mapping
    assert ambiguous == [{"name": "Fowler", "class": "PERSON", "options": ["Alice Fowler", "Edward Fowler"]}]


def test_classes_never_fold_together():
    mapping, _ = fold_variants([ent("Harbour", "PLACE"), ent("Harbour", "PERSON")], {})
    assert mapping == {}


def test_linked_and_described_entities_are_left_alone():
    mapping, _ = fold_variants([ent("Fowler"), {"name": "Edward Fowler", "entity_class": "PERSON",
                                                "_vocabulary_id": "v-1"},
                                ent("a man in grey", _described=True)], {})
    assert mapping == {}


def test_titles_are_overridable():
    assert title_words({"name_titles": ["Herr"]}) == ("herr",)
    mapping, _ = fold_variants([ent("Herr Vale"), ent("Vale")], {"name_titles": ["Herr"]})
    assert set(mapping.values()) == {"Vale"}
```

(`mapping` maps a raw name to its fold target and omits names that map to themselves.)
Add `domains validate` tests: `name_titles: "Mr"` → error naming `name_titles`; a list → no error.

- [ ] **Step 2: run, see them fail.**
- [ ] **Step 3: implement** `document.py` with `DEFAULT_TITLES`, `title_words(schema)`,
  `fold_variants(entities, schema) -> (dict[str, str], list[dict])` using
  `artmind.vocabulary.forms.normalise`; deterministic ordering everywhere (sort by the rule-3 key). Add the
  `name_titles` check beside the P4a `extraction:` check in `validate_schema`.
- [ ] **Step 4: run** the file and `test_schema_validate*`.
- [ ] **Step 5: commit** `feat(linking): document-scoped name variants fold by code`

---

### Task 3: The narrowed document call

**Files:** Modify `artmind/linking/prompts.py`, `artmind/linking/check.py`, `artmind/ingest.py`
(`extract_kg` linking branch, commit). Test: `test/test_linking_document_call.py`.

Runs after every chunk step succeeded, in linking mode, **only** when the document has described entities
(`_described`) or `ambiguous` from Task 2; otherwise no call (assert none is made). One call per document
through the same LLM seam as the chunk steps (`ing._llm_extract` is what tests stub; read how
`_step` / `_extract_splitting` call it and reuse it with step name `document_names`, debug answers under
the document's `llm_debug_dir`).

Prompt (`prompts.document_call(described, ambiguous, named, context_block)`):
- `named`: the document's entity names by class (linked entities by their entry name, document-scoped
  names after the Task 2 fold), numbered `N1..`;
- `described`: numbered `D1..`, each with its class and the sentence it came from;
- `ambiguous`: numbered `A1..`, each with its options;
- answer shape: `{"described": [{"d": 1, "is": "N3" | null}], "ambiguous": [{"a": 1, "is": "N2" | null}]}`;
- rules: answer `null` unless the document itself says who it is; never a name outside the list.

Check (`check.check_document(answer, described, ambiguous, named) -> (reveals, folds, drops)`): a `d`/`a`
outside the lists, an `is` outside `N…`, a class mismatch, or a non-dict answer → drop with the P4a
`Drops` reasons (`bad_link`, `malformed`); `reveals` maps described raw name → named canonical name;
`folds` maps ambiguous raw name → chosen option. Drops merge into the document's drops (P4a `_write_drops`).

In `extract_kg` (linking): canonical names for document-scoped entities = Task 2 mapping, then `folds`;
a described entity's observation gets `_reveals` = the key string of the named entity's observation (the
named observation is in this document, so its key is known after `_build_observations`; fill `_reveals`
after building, by canonical name + class). `_reveals` is copied to the staged observation like
`_described`.

At commit (`commit_to_graph` / `_commit_document_tx`, after the document's observations are written):
for every observation with `_reveals`, call `sameas.propose(session, canonical=<named key tuple>,
members=[<described key tuple>], source="document", reason="revealed in <document title>")`. The
described observation's key is document-scoped (Task 1), so the proposal is bounded to this document.
`propose` returns None for identity refusals; log and continue. A failed proposal never fails the commit.

- [ ] **Step 1: tests** — (a) no described, no ambiguous → zero `document_names` calls; (b) one described
  "a man in grey" + named "Edward Fowler" with answer `{"described": [{"d": 1, "is": "N1"}]}` → the staged
  described observation carries `_reveals: "edward fowler#d-…|PERSON|journal"` and the commit's recorded
  Cypher includes a `MERGE (p:SameAsProposal` with `members` containing both keys and `source: "document"`;
  (c) ambiguous "Fowler" answered `N2` (Alice Fowler) → the "Fowler" observation's key is Alice's;
  (d) answer naming `N9` → dropped `bad_link`, no `_reveals`, no fold; (e) provider failure on this call →
  the document still stages (no `_reveals`, ambiguous names stay as they are), with a warning in the log
  — this call is an improvement, never a reason to refuse the file.
- [ ] **Step 2: see them fail. Step 3: implement. Step 4: run** `test_linking_*`.
- [ ] **Step 5: commit** `feat(linking): one document call for described people and ambiguous variants`

---

### Task 4: Rekey — plan and staging rewrite

**Files:** Create `artmind/vocabulary/rekey.py`. Test: `test/test_vocabulary_rekey.py`.

Pure core: `plan_folder(observations, relationships, vocab: Vocabulary, *, scope: str,
promoted: dict | None = None) -> FolderPlan` with `observations`, `relationships` (rewritten copies),
`changes: list[tuple[str, str, str]]` (`(kind, old key, new key)`), `changed: bool`.

**Idempotent, from the current vocabulary alone:** each observation's target is derived from `vocab` (the
saved, decided vocabulary) and the observation's own `_vocabulary_id` / `name` / `_scope`, never from a
before/after diff. So running it twice changes nothing the second time, and a retry after a failed commit
(`vocabulary rekey`) needs no record of the decision. Resolve an observation's `_vocabulary_id` through
`vocab`: an entry with that id → it (rename is then just "canonical = entry name"); else the entry whose
`merged_ids` holds it (merge); then, if some entry has `split_from == <that id>` and `split_alias`
equal (normalised) to the observation's verbatim `name`, that entry (split); an id resolving to nothing
or to a `rejected` entry → document scope.

Rules per staged observation (name-identity classes only; occasions and categories are never touched):
| Decision | Observations affected | New state |
|---|---|---|
| rename (entry name changed) | `_vocabulary_id == id` | canonical name = new entry name |
| merge (`after` entry has `drop_id` in `merged_ids`) | `_vocabulary_id == drop_id` | `_vocabulary_id = keep_id`, canonical = keep name |
| split (`after` entry `split_from == id`, `split_alias`) | `_vocabulary_id == id` and `normalise(name) == normalise(split_alias)` | the new entry's id and name |
| reject (`after` status `rejected`) | `_vocabulary_id == id` | drop `_vocabulary_id`, `_scope = "document"`, canonical = the verbatim `name`, scoped key |
| promotion (`promoted[(class, normalised name)] = entry`) | `_scope == "document"` and not `_described`, same class, `normalise(canonical_name)` matches | `_vocabulary_id = entry.id`, drop `_scope`, canonical = entry name, unscoped key |

Recompute `canonical_name`, `key` and `id` with the same functions `build_observation` uses
(`aggregate_key`, `key_string`, `observation_id`, passing `scope` only for a document-scoped result) and
keep every other field. Two observations of one chunk that now share an id collapse into one (keep the
first, union `aliases` and `context`). Relationships: map `source_observation_id` / `target_observation_id`
(and `source_name` / `target_name` to the new canonical names) through old id → new id; drop a
relationship that became a self-loop. A folder with no affected observation is `changed=False`.

`rekey_domain(domain, vocab, *, dry_run, promoted=None, folders=None, rebuild=True) -> dict`: for each staging
folder of `domain` (`retime.staging_folders`; skip `source_kind: table` folders as retime does), read
`observations.json` / `relationships.json`, `plan_folder` with `scope=scope_token(folder.name)`; unless
`dry_run`, write both files atomically (the staging writers' helper; read how retime writes) and
`ingest.commit_to_graph(folder, domain, defer_rebuild=True)`; then one `ingest.rebuild_projection(domain)`
when anything committed and `rebuild` is true (promotion's ingest hook passes `rebuild=False` and rebuilds
itself). Refuses a real run while the ingest worker runs (reuse `backfill`'s check at
line ~264). Returns `{folders, observations, sample (≤10 change lines, keys only), committed,
commit_failed, rebuild}`.

- [ ] **Step 1: tests** — one per rule on an in-memory folder (rename, merge, split moves only the alias's
  mentions, reject scopes them, promotion unscopes), the relationship id remap, a self-loop dropped, an
  occasion untouched, `changed=False` when nothing applies; `rekey_domain` on a tmp staging tree with
  `commit_to_graph` / `rebuild_projection` mocked: dry run writes nothing and commits nothing; a real run
  writes only the changed folders and calls `rebuild_projection` once with the domain.
- [ ] **Step 2: fail. Step 3: implement. Step 4: run** the file and `test_vocabulary_*`.
- [ ] **Step 5: commit** `feat(vocabulary): rekey staging after a vocabulary decision`

---

### Task 5: Review decisions rekey

**Files:** Modify `artmind/cli.py` (`_vocabulary_decide`), `artmind/vocabulary/review.py`,
`artmind/vocabulary/model.py`. Tests: extend `test/test_vocabulary_cli.py` and the existing
`test/test_dry_run_vocabulary_*.py`.

`_vocabulary_decide` keeps its checks, then (only when the domain's schema is `extraction: linking`;
read with `schema_validate.extraction_mode`) runs `rekey.rekey_domain(domain, new,
dry_run=dry_run)` **after** saving the vocabulary (a real run) or without saving (dry run). The effect
gains `Change("staged_observation", n, sample)` and `records` gains the changed folders; `summary` says
how many observations and documents rekey. `accept` without a name change rekeys nothing (no change
line). If the rekey's commit fails for some folder, the vocabulary stays saved and the payload's
`warnings` names the folders and the command that retries: `artmind vocabulary rekey --domain D` —
add that small command too (tier 1, `--dryRun`; runs `rekey_domain` with the saved vocabulary, which
is enough because `plan_folder` is idempotent).

Alias conflicts: `model.alias_conflicts(vocab) -> list[str]` lists an alias of one entry equal (after
`normalise`) to another same-class live entry's name. `review.accept(--alias)`, `merge` and `rename`
raise `VocabularyError` when their result adds a conflict; `model.load` only logs existing ones.

- [ ] **Step 1: tests** — rename on a linking domain: the dry run's effect counts the observations and
  writes nothing (assert file bytes and no commit call); the real run calls `commit_to_graph` for the
  changed folder and `rebuild_projection` once; an open-mode domain's rename rekeys nothing; a conflict
  is refused with exit 1; `vocabulary rekey --dryRun` reports the pending rewrite after a failed commit.
  Update the existing dry-run tests' expected `effect` (the change kinds) and add
  `test/test_dry_run_vocabulary_rekey.py`; add `vocabulary rekey` to `WRITE_COMMANDS` tier 1.
- [ ] **Step 2: fail. Step 3: implement. Step 4: run** `test_vocabulary_*`, `test_dry_run_vocabulary_*`,
  `test_cli_conventions.py`.
- [ ] **Step 5: commit** `feat(vocabulary): review decisions rekey staged observations`

---

### Task 6: Promotion

**Files:** Create `artmind/vocabulary/promote.py`; modify `artmind/cli.py` (`vocabulary promote`, `ingest
sync` deferred rebuild), `artmind/worker.py` (`_finalize_job`), `artmind/cli_conventions.py`. Tests:
`test/test_vocabulary_promote.py`, `test/test_dry_run_vocabulary_promote.py`.

`find(domain, vocab, schema) -> list[Promotion]`: read every staging folder's `observations.json` of the
domain; group document-scoped, non-described observations of name-identity classes by `(class,
normalise(canonical_name))`; a group seen in ≥ 2 folders, or in 1 when `class_admit(schema, cls) ==
"always"`, whose name is not a rejected entry's form and not already a live entry's form (then it is a
link P4a missed: promote onto that entry, no new entry) becomes a `Promotion(class, name, documents,
entry_id)`. The new entry: `Entry(id=vocab.new_id(cls, name), name=<the most common verbatim spelling>,
status="pending", documents=n, source="promotion")`.

`promote_domain(domain, *, dry_run) -> dict`: load (with the Task 8 family fallback), `find`, add the
entries, `model.check`, save (real run), then `rekey.rekey_domain(..., promoted=...)`. Effect: new entries
(names), observations rekeyed, documents.

Hooks: in `worker._finalize_job` and the `ingest sync` deferred rebuild (cli.py ~1297), for each owed
domain whose schema is `extraction: linking`, call `promote_domain(domain, dry_run=False)` **before**
`rebuild_projection`, with the rekey's own rebuild suppressed (pass a flag `rebuild=False` through
`rekey_domain`; the caller rebuilds once). Catch every exception: log, add to the finalize errors /
sync warnings, never stop the rebuild.

CLI: `artmind vocabulary promote --domain D [--dryRun] [--compact]` (tier 1; refuses a real run while the
worker runs).

- [ ] **Step 1: tests** — two folders each with a scoped "Raj" PERSON → one pending entry, both folders'
  observations unscoped onto it; one folder only → nothing (unless the class is `admit: always`); a
  rejected form → nothing; a scoped name equal to an existing entry's alias → rekeyed onto that entry,
  no new entry; the worker hook calls promote then rebuild once per domain (record call order); the dry
  run writes nothing.
- [ ] **Step 2: fail. Step 3: implement. Step 4: run** `test_vocabulary_*`, `test_worker*`,
  `test_cli_conventions.py`.
- [ ] **Step 5: commit** `feat(vocabulary): promote document-scoped names seen in a second document`

---

### Task 7: Reporting proposed names

**Files:** `artmind/ingest.py` (`file_result["proposed_names"]`), `artmind/db.py`, `artmind/jobs.py`,
`artmind/worker.py`, `artmind/cli.py` (`ingest sync` payload). Test: `test/test_proposed_names_report.py`.

Follow P4a Task 8's `drops` exactly (column `ingestion_job_files.proposed_names INTEGER`, guarded ALTER;
written when not None; cleared on retry; per-file key only when > 0; job-level sum `proposed_names`).
`extract_kg` linking sets `file_result["proposed_names"]` = the number of distinct document-scoped
observation keys staged (0 is not reported). `ingest sync`'s JSON gains `vocabulary: {domain: {pending:
<pending entries after promotion>, proposed_names: <sum over the run>}}` for linking domains it touched,
and when `pending > 0` and `next` is null, `next = "artmind vocabulary list --domain D --status pending"`.
Plugin fixtures: run `test/test_plugin_fixtures.py`; regenerate only if it fails (per CLAUDE.md).

- [ ] Steps: tests (job row, job-status per file and sum, retry clears, sync payload and `next`), fail,
  implement, run `test_jobs*`, `test_worker*`, `test_drop_counts.py`, `test_cli_conventions.py`,
  `test_plugin_fixtures.py`; commit `feat(linking): proposed names on the job row, in job-status and ingest sync`.

---

### Task 8: Vocabulary upkeep

**Files:** `artmind/vocabulary/model.py`, `artmind/ingest.py`, `artmind/cli.py`. Test:
`test/test_vocabulary_upkeep.py`.

1. `model.load_for(domain) -> Vocabulary`: the domain's own file when it exists, else the family root's
   (`domain.split(".")[0]`) when that exists, else empty. `extract_kg` (linking), `promote_domain` and the
   review commands' rekey read through it; `vocabulary propose` and the review commands still **write**
   the domain's own file (a child that wants its own list starts one by proposing). The P4a
   empty-vocabulary warning names the file it looked for and the family root's.
2. `vocabulary propose`: in the window loop, `except (TypeError, AttributeError, KeyError, NameError):
   raise` before the existing `except Exception` (a bug is a traceback, a provider failure is exit 1).
3. Open mode: `extract_kg` removes `<llm_debug_dir>/drops.json` when it exists (a domain switched from
   linking back to open).

- [ ] Steps: tests (child with own file; child without falls back; neither → empty + warning naming both;
  a `TypeError` inside `sources.ask` propagates; open-mode run removes a stale `drops.json`), fail,
  implement, run, commit `feat(vocabulary): family vocabulary for dotted children; propose re-raises bugs`.

---

### Task 9: Occasion entities carry a merged derivation

**Files:** `artmind/projection.py` (`merge_observations`). Test: `test/test_linking_projection.py`.

For an entity whose observations carry `_derivation` (only linking occasions do): `_derivation` =
`stated` if any observation is stated, else `interpreted` if any, else `inferred`; plus
`stated_count` / `inferred_count` as on `RELATES_TO` (P4a Task 9). An entity with no `_derivation` on any
observation gets none of the three keys, and nothing writes nulls that would differ from today (assert the
open golden and the params of the entity write).

- [ ] Steps: tests (three observations stated/inferred/interpreted → stated, counts 1/1; all inferred →
  inferred; none → keys absent), fail, implement, run `test_projection*`, `test_linking_*`; commit
  `feat(linking): occasion entities carry a merged derivation`.

---

### Task 10: Docs and full suite

- [ ] CLAUDE.md: extend the `artmind/linking/` row (document scope token `#d-…`, the fold and the
  document call, `_reveals` → same-as proposals) and the `artmind/vocabulary/` row (rekey, promotion,
  `vocabulary promote` / `rekey`, family fallback, alias conflicts, proposed names in job-status / sync).
  Add `vocabulary promote` and `vocabulary rekey` to the "Command routing" vocabulary line.
- [ ] `artmind/skills/artmind-curate/SKILL.md`: the vocabulary section says decisions rekey staging and
  rebuild, how to retry with `vocabulary rekey`, and that described-person reveals arrive in the same-as
  queue with source `document`.
- [ ] Roadmap: mark P4b built; move resolved carried-forward items to done; add what this plan defers.
- [ ] Run `uv run --group dev pytest test/ -q -p no:cacheprovider`; commit
  `docs(linking): P4b in CLAUDE.md, the curate skill and the roadmap`.

---

## Self-review notes

- Spec coverage: §6.3 item 3 (by keys, design note), §6.7 (Tasks 2-3), §7.1 occasions undated (Task 1),
  §10.2 promotion (Task 6), §10.3 (Tasks 4-5), §10.4 reporting (Task 7); roadmap P4b items: dotted children
  (Task 8), alias check (Task 5), propose except (Task 8), occasion derivation (Task 9), stale drops (Task 8).
- Ordering: Task 1 before 2-6 (keys); Task 4 before 5-6; Task 8's `load_for` is used by 5-6 — implement
  `load_for` first inside Task 5 if Task 8 has not landed (both tasks name it the same).
- Risk: rekey changes observation ids. A re-commit of the **same** document version may not retire
  observations whose ids no longer appear in staging (retime never changes ids, so nothing needed it).
  Task 4 must read `_commit_document_tx` / `_retire_version` (ingest.py ~3617-3660, ~5338) first. If a
  re-commit leaves stale `:Observation` nodes, `rekey_domain` retires them in the same transaction
  (relabel to `:ObservationHistory`, `_retired_at`, `_retired_by: "rekey"`, and their `ASSERTS_RELATION`
  edges as the version retirement does), with a test asserting on the Cypher and the ids sent; add
  `rekey` to the `_retired_by` list in CLAUDE.md's temporal row.

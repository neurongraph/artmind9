# Schema-led extraction P8a: the contract ahead of the schemas — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** everything the schema rewrite (P8b) and the removal of open mode (P8c) need is in place: the
complete §11.5 checks (as warnings, ready to become errors), relationship names without properties,
`artmind update` and `review reextract` on the linking calls, and an `artmind-create-schema` skill
that writes contract schemas. Nothing is removed yet, so every packaged schema, `init`, `vault new`
and the suite keep working.

**Architecture:** the checks join `contract_warnings` (`artmind/schema_validate.py`), keep their text
stable and gain one machine-readable code each, so P8c can turn them into errors by code. A new
module `artmind/linking/run.py` holds the per-text linking steps (call 1 + checks, properties, call 2
+ checks) that `ingest.extract_kg` already does chunk by chunk, so `update` and `reextract` call the
same code instead of the open prompts. The skill is rewritten against the contract.

**Tech stack:** Python 3.14, Click, PyYAML, pytest. No Neo4j, no LLM in tests (stub
`extraction.extract_with_retry` or the step function; assert on the prompts sent and on what is
staged).

**Decisions:** roadmap `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`, section
"P8 schema rework: decisions (user, 2026-12-13)". Do not reopen them. **Spec:**
`docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §11 (rules), §11.5 (checks), §6.4
(linking calls), §6.8 (checks and drop log).

---

## Design notes

1. **Warnings now, errors in P8c.** Every check below is a WARN in `contract_warnings`, with a stable code in
   brackets at the start of its text (`[identity]`, `[roles]`, `[types]`, `[family]`, `[type_examples]`,
   `[part_free_text]`, `[rel_properties]`, `[mode]`). A new helper
   `schema_validate.contract_issues(schema, name) -> list[tuple[code, text]]` is the single source;
   `contract_warnings` formats it. P8c makes `validate_schema` add `contract_issues` as errors, with no
   other change. `domains validate` JSON gains `contract_warnings: {schema: [{code, text}]}` and a
   `contract_count` (the roadmap's P1 carry-over: about 470 contract warnings would otherwise bury the
   rest); `schema_warnings` keeps carrying them as text, as today (envelope: add keys only).
2. **The checks (spec §11.5), each skipped for a chunks-only schema (`graph_extraction: false`):**
   - `[identity]` a class without an explicit `identity:` (exists).
   - `[roles]` an occasion relationship without a role (exists; declared targets only). Also: an occasion
     class with no `who` and no `where` relationship at all (nothing would read who or where of it).
   - `[types]` an occasion, **category** or part class without a closed `types:` list (category is new).
   - `[family]` a type with no `family:` where the domain's mart declaration
     (`domains/mart/<domain>.yaml`, read through `artmind.mart.declaration` if present) or a saved view
     names that class's family. Without a mart or view naming families, no warning.
   - `[type_examples]` `type_examples` on an occasion or part class, whether or not `types:` is present
     (today only when `types:` is absent).
   - `[part_free_text]` a part-class property that is neither the identifier nor `unit:` / `values:` /
     `temporal:` (exists).
   - `[rel_properties]` a `relates_to` string entry with an inline `(properties: ...)` hint (decision 3:
     relationship properties are dropped; the text says to declare distinct relationship names with the
     same role instead, e.g. `ORGANISED` / `ATTENDED`).
   - `[mode]` an `extraction:` key (it is removed in P8c; `linking` becomes the only pipeline) and the existing
     "parts need linking" warning folded under this code.
3. **`update` and `reextract` run the linking calls.** `linking/run.py` exposes
   `extract_text(text, schema, *, domain, vocab, step, anchor=None, stems=(), interpreted=False) -> LinkedText`
   with `entities`, `relationships` (role edges + call-2 edges), `properties` and `drops` (a `Drops`), where
   `step(name, build_prompt) -> (answer, ok)` is the caller's LLM call (ingest's `_step`, or a thin wrapper
   over `extract_with_retry` with the step-name prefix). `extract_kg` keeps its per-chunk resume and
   caching; it moves only its two inner functions' bodies into `extract_text`'s two halves
   (`link_entities`, `link_relationships`), so ingest behaviour is byte-identical (golden test
   `test_linking_extract_kg.py` stays green unchanged).
   - `update.extract_facts` loads the domain vocabulary (`vocabulary.model.load_for`; an empty one only
     logs, as ingest does), calls `extract_text`, and maps the result to today's `facts` shape:
     `entities[{temp_id, name, entity_class, properties}]`, `relationships[{source_temp_id,
     target_temp_id, rel_type, description}]` (rel `role` and `_derivation` added as new keys). A
     vocabulary-linked mention keeps its vocabulary name, so `find_candidates` matches it exactly. The
     drops are returned as a new `drops` key on `draft_update`'s result (envelope: add only).
   - `reviews.reextract.extract_chunk` does the same with its own step prefix (`reextract_entities`,
     `reextract_properties`, `reextract_relationships` stay the step names in `llm_calls.log`) and its
     `failed_steps`; the docstring's open-mode caveats are rewritten (it now matches ingest's linking
     calls except the document context block).
   - A schema in open mode still works for both commands until P8c: `extract_text` needs only `identity:`
     on classes, which every packaged schema has (`test_every_class_declares_identity`). Roles missing
     just mean no role edges.
4. **Relationship names, no properties (decision 3).** The 4 packaged `(properties: ...)` lines are left to
   P8b (they are schema content). P8a only warns (`[rel_properties]`). `relationship_entries` keeps
   reading them (P8c rejects them). The open relationships prompt still shows the hint until P8c deletes
   that prompt. Nothing reads relationship properties for retrieval; graph snapshots copy edge properties
   generically and keep doing so for old data.
5. **The skill** (`artmind/skills/artmind-create-schema/`): rewritten for the contract (identity on every
   class, roles on occasion relationships, closed `types:` with families, part classes, no relationship
   properties, distinct relationship names for distinct roles, one `HAPPENING` occasion class for
   journal-style domains with PLAN apart and IDEA a name class (decision 2), guidance per class "what a
   mention of this class is", no naming guidance for parts), guidance for dense, narrative and
   promotional text (spec B10); Step 8b2 says `extraction:` is going and new schemas leave it out; the two
   asset schemas rewritten to pass `contract_issues` with zero issues (they are what the skill copies).
   `domains entities-prompt|relationships-prompt` mentions are removed from the skill (P8c deletes the
   commands; `properties-prompt` stays).

## File structure

| File | Responsibility |
|---|---|
| Modify `artmind/schema_validate.py` | `contract_issues`, codes, the new checks; `contract_warnings` formats it |
| Modify `artmind/cli.py` (`domains_validate`) | JSON `contract_warnings` (structured) and `contract_count` |
| Create `artmind/linking/run.py` | `link_entities`, `link_relationships`, `extract_text`, `LinkedText` |
| Modify `artmind/ingest.py` (`_linking_entities`, `_linking_relationships`) | call `linking.run` |
| Modify `artmind/update.py` (`extract_facts`) | linking calls, today's facts shape + `role`, `_derivation`, `drops` |
| Modify `artmind/reviews/reextract.py` (`extract_chunk`, docstring) | linking calls |
| Modify `artmind/skills/artmind-create-schema/SKILL.md`, `assets/*_schema.yaml`, `assets/*_extract.md` | the contract |
| Tests | `test/test_schema_contract.py`, `test/test_linking_run.py` (new), `test/test_update.py`, `test/test_reviews_reextract.py`, `test/test_domains_cli.py`, `test/test_shipped_schema_identity.py` (assets pass) |
| Docs | `CLAUDE.md` (schema_validate row, a `linking/run.py` mention), roadmap P8 row |

---

### Task 1: `contract_issues` with codes, and the new checks

**Files:** `artmind/schema_validate.py`, `test/test_schema_contract.py`.

- [ ] **Step 1: Write the failing tests** in `test/test_schema_contract.py`. One minimal valid schema
  helper (two classes: `PERSON` name, `HAPPENING` occasion with `types: {meal: {family: social}}` and
  `relates_to: {PERSON: [{name: ATTENDED, role: who}]}`) and one test per code:

```python
from artmind.schema_validate import contract_issues

def _base():
    return {"name": "d", "entity_types": {
        "PERSON": {"identity": "name", "relates_to": {"HAPPENING": [{"name": "ATTENDED", "role": "who"}]}},
        "HAPPENING": {"identity": "occasion", "types": {"meal": {"family": "social"}}},
    }}

def codes(schema):
    return [c for c, _ in contract_issues(schema, "d")]

def test_a_contract_schema_has_no_issues():
    assert codes(_base()) == []

def test_category_class_needs_closed_types():
    s = _base(); s["entity_types"]["MOOD"] = {"identity": "category"}
    assert codes(s) == ["types"]

def test_type_examples_on_an_occasion_warns_even_with_types():
    s = _base(); s["entity_types"]["HAPPENING"]["type_examples"] = ["dinner"]
    assert codes(s) == ["type_examples"]

def test_inline_relationship_properties_warn():
    s = _base(); s["entity_types"]["PERSON"]["relates_to"]["HAPPENING"] = ["attended (properties: {role: host})"]
    assert "rel_properties" in codes(s)

def test_an_occasion_with_no_who_or_where_warns():
    s = _base(); s["entity_types"]["PERSON"]["relates_to"] = {}
    assert codes(s) == ["roles"]

def test_extraction_key_warns_mode():
    s = _base(); s["extraction"] = "linking"
    assert codes(s) == ["mode"]

def test_chunks_only_schema_has_no_issues():
    assert codes({"name": "d", "graph_extraction": False}) == []

def test_family_needed_only_where_a_mart_or_view_reads_it(monkeypatch):
    s = _base(); s["entity_types"]["HAPPENING"]["types"] = {"meal": {}}
    assert codes(s) == []
    monkeypatch.setattr("artmind.schema_validate._families_read", lambda name: {"HAPPENING"})
    assert codes(s) == ["family"]

def test_contract_warnings_text_starts_with_its_code():
    s = _base(); s["entity_types"]["MOOD"] = {"identity": "category"}
    from artmind.schema_validate import contract_warnings
    assert contract_warnings(s, "d")[0].startswith("[types] d.entity_types.MOOD")
```

- [ ] **Step 2: Run** `uv run --group dev pytest test/test_schema_contract.py -q` → the new tests FAIL
  (`contract_issues` undefined).
- [ ] **Step 3: Implement.** Move the body of `contract_warnings` into `contract_issues`, appending
  `(code, text)`; `contract_warnings` returns `[f"[{c}] {t}" for c, t in contract_issues(...)]`. Return
  `[]` when `graph_extraction_enabled(schema)` is false. Add the checks of design note 2. `_families_read(name)`
  returns the set of classes whose family a mart declaration or saved view of that domain reads: the mart's
  `declaration.load_declaration(name)` classes that use `family`, and every view of `kg_views.store` whose Cypher
  mentions `type_family` or `.family` together with the class name; any read error returns `set()` (a
  check never fails validation by itself). Keep every existing message's wording after the code prefix.
- [ ] **Step 4: Update the existing tests** that assert exact warning text (`test_contract_warnings`,
  `test_a_part_class_in_an_open_schema_warns_parts_need_linking` and any `schema_warnings` snapshot,
  `git grep -n "occasion relationships need one\|parts are extracted only" test`) to the prefixed text.
- [ ] **Step 5: Run** `uv run --group dev pytest test/test_schema_contract.py test/test_schema_validate.py
  test/test_shipped_schema_identity.py test/test_domains_cli.py -q` → PASS. Packaged schemas still validate
  (warnings only).
- [ ] **Step 6: Commit** `feat(schema): contract_issues with codes; category types, roles, families, type_examples, rel properties, mode`.

### Task 2: `domains validate` reports contract issues on their own

**Files:** `artmind/cli.py` (`domains_validate`), `test/test_domains_cli.py`, plugin fixtures if covered.

- [ ] **Step 1: Failing test:** `domains validate --domain d --compact` on a schema with one `[types]`
  issue returns `contract_warnings == {"d": [{"code": "types", "text": "..."}]}`, `contract_count == 1`,
  `ok` true, and `schema_warnings["d"]` still contains the prefixed text. Without `--domain`, every
  schema's issues are listed and `contract_count` is their sum.
- [ ] **Step 2: Implement** with `contract_issues` (one call per schema; reuse the loaded data). Stderr
  prints the contract warnings after the others, under one line `contract (schema-led extraction, P8):
  N warning(s)`.
- [ ] **Step 3:** `ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py`
  if a fixture covers `domains validate`; then `just obsidian-plugin-test`.
- [ ] **Step 4: Commit** `feat(domains validate): contract_warnings with codes and contract_count`.

### Task 3: `linking/run.py`, and ingest uses it

**Files:** create `artmind/linking/run.py`; modify `artmind/ingest.py` (`_linking_entities`,
`_linking_relationships` inside `extract_kg`); create `test/test_linking_run.py`.

- [ ] **Step 1: Failing tests** in `test/test_linking_run.py`, with a fake `step` that records the prompt
  builder's output and returns canned answers (one mention linked to a vocabulary candidate, one occasion with
  a `who` role, one call-2 relationship):

```python
from artmind.linking import run

def test_extract_text_runs_call1_then_call2_and_keeps_role_edges(schema, vocab):
    sent = []
    def step(name, build):
        sent.append((name, build("Ana had dinner with Ben.")))
        return ({"entities": CALL1, "relationships": CALL2}[name], True)
    out = run.extract_text("Ana had dinner with Ben.", schema, domain="d", vocab=vocab, step=step)
    assert [n for n, _ in sent] == ["entities", "relationships"]
    assert {e["name"] for e in out.entities} == {"Ana", "Ben", "dinner"}
    assert {(r["rel_type"], r["role"]) for r in out.relationships} >= {("ATTENDED", "who")}
    assert out.drops.to_json()["counts"] == {}

def test_a_failed_call1_returns_nothing_and_says_so(schema, vocab):
    out = run.extract_text("x", schema, domain="d", vocab=vocab, step=lambda n, b: (None, False))
    assert out.entities == [] and out.failed == ["entities"]
```

  (Reuse `SCHEMA` and `vocabulary()` from `test/_linking.py`.)
- [ ] **Step 2: Implement** `link_entities(text, schema, vocab, step, *, anchor, stems, interpreted)
  -> (entities, role_edges, drops, ok)` and `link_relationships(text, schema, entities, role_edges, drops,
  step, *, interpreted) -> (relationships, drops, ok)`: the bodies of ingest's two inner functions, with
  the candidate-cap warning and `_answers` moved too. `extract_text` runs both; it runs no properties call
  (callers do, with `build_properties_prompt`, as today) unless given `properties_step`, which `update` and
  `reextract` pass.
- [ ] **Step 3:** make `_linking_entities` / `_linking_relationships` thin wrappers over them (same `data`
  keys: `role_edges`, `drops`). Run `uv run --group dev pytest test/test_linking_extract_kg.py
  test/test_linking_run.py test/test_linking_*.py -q` → PASS, golden unchanged.
- [ ] **Step 4: Commit** `refactor(linking): per-text linking steps in linking/run.py; ingest calls them`.

### Task 4: `artmind update` on the linking calls

**Files:** `artmind/update.py` (`extract_facts`, its imports), `test/test_update.py`.

- [ ] **Step 1: Failing tests** (replace the three open-prompt tests at `test/test_update.py:33-100` and
  `:1085`):
  - `extract_facts` sends a call-1 prompt (assert it contains the vocabulary candidate line `C1 PERSON
    Alice` for a vocabulary holding Alice) and then a call-2 prompt; no `build_entities_prompt` call
    (patch it to raise).
  - The result keeps today's shape (`temp_id`, `name`, `entity_class`, `properties`; relationships with
    `source_temp_id`, `target_temp_id`, `rel_type`) plus `role` and `_derivation` on relationships.
  - A properties call is made only for classes that declare properties (the `:1085` test, on the new path).
  - An empty vocabulary still extracts (proposed names), with no error.
  - `draft_update` returns `drops` (a dict of counts).
- [ ] **Step 2: Implement** per design note 3. The step wrapper: `lambda name, build:
  extract_with_retry(f"update_{name}", model, build(text))`.
- [ ] **Step 3: Run** `uv run --group dev pytest test/test_update*.py -q` → PASS (the confirm and staging
  tests patch `extract_facts` and are unaffected).
- [ ] **Step 4: Commit** `feat(update): extract facts with the linking calls against the domain vocabulary`.

### Task 5: `review reextract` on the linking calls

**Files:** `artmind/reviews/reextract.py`, `test/test_reviews_reextract.py`.

- [ ] **Step 1: Failing tests:** `extract_chunk` sends call 1 and call 2 (step names `reextract_entities`,
  `reextract_relationships`, and `reextract_properties` only when a class declares properties);
  `proposed_side` reads the linked names; `failed_steps` names a failed call. Update the two existing step-
  order tests (`:73-86`).
- [ ] **Step 2: Implement** per design note 3; load the vocabulary of `domain` (the proposed schema may
  rename classes: a vocabulary entry whose class the proposed schema lacks is left out of the candidates).
  Rewrite the module docstring.
- [ ] **Step 3: Run** `uv run --group dev pytest test/test_reviews_reextract.py test/test_reviews*.py -q` →
  PASS.
- [ ] **Step 4: Commit** `feat(review reextract): dry-run the linking calls`.

### Task 6: the `artmind-create-schema` skill and its assets

**Files:** `artmind/skills/artmind-create-schema/SKILL.md`, `assets/fiction_schema.yaml`,
`assets/personal_journal_schema.yaml`, `assets/*_extract.md`; `test/test_shipped_schema_identity.py`.

- [ ] **Step 1: Failing test:** add the two assets to a new parametrised test
  `test_skill_assets_meet_the_contract` asserting `contract_issues(schema, name) == []` and
  `validate_schema(...) == []`.
- [ ] **Step 2: Rewrite the assets** to the contract: journal per decision 2 (`HAPPENING` occasion with closed
  types in families, `PLAN` occasion, `IDEA` name class, `STATE_CHANGE` a type, `ORGANISED` / `ATTENDED`
  instead of the `participates_in (properties: ...)` hint); fiction with roles on its scene/event
  relationships and distinct names instead of its `participates_in (properties: ...)`. Invented example text
  only.
- [ ] **Step 3: Rewrite `SKILL.md`** per design note 5. Keep its step structure; replace Step 8b2 (linking is
  the pipeline; do not write `extraction:`), the `relates_to` properties-hint paragraph (`:85-88`, `:332`),
  and the `entities-prompt` / `relationships-prompt` mentions (`:68`, `:609-611`, `:793`). Add a short
  section "Dense, narrative and promotional text" (spec B10). Also fix
  `artmind/skills/artmind-ingestion-helper/SKILL.md:571` if it names `entities_prompt`.
- [ ] **Step 4: Run** `uv run --group dev pytest test/test_shipped_schema_identity.py
  test/test_skill*.py -q` → PASS.
- [ ] **Step 5: Commit** `docs(create-schema): write contract schemas; assets meet the contract`.

### Task 7: docs, full suite, Cypher check, push

- [ ] `CLAUDE.md`: mention `contract_issues` and its codes in the schema-bound properties / validate text
  (one sentence), `linking/run.py` in the ingest row (one clause), and that `artmind update` and `review
  reextract` run the linking calls.
- [ ] Roadmap P8 row: P8a built, with the contract warning count on the packaged schemas
  (`artmind domains validate --compact | jq .contract_count`, from the run folder of a test vault, or
  `uv run python -c` over `artmind/domains/schemas/`).
- [ ] Full suite: `uv run --group dev pytest test/ -q -p no:randomly` → nothing newly failing (baseline 8619).
- [ ] `just dev-test-cypher ~/artmind_vaults/kgx_bank_d` → 0 rejected.
- [ ] Commit, push to `worktree-kg-extraction-review`.

---

## Self-review notes

- **Decisions covered:** open mode removed → P8c (this plan adds the `[mode]` warning and moves the two
  open-only callers off the open prompts, so P8c can delete them); one HAPPENING, PLAN apart, IDEA a name
  class → the skill and its journal asset (Task 6), the packaged schemas in P8b; no relationship properties
  → `[rel_properties]` warning (Task 1), skill and assets (Task 6), packaged lines in P8b, parser rejection
  in P8c; split → this plan touches no packaged schema and removes nothing.
- **Risk:** Task 3 moves code that ingest runs on every linking chunk; the golden test
  (`test/data/linking_open_golden.json` via `test_linking_extract_kg.py`) must pass unchanged, and no
  `data` key changes name. `update` changes what the model is asked: a real `artmind update` on kgx_bank_d
  (one atomic fact, LLM) is the pilot for Task 4, run by the controller, not a subagent.
- **Not in P8a:** any packaged schema change (P8b); errors instead of warnings, open-mode deletion,
  legacy fallbacks, `canonicalize.py`, `domains entities-prompt|relationships-prompt` (P8c).

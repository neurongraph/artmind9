# Schema-led extraction P5a: parts — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** in a linking domain whose schema declares `identity: part` classes, the document's structure
gives the candidate parts (clauses, sections, titled lists, items, table rows); one classification call per
batch of a section's candidates picks each part's class, declared type and declared measure / closed-value
properties; code names and keys every part, links a titled list to its members, and stages them as ordinary
observations. A class's declared `identifier:` keys its entities, whatever their identity kind.

**Architecture:** a new package `artmind/parts/` of pure modules (`candidates`, `classify`, `keys`,
`members`) plus one wiring step in `ingest.extract_kg` after `_build_observations`, reading the structure
tree P2 already builds from the body. Part observations carry a stored key identity (`_key_identity`), so
retime, backfill and vocabulary rekey never recompute their keys. Open mode, and linking schemas with no
part class, extract byte-for-byte as before (the P4a golden test and the linking tests guard it).

**Tech stack:** Python 3.14, Click, pytest (`uv run --group dev pytest`), Neo4j mocked in tests (assert on
Cypher and params actually sent, CLAUDE.md "Testing implications" §3).

**Spec:** `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.5, §7.2, §7.3, §8.2.
**Roadmap:** `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P5 row; "Carried forward
from P1 / P2 / P4a").

---

## Scope

In (P5a):
1. §7.2 identifier keys, any identity kind: a class's `identifier:` property value, when an observation has
   one, keys it as `<normalised value>|CLASS|domain`.
2. §6.5 items 1-3: candidates from the structure tree; a classification call batched by section; names by
   code.
3. §7.3 part keys: identifier → `<document identity>#<number>` for numbered sections (kept across versions
   only when the title also matches) → `<document key>@<version>#<path>`.
4. §6.5 item 5: titled-list members (`HAS_MEMBER`), an item naming a linked vocabulary entity linking to
   it, any other item a member node keyed `<list key>/item:<n>`.
5. §6.5 item 4: no part text in properties; parts carry their span (`_span_start`, `_span_end`) and
   `_part_path`, `_part_number`, `_part_kind`; readers fetch text by span (P5b, P6).
6. Validation: `HAS_MEMBER` reserved; free-text properties on part classes WARN; a part class in an open
   schema WARNs that parts are extracted only under `extraction: linking` (replaces P1's "keyed by name
   until P5" warning).

Out → **P5b** (written after P5a is built): §6.5 item 6 (mentions inside a part linked to vocabulary
entities in the classification call), §8.3 citations (`AMENDS` / `REFERS_TO` and their resolution),
`query part` gaining identity, class, type, measures, members, citations and versions, and trimming each
row to the part's span (the contracts check's 2x text), the plain `1. DEFINITIONS` top-level clause layout
(`STRUCTURE_VERSION` 2), `structure.json` in `sync_state.OPTIONAL_FINGERPRINTED_FILES`, and the
`_label_of` decision. Readers (mart sentence by span, `entity-context` part rows) are P6.

**Design notes (decided here, flagged to the user):**
- **Document identity fallback.** §7.3 says a numbered section's key uses the document entity's reference,
  "else the document key's stem without version". The bare stem would merge `12.3` of two different
  documents that share a file name in different folders. P5a uses the **document key** (`<stem>~<hash>`,
  the staging folder name), which is already stable across versions of one document. Cross-document joins
  by number then need the document entity's reference, which is what citations (P5b) resolve through.
- **Parts run only in linking mode.** Open schemas keep today's extraction; P8 makes linking the default.
- **A failed classification batch refuses the file**, like a failed chunk step (loss guard): the previous
  staging stays, and a re-run redoes only uncached batches.
- **Identifier keys apply in both modes** when a class declares `identifier:`. No packaged schema declares
  one yet, so no existing key changes; the golden test proves it.

---

## File structure

| File | Responsibility |
|---|---|
| `artmind/observations.py` | `normalize_identifier(value)`; `build_observation(identity=...)` already exists; observations keyed this way carry `_key_identity`. |
| `artmind/ingest.py` | `_build_observations`: identifier keys; `extract_kg`: the parts step (linking + part classes). |
| `artmind/retime.py`, `artmind/vocabulary/rekey.py` | Keep a key that carries `_key_identity`. |
| `artmind/parts/__init__.py` | Package docstring only. |
| `artmind/parts/candidates.py` | `Candidate`, `candidates(nodes, body)`, `part_name(node, body)`, `chunk_for(start, chunks)`. Pure. |
| `artmind/parts/classify.py` | `batches(cands, body)`, `prompt(batch, schema, body)`, `check(answer, batch, schema)`; `PARTS_PROMPT_VERSION`. Pure. |
| `artmind/parts/keys.py` | `document_identity(...)`, `part_key(...)`, `member_key(...)`. Pure. |
| `artmind/parts/members.py` | `members(list_obs, nodes, body, observations)` → member observations + `HAS_MEMBER` relationships. Pure. |
| `artmind/schema_validate.py` | Reserved `HAS_MEMBER`; part-class warnings. |
| `test/test_identifier_keys.py`, `test/test_parts_candidates.py`, `test/test_parts_classify.py`, `test/test_parts_keys.py`, `test/test_parts_members.py`, `test/test_parts_extract_kg.py`, `test/_parts.py` | Tests, invented text only. |

Test fixture text (`test/_parts.py`, invented, public):

```python
POLICY = """# Lending Policy

## 1 Purpose
This policy sets the bank's lending limits.

## 2 Approval Limits
2.1 Branch managers may approve loans up to £50,000.
2.2 Loans above £50,000 require approval by the Credit Committee.

Required documents:
- Proof of identity
- Proof of address
- Credit Committee approval

| Tier | Limit | Approver |
|---|---|---|
| A | £10,000 | Officer |
| B | £50,000 | Branch Manager |
"""

PART_SCHEMA = {
    "domain": "lending", "extraction": "linking",
    "entity_types": {
        "PERSON": {"identity": "name", "description": "A person."},
        "ROLE": {"identity": "name", "description": "A job role."},
        "POLICY_PROVISION": {
            "identity": "part", "description": "A rule the policy states.",
            "types": {"approval_threshold": {"family": "authority"}, "obligation": {"family": "obligation"},
                      "purpose": {"family": "descriptive"}},
            "properties": {
                "amount": {"description": "A money amount", "unit": "GBP"},
                "currency": {"description": "Currency", "values": ["GBP", "EUR", "USD"]},
                "control_code": {"description": "The control code as written"},
            },
            "identifier": "control_code",
        },
        "REQUIRED_DOCUMENTS": {"identity": "part", "description": "A list of documents a process requires."},
    },
}
```

---

### Task 1: Identifier keys for every identity kind (§7.2)

**Files:** `artmind/observations.py`, `artmind/ingest.py` (`_build_observations`), `artmind/retime.py`,
`artmind/vocabulary/rekey.py`; test `test/test_identifier_keys.py`.

- [ ] **Step 1: failing tests**

```python
from artmind.observations import normalize_identifier

def test_identifier_values_normalise_case_spaces_and_leading_zeros():
    assert normalize_identifier("CTL-017") == normalize_identifier("ctl 17") == normalize_identifier("CTL17")
    assert normalize_identifier("  TX-000123 ") == normalize_identifier("tx123")
    assert normalize_identifier("") is None and normalize_identifier(None) is None

def test_a_class_identifier_keys_the_observation_whatever_its_identity(...):
    # TRANSACTION identity occasion, identifier transaction_id; an observation with
    # transaction_id "TX-0042" on 2025-03-10 keys as "tx42|TRANSACTION|d" (no date token),
    # carries _key_identity == "tx42"; one without the property keys by name + date as before.

def test_retime_keeps_an_identifier_key(...):   # retime_observations leaves key and id alone
def test_rekey_keeps_an_identifier_key(...):    # a renamed entry updates canonical_name, never the key
def test_open_golden_is_unchanged(...):         # test/data/linking_open_golden.json still matches
```

- [ ] **Step 2: run, see them fail.**
- [ ] **Step 3: implement.** `normalize_identifier`: lowercase, drop spaces, `-`, `_`, `.`, `/`; strip
  leading zeros of each digit run (the rule `document_entity._normalise_reference` uses, generalised to any
  number of letter/digit runs); empty → None. In `_build_observations`, after the class and properties are
  known: `ident = class_identifier(schema, cls)`; when the observation's properties hold a non-empty value
  for it, pass `identity=normalize_identifier(value)` to `build_observation` and set
  `obs["_key_identity"] = <normalised>`; no date or scope token (`aggregate_key(identity=...)` already
  ignores them). `retime.retime_observations` and `rekey.plan_folder`: an observation with `_key_identity`
  keeps its `key` and `id` (rekey still updates `canonical_name` / `_vocabulary_id`).
- [ ] **Step 4: run** `test/test_identifier_keys.py test/test_linking_*.py test/test_retime*.py
  test/test_vocabulary_rekey.py test/test_document_scope_key.py`.
- [ ] **Step 5: commit** `feat(observations): a declared identifier keys its class's entities`.

### Task 2: Part candidates and names (§6.5 items 1, 3)

**Files:** create `artmind/parts/__init__.py`, `artmind/parts/candidates.py`; test
`test/test_parts_candidates.py`.

```python
@dataclass(frozen=True)
class Candidate:
    n: int              # 1-based, document order
    node_id: int        # structure.Node.id
    kind: str           # numbered_section | section | titled_list | titled_item | item | row
    start: int
    end: int
    number: str | None
    title: str | None
    path: str
    name: str           # computed by part_name
```

- `candidates(nodes, body)`: every `numbered_section`, `section`, `titled_list`, `titled_item`, `row`, and
  every `item` **not** inside a titled list (S2: a titled list is one candidate; its items become members,
  Task 5). Tables themselves are not candidates (their rows are). Document order; `n` from 1.
- `part_name(node, body)`: the node's title; else its leading phrase — the text from the node's start up
  to the first sentence end (`. ` / `! ` / `? ` / end of line), list marker and number stripped, at most 12
  words; else, for a row, its first non-empty cell.
- `chunk_for(start, chunks)`: the chunk whose `[char_start, char_end)` holds `start` (chunks from
  `chunks.json`); None when none does.

- [ ] **Step 1: failing tests** on `POLICY`: the candidate kinds and names in order
  (`1 Purpose` section → name "Purpose", number "1"; `2.1` numbered → name "Branch managers may approve
  loans up to £50,000"; the "Required documents" titled list is one candidate and its three items are not;
  the two table rows are candidates named "A" and "B"); a 30-word sentence is cut at 12 words;
  `chunk_for` with two chunks.
- [ ] **Steps 2-4:** run, implement (pure; read spans from `body`, never store text), run.
- [ ] **Step 5: commit** `feat(parts): candidates and names from the structure tree`.

### Task 3: The classification call and its checks (§6.5 item 2)

**Files:** create `artmind/parts/classify.py`; test `test/test_parts_classify.py`.

- `part_classes(schema)`: classes with `class_identity == "part"`, in schema order.
- `batches(cands, body, *, max_candidates=400, max_chars=40_000)`: group by the top-level path label
  (first `PATH_SEP` segment; candidates with no path group alone), then split a group when it passes
  either cap. Each candidate's shown text is `body[start:end]` cut to 600 characters (a titled list:
  its title line plus its first items, also cut at 600).
- `prompt(batch, schema, body, context_block="")`: built from the schema only. Lists the part classes
  with their description, declared types (`class_types`) and their measure (`unit:`) and closed-value
  (`values:`) properties, plus the identifier property; then the numbered candidates
  `P<n> [<kind>] <path>: <text>`. Instructions: answer a JSON list, one object per candidate that is a
  part of one of these classes: `{"p": "P3", "class": "...", "type": "...", "properties": {...}}`; skip
  the rest; never name anything; a property only when the text states it. `PARTS_PROMPT_VERSION = 1`.
- `check(answer, batch, schema) -> (classified, drops)`: `classified` maps candidate `n` →
  `{"class", "type", "properties"}`. Reasons (a `linking.check.Drops`): `malformed` (not a list of
  objects), `no_id` / `bad_link` (missing or unknown `P<n>`), `duplicate_id`, `not_part_class`,
  `undeclared_type` (type dropped, part kept), `undeclared_property` (property dropped),
  `bad_value` (a closed value outside `values:`, or a measure with no digit; property dropped).
  Ids normalise like linking's (`p3`, `P03`, `3`).

- [ ] **Step 1: failing tests:** prompt lists only part classes and only measure/closed/identifier
  properties, names no free-text property; batches split at 2 candidates when `max_candidates=2`; a check
  over an answer exercising every reason; an answer for `P9` outside the batch is `bad_link`.
- [ ] **Steps 2-4, Step 5: commit** `feat(parts): one classification call per section batch, checked`.

### Task 4: Part keys (§7.3, §8.2)

**Files:** create `artmind/parts/keys.py`; test `test/test_parts_keys.py`.

- `document_identity(schema, title, filename, folder)`: the document's own reference when the schema
  declares `document_entity` and `document_entity.references(title, filename)` gives exactly one; else
  `folder` (the document key). Design note above.
- `part_key(cand, *, identifier, doc_identity, folder, version, prior) -> str` (the identity string; the
  observation key is `aggregate_key(identity=...)`):
  1. `identifier` (already normalised) when given;
  2. a numbered section: `<doc_identity>#<number>`, unless `prior` (number → normalised title, from the
     previous staging of this document) holds the number with a different title, then
     `<doc_identity>#<number>@<version>`;
  3. otherwise `<folder>@<version>#<path>` with the path's labels joined by `/` (rows as `row:<k>`,
     items as `item:<k>`, k = 1-based position under the parent).
- `member_key(list_key, k)` → `<list_key>/item:<k>`.
- `prior_titles(observations)`: number → normalised title, from part observations with `_part_number`.

- [ ] **Step 1: failing tests:** numbered key; the same number and title in version 2 keeps the key;
  a changed title gains `@2`; an identifier wins over a number; a row's path key; title normalisation
  ignores case, spaces and trailing punctuation.
- [ ] **Steps 2-5:** commit `feat(parts): part keys by identifier, number and title, or path`.

### Task 5: Titled-list members (§6.5 item 5)

**Files:** create `artmind/parts/members.py`; test `test/test_parts_members.py`.

`members(list_obs, list_cand, nodes, body, observations, *, folder, version) -> (member_obs, rels)`:
for each `item` node whose parent is the titled list, in order, k from 1:
- when the item's whole text (list marker stripped, trailing punctuation dropped, compared with
  `vocabulary.forms.normalise`) equals the `name` or an alias of a linked observation (`_vocabulary_id`
  set) **in the same chunk**, the member relationship points at that observation;
- else a member observation of the list's class, no type, name = the item text (≤ 12 words), key
  `member_key(list key, k)`, `_part_kind: item`, span and `_member_of` = the list's key.

Each member gives one relationship `{relation: "HAS_MEMBER", source_observation_id: <list obs id>,
target_observation_id: <member obs id>, chunk_id, _derivation: "stated"}`, shaped like linking's staged
relationships (read an existing staged relationship in `test/test_linking_extract_kg.py` output for the
other keys). Only a classified list gets members.

- [ ] **Step 1: failing tests:** three member nodes for "Required documents"; with a linked ROLE
  observation "Credit Committee" in the same chunk, item 3 links to it (two member nodes + one link).
- [ ] **Steps 2-5:** commit `feat(parts): titled lists link their members`.

### Task 6: Wire parts into `extract_kg`

**Files:** `artmind/ingest.py`; test `test/test_parts_extract_kg.py` (use the `run_extract` fixture of
`test/test_linking_extract_kg.py`; stub `_llm_extract` by prompt: the parts prompt is recognisable by its
`P<n> [` lines).

After `_build_observations` and the relationship id mapping, when `linking` and `part_classes(schema)`:
1. `nodes = structure.parse(current_body)` (reuse the tree staged as `structure.json`; parse once);
   `cands = candidates(nodes, current_body)`.
2. For each batch: cache file `chunk_data_dir / "parts" / f"{sha}.json"`, sha over the prompt text +
   model + `PARTS_PROMPT_VERSION` (inside the chunk cache dir, so `_reset_extraction_cache` sets it aside
   on `--reextract`; check that and say so). Uncached: `_llm_extract(prompt, ...)` the way the document
   call does; a failed or unparsable batch → `file_result["kg_error"]`, restore the stash, return None
   (the loss guard; previous staging kept). Debug answers go where the other linking answers go.
3. `check` each batch; drops into `document_drops`, `_write_drops` again when any.
4. For each classified candidate: `build_observation` with `identity=part_key(...)`, `kind` from the
   schema, chunk from `chunk_for`, the document's dates (parts are document-dated, like any observation
   without its own date), properties as checked; extra keys `_key_identity`, `_part_kind`, `_part_number`,
   `_part_path`, `_span_start`, `_span_end`, `type` when given. `prior` from the folder's current
   `observations.json` before it is overwritten.
5. Members (Task 5); append observations and relationships to what is staged.
6. `file_result["parts"] = {"candidates": n, "classified": k, "members": m}` (counts only).

- [ ] **Step 1: failing tests:**
  - classification answers classify `2.1`, `2.2`, the list and row B: staged observations carry the keys,
    names, types, `amount`, spans; `structure.json` unchanged;
  - a linking schema with no part class makes no parts call and stages exactly as before;
  - open mode with part classes makes no parts call (golden test still passes);
  - a failed batch refuses the file and keeps the previous staging;
  - a re-run with the cache makes no parts call; `--reextract` sets the cache aside;
  - re-extraction after the title of `2.1` changes in a new version: key gains `@<version>`;
  - `file_result["parts"]` counts.
- [ ] **Steps 2-4:** run `test/test_parts_*.py test/test_linking_*.py`, then the full suite once.
- [ ] **Step 5: commit** `feat(parts): extract_kg classifies and stages parts`.

### Task 7: Commit and projection of parts and `HAS_MEMBER`

**Files:** `artmind/ingest.py` (commit), `artmind/projection.py` if needed; test
`test/test_parts_projection.py`.

Check, then make true, with tests on the Cypher and params sent: part observations commit and project
like any observation (key from `_key_identity`; `_part_*` and `_span_*` reach the `:Entity` as system
keys, not merged domain properties — add them to the system-key list the way `_derivation` was);
`HAS_MEMBER` staged relationships commit through the observation-id endpoints and project as
`RELATES_TO {relation: "HAS_MEMBER"}` (or however declared relationships project today; say which);
a document's re-commit retires parts whose keys left (supersession closes version-scoped parts through
the existing machinery: one test on `_retract_prior_version` params).

- [ ] **Steps 1-5:** commit `feat(parts): parts and members reach the graph`.

### Task 8: Validation

**Files:** `artmind/schema_validate.py`; test `test/test_schema_validate_parts.py`.

- A schema declaring a relationship named `HAS_MEMBER` (any spelling `_rel_type_name` maps to it):
  ERROR, reserved.
- A part class declaring a property with neither `unit:` nor `values:` that is not its identifier: WARN
  ("part text is read from the document; free-text properties are not filled").
- A part class in a schema whose `extraction_mode` is `open`: WARN "parts are extracted only with
  `extraction: linking`" — replaces P1's "keyed by name until P5" warning (find it in
  `contract_warnings` and remove it).
- `identifier:` on a part class must name a declared property (P1 checks every class; confirm).

- [ ] **Steps 1-5:** run `test/test_schema_validate*.py test/test_shipped_schemas*.py`; commit
  `feat(schema): part-class checks`.

### Task 9: Docs and full suite

- CLAUDE.md: a row for `artmind/parts/` (what Tasks 2-7 built, the cache path, the loss guard, counts in
  `file_result["parts"]`), the identifier-key rule in the `artmind/observations`-related text, the
  linking row's pointer to parts.
- `artmind/skills/artmind-create-schema/`: how to declare a part class (types with families, measure
  and closed properties, `identifier:`, no free-text properties).
- Roadmap: P5a built; a "Carried forward from P5a" list; the P5b scope above.
- Full suite once; commit `docs(parts): parts extraction`.

---

## Self-review notes

- Spec §6.5 items 1-5 → Tasks 2, 3, 5, 6; item 6 → P5b. §7.2 → Task 1. §7.3 → Task 4. §8.2 → Tasks 4, 7.
- Every pure module is tested without Neo4j or an LLM; `extract_kg` tests stub `_llm_extract`.
- Names used across tasks: `Candidate`, `candidates`, `part_name`, `chunk_for`, `part_classes`, `batches`,
  `prompt`, `check`, `PARTS_PROMPT_VERSION`, `document_identity`, `part_key`, `member_key`,
  `prior_titles`, `members`, `normalize_identifier`, `_key_identity`, `_part_kind`, `_part_number`,
  `_part_path`, `_span_start`, `_span_end`, `_member_of`.
- Risk: `structure.parse` spans are offsets into `current_body`; chunk `char_start` / `char_end` must be
  offsets into the same text (P2 relied on this for passages; Task 2's `chunk_for` test should use real
  chunk dicts from `_split_markdown` on `POLICY`).

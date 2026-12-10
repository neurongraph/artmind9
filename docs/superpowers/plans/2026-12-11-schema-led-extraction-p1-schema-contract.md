# Schema-led extraction P1: schema contract — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Teach artmind's schema layer the declarations the schema-led extraction design needs (identity kind `part`, type families, relationship roles, identifier property, property `unit:`/`values:`, class `admit:`, schema `citations:`), with validation, while every existing schema stays valid and every existing reader keeps working.

**Architecture:** All new declarations get one reader each in `artmind/schema_validate.py` (the module that already owns `class_identity` and `class_types`). Readers that parse `relates_to` or `types:` by hand are switched to those readers so the new map/dict forms cannot break them. A single gate, `identity_tools_apply`, replaces the three deny-list identity skips. New rules on old schemas are WARNs, never errors, so P8's schema rework can land later.

**Tech Stack:** Python 3.14, PyYAML, pytest (`uv run --group dev pytest`), Click CLI.

Spec: `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §7.1, §7.2, §7.5, §11.1, §11.2, §11.5. Roadmap: `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md`.

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `artmind/schema_validate.py` | modify | new constants `ROLES`, `ADMIT_VALUES`; `IDENTITIES` gains `part`; new readers `identity_tools_apply`, `classes_without_identity_tools`, `type_family`, `relationship_entries`, `relationship_role`, `class_identifier`, `class_admit`, `citation_words`; `class_types` reads the map form; `_types_errors`, `_property_decl_errors`, `validate_schema` check the new keys; new `contract_warnings`; `warn_all` includes it |
| `artmind/prompt_builder.py` | modify | `relationship_pairs` returns names via `relationship_entries` |
| `artmind/table2graph.py` | modify | `_declared_rel_types` via `relationship_entries` |
| `artmind/insights/profile.py` | modify | `declared_triples` via `relationship_entries` |
| `artmind/property_audit.py` | modify | `_type_rows` reads `class_types` for a closed `types:` (list or map) |
| `artmind/identity.py` | modify | twin gate uses `classes_without_identity_tools` |
| `artmind/conflicts.py` | modify | excluded classes = categories + parts |
| `artmind/sameas.py` | modify | `identity_refusal` refuses parts |
| `artmind/cli.py` | modify | `domains validate --domain` adds `contract_warnings` |
| `artmind/domains/meta.yaml` | modify | `identities.part` prose |
| `test/test_schema_contract.py` | create | every new reader and check |
| `test/test_identity_gates.py` | modify | parts skipped by twins, conflicts, same-as |
| `CLAUDE.md` | modify | one row: the P1 schema contract |

---

### Task 1: `identity: part` and the identity-tools gate

**Files:**
- Modify: `artmind/schema_validate.py:448-472` (the `IDENTITIES` block)
- Modify: `artmind/domains/meta.yaml:37-47`
- Test: `test/test_schema_contract.py` (create)

- [ ] **Step 1: Write the failing tests**

Create `test/test_schema_contract.py`:

```python
"""The schema contract for schema-led extraction (plan P1; spec 2026-12-10 §7, §11)."""
import pytest

from artmind import schema_validate as sv

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def _schema(**classes):
    return {"name": "s", "entity_types": classes}


# ── Task 1: identity part ────────────────────────────────────────────────────

def test_part_is_a_valid_identity():
    schema = _schema(PROVISION={"kind": "recurrent", "identity": "part", "types": ["rule"]})
    assert sv.validate_schema(schema, META) == []
    assert sv.class_identity(schema, "PROVISION") == "part"


def test_identity_tools_apply_to_every_kind_but_part():
    schema = _schema(
        PERSON={"kind": "recurrent"},
        EVENT={"kind": "occurrent"},
        EMOTION={"kind": "recurrent", "identity": "category"},
        PROVISION={"kind": "recurrent", "identity": "part", "types": ["rule"]},
    )
    assert sv.identity_tools_apply(schema, "PERSON")
    assert sv.identity_tools_apply(schema, "EVENT")
    assert sv.identity_tools_apply(schema, "EMOTION")
    assert not sv.identity_tools_apply(schema, "PROVISION")
    assert sv.classes_without_identity_tools(schema) == {"PROVISION"}


def test_meta_describes_every_identity():
    meta = sv.load_meta()
    assert set(meta["identities"]) == set(sv.IDENTITIES)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --group dev pytest test/test_schema_contract.py -v`
Expected: FAIL — `identity='part' is not one of ['name', 'occasion', 'category']` and `AttributeError: ... has no attribute 'identity_tools_apply'`.

- [ ] **Step 3: Implement**

In `artmind/schema_validate.py`, replace the `IDENTITIES` comment and tuple:

```python
#: What a class's `identity:` may say (spec 2026-11-15 §5.3; spec 2026-12-10 §7.1): same name is
#: one entity (`name`), one entity per day (`occasion`), one shared label (`category`), or a piece
#: of a document found by its structure (`part`), keyed by its stated number or its place.
IDENTITIES = ("name", "occasion", "category", "part")
```

After `classes_with_identity`, add:

```python
def identity_tools_apply(schema: dict, entity_class: str) -> bool:
    """Whether same-as review, twins, conflict pairing, the vocabulary proposal and the insights
    identity detectors consider `entity_class` (spec 2026-12-10 §7.1). Every kind but `part`:
    a part's identity is its place in a document, never a judgement."""
    return class_identity(schema, entity_class) != "part"


def classes_without_identity_tools(schema: dict) -> set[str]:
    """The schema's declared classes `identity_tools_apply` leaves out."""
    return classes_with_identity(schema, "part")
```

In `artmind/domains/meta.yaml`, under `identities:`, after the `category:` entry add:

```yaml
  part: >
    A piece of a document found by its structure -- a numbered section, a titled
    list, a row, a step. Keyed by its stated number, else its place in its
    document version. The model classifies it but never names it; same-as review,
    twins, conflicts and the vocabulary skip it.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --group dev pytest test/test_schema_contract.py test/test_class_identity.py -v`
Expected: PASS (all).

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py artmind/domains/meta.yaml test/test_schema_contract.py
git commit -m "feat(schema): identity kind part and the identity-tools gate"
```

---

### Task 2: Identity tools skip parts

**Files:**
- Modify: `artmind/identity.py:55-63`
- Modify: `artmind/conflicts.py:66-73` and the Cypher's `$categories` comment
- Modify: `artmind/sameas.py:85-102` (`identity_refusal`)
- Test: `test/test_identity_gates.py`

`canonicalize.named_classes`, `refine_graph` (line ~301) and `insights/detectors/same_as.py` already keep only `name` / `occasion` / `category`, so a part is excluded there; Step 1 pins that with tests.

- [ ] **Step 1: Write the failing tests**

Append to `test/test_identity_gates.py`:

```python
# ── identity: part (spec 2026-12-10 §7.1) ────────────────────────────────────

PART_SCHEMA = {"entity_types": {
    "PERSON": {"kind": "recurrent"},
    "PROVISION": {"kind": "recurrent", "identity": "part", "types": ["rule"]},
}}


def test_twins_skip_part_classes():
    from artmind.identity import twin_groups
    rows = [
        {"entity": {"_id": "a", "name": "Escalation", "entity_class": "PROVISION"}},
        {"entity": {"_id": "b", "name": "Escalation", "entity_class": "PROVISION"}},
    ]
    assert twin_groups(rows, schema=PART_SCHEMA) == []


def test_sameas_refuses_parts():
    from artmind.sameas import identity_refusal
    refusal = identity_refusal(("Escalation", "PROVISION", "d"), [("Escalation", "PROVISION", "d")],
                               schema_for=lambda d: PART_SCHEMA)
    assert refusal == "identity:part (PROVISION)"


def test_vocabulary_classes_exclude_parts():
    from artmind.canonicalize import named_classes
    assert named_classes(PART_SCHEMA) == {"PERSON"}
```

Before writing these, open `test/test_identity_gates.py` and `artmind/identity.py` to confirm `twin_groups`'s exact signature and the row shape it reads (the code at `identity.py:55-75` reads `row["entity"]` with `_id`, `name`, `entity_class`); adjust the call only if the signature differs.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_identity_gates.py -k "part" -v`
Expected: `test_twins_skip_part_classes` FAILS (one twin group returned), `test_sameas_refuses_parts` FAILS (returns `None`), `test_vocabulary_classes_exclude_parts` PASSES already.

- [ ] **Step 3: Implement**

`artmind/identity.py`, inside the `if schema is not None:` block, replace:

```python
        from artmind.schema_validate import classes_with_identity

        gated = classes_with_identity(schema, "occasion", "category")
```

with:

```python
        from artmind.schema_validate import classes_with_identity, classes_without_identity_tools

        gated = classes_with_identity(schema, "occasion", "category") | classes_without_identity_tools(schema)
```

`artmind/sameas.py`, in `identity_refusal`, after `ident = class_identity(schemas[domain], cls)` add the part refusal before the category one:

```python
        if ident == "part":
            return f"identity:part ({cls})"
```

`artmind/conflicts.py`, replace:

```python
    from artmind.schema_validate import classes_with_identity

    schemas = {d: sameas._schema_for(d) for d in domains}
    categories = {d: sorted(classes_with_identity(schemas[d], "category")) for d in domains}
```

with:

```python
    from artmind.schema_validate import classes_with_identity, classes_without_identity_tools

    schemas = {d: sameas._schema_for(d) for d in domains}
    # Never paired: categories (shared labels) and parts (keyed by place, spec 2026-12-10 §7.1).
    categories = {d: sorted(classes_with_identity(schemas[d], "category")
                            | classes_without_identity_tools(schemas[d])) for d in domains}
```

and update the comment above it to say "a `category` or `part` class is never a candidate".

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_identity_gates.py test/test_conflicts.py test/test_sameas.py test/test_identity.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/identity.py artmind/sameas.py artmind/conflicts.py test/test_identity_gates.py
git commit -m "feat(identity): twins, same-as and conflict pairing skip part classes"
```

---

### Task 3: `types:` as a map with families

A class may write `types:` as a list (today) or as a map whose values carry a `family`:

```yaml
types:
  approval_threshold: {family: authority}
  operational_limit: {family: limit}
  reminder: {}
```

**Files:**
- Modify: `artmind/schema_validate.py:390-418` (`class_types`, `_types_errors`)
- Modify: `artmind/property_audit.py:207-213` (`_type_rows`)
- Test: `test/test_schema_contract.py`

- [ ] **Step 1: Write the failing tests**

Append to `test/test_schema_contract.py`:

```python
# ── Task 3: types with families ──────────────────────────────────────────────

MAP_TYPES = {"kind": "recurrent", "identity": "part",
             "types": {"approval_threshold": {"family": "authority"},
                       "operational_limit": {"family": "limit"},
                       "reminder": {}}}


def test_class_types_reads_the_map_form():
    assert sv.class_types(MAP_TYPES) == ["approval_threshold", "operational_limit", "reminder"]


def test_class_types_still_reads_lists():
    assert sv.class_types({"types": ["a", "b"]}) == ["a", "b"]
    assert sv.class_types({"type_examples": ["x"]}) == ["x"]


def test_type_family():
    assert sv.type_family(MAP_TYPES, "Approval Threshold") == "authority"
    assert sv.type_family(MAP_TYPES, "reminder") is None
    assert sv.type_family(MAP_TYPES, "unknown") is None
    assert sv.type_family({"types": ["a"]}, "a") is None


def test_map_types_validate():
    assert sv.validate_schema(_schema(P=MAP_TYPES), META) == []


@pytest.mark.parametrize("types, fragment", [
    ({}, "non-empty"),
    ({"a": "authority"}, "map of {family: NAME}"),
    ({"a": {"family": ""}}, "family"),
    ({"a": {"colour": "red"}}, "unknown key"),
])
def test_bad_map_types_are_errors(types, fragment):
    errors = sv.validate_schema(_schema(P={"kind": "recurrent", "types": types}), META)
    assert any(fragment in e for e in errors), errors
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_schema_contract.py -k "types or family" -v`
Expected: FAIL (`class_types` returns `[]` for a dict; `type_family` missing; map form rejected as "must be a non-empty list").

- [ ] **Step 3: Implement**

Replace `class_types` and `_types_errors` in `artmind/schema_validate.py`:

```python
#: Keys a `types:` map entry may carry (spec 2026-12-10 §7.5).
TYPE_ENTRY_KEYS = ("family",)


def class_types(decl: dict | None) -> list[str]:
    """The class's declared `type` values (spec 2026-11-15 §5.3, 2026-12-10 §7.5): the closed
    `types:` (a list, or a map of type -> {family}), else the illustrative `type_examples:`.
    The one reader; empty when neither is declared."""
    decl = decl if isinstance(decl, dict) else {}
    types = decl.get("types")
    if isinstance(types, dict) and types:
        return [str(t) for t in types]
    for key in ("types", "type_examples"):
        value = decl.get(key)
        if isinstance(value, list) and value:
            return [str(v) for v in value]
    return []


def type_family(decl: dict | None, value) -> str | None:
    """The family a declared type names (spec 2026-12-10 §7.5), matched by `type_key`; None
    when the type is undeclared, declared in a list, or declares no family."""
    types = (decl or {}).get("types") if isinstance(decl, dict) else None
    if not isinstance(types, dict):
        return None
    wanted = type_key(value)
    for name, entry in types.items():
        if type_key(name) == wanted and isinstance(entry, dict):
            family = entry.get("family")
            return str(family) if family else None
    return None


def _types_errors(decl: dict, where: str) -> list[str]:
    """`types:` is a closed list, or a map of type -> {family: NAME}; non-empty, and not
    beside `type_examples:`."""
    errors = []
    if "types" in decl:
        value = decl["types"]
        if isinstance(value, dict):
            if not value:
                errors.append(f"{where}.types: must be a non-empty list or map of type names")
            for name, entry in value.items():
                if entry is None:
                    continue
                if not isinstance(entry, dict):
                    errors.append(f"{where}.types.{name}: must be a map of {{family: NAME}}, not {entry!r}")
                    continue
                for key in entry:
                    if key not in TYPE_ENTRY_KEYS:
                        errors.append(f"{where}.types.{name}: unknown key {key!r}; expected one of {list(TYPE_ENTRY_KEYS)}")
                if "family" in entry and not (isinstance(entry["family"], str) and entry["family"].strip()):
                    errors.append(f"{where}.types.{name}.family: must be a non-empty name")
        elif not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
            errors.append(f"{where}.types: must be a non-empty list of type names, e.g. [device, food]")
        if "type_examples" in decl:
            errors.append(f"{where}: declares both `types` and `type_examples`; keep `types` (the closed list)")
    return errors
```

In `artmind/property_audit.py` `_type_rows`, replace the two lines building `listed`:

```python
        listed = {type_key(t) for t in class_types(decl)} if isinstance(decl, dict) and decl.get("types") else set()
```

and add `class_types` to that module's import from `artmind.schema_validate` (it already imports `type_key`; check with `grep -n "from artmind.schema_validate" artmind/property_audit.py`).

`prompt_builder._render_class_block` needs no change: it calls `class_types` and tests `decl.get("types")` for truthiness, which holds for a non-empty map.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_schema_contract.py test/test_prompt_builder.py test/test_property_audit.py test/test_class_identity.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py artmind/property_audit.py test/test_schema_contract.py
git commit -m "feat(schema): types may be a map naming each type's family"
```

---

### Task 4: `relates_to` entries with roles

A `relates_to` list entry may be a string (today, optionally with an inline `(properties: ...)` hint) or a map `{name: REL, role: who|where|about|why}`.

**Files:**
- Modify: `artmind/schema_validate.py` (new `ROLES`, `relationship_entries`, `relationship_role`; `_rel_type_name`; `validate_schema` relates_to loop)
- Modify: `artmind/prompt_builder.py:261-280` (`relationship_pairs`)
- Modify: `artmind/table2graph.py:664-672` (`_declared_rel_types`)
- Modify: `artmind/insights/profile.py:120-131` (`declared_triples`)
- Test: `test/test_schema_contract.py`

- [ ] **Step 1: Write the failing tests**

Append to `test/test_schema_contract.py`:

```python
# ── Task 4: relationship roles ───────────────────────────────────────────────

ROLE_SCHEMA = _schema(
    PERSON={"kind": "recurrent", "relates_to": {
        "EVENT": [{"name": "PARTICIPATES_IN", "role": "who"}, "KNOWS_ABOUT (properties: since)"],
        "PERSON": ["REPORTS_TO"],
    }},
    EVENT={"kind": "occurrent", "relates_to": {"LOCATION": [{"name": "OCCURS_AT", "role": "where"}]}},
    LOCATION={"kind": "recurrent"},
)


def test_relationship_entries_read_both_forms():
    entries = sv.relationship_entries(ROLE_SCHEMA["entity_types"]["PERSON"]["relates_to"]["EVENT"])
    assert [(e.name, e.role) for e in entries] == [("PARTICIPATES_IN", "who"), ("KNOWS_ABOUT", None)]


def test_relationship_role():
    assert sv.relationship_role(ROLE_SCHEMA, "PERSON", "EVENT", "PARTICIPATES_IN") == "who"
    assert sv.relationship_role(ROLE_SCHEMA, "EVENT", "PERSON", "participates_in") == "who"  # either side
    assert sv.relationship_role(ROLE_SCHEMA, "PERSON", "PERSON", "REPORTS_TO") is None
    assert sv.relationship_role(ROLE_SCHEMA, "PERSON", "EVENT", "UNKNOWN") is None


def test_role_schema_validates():
    assert sv.validate_schema(ROLE_SCHEMA, META) == []


@pytest.mark.parametrize("entry, fragment", [
    ({"name": "X", "role": "when"}, "role"),
    ({"role": "who"}, "name"),
    ({"name": "X", "colour": "red"}, "unknown key"),
    (42, "string or a map"),
])
def test_bad_relationship_entries_are_errors(entry, fragment):
    schema = _schema(A={"kind": "recurrent", "relates_to": {"B": [entry]}}, B={"kind": "recurrent"})
    assert any(fragment in e for e in sv.validate_schema(schema, META))


def test_relationship_pairs_lists_names_only():
    from artmind.prompt_builder import relationship_pairs
    pairs = {(a, b): names for a, b, names in relationship_pairs(ROLE_SCHEMA["entity_types"])}
    assert pairs[("PERSON", "EVENT")] == ["PARTICIPATES_IN", "KNOWS_ABOUT (properties: since)"]
    assert pairs[("EVENT", "LOCATION")] == ["OCCURS_AT"]


def test_table2graph_and_insights_read_map_entries():
    from artmind.insights.profile import declared_triples
    from artmind.table2graph import _declared_rel_types
    assert _declared_rel_types(ROLE_SCHEMA, "PERSON", "EVENT") == {"PARTICIPATES_IN", "KNOWS_ABOUT"}
    assert ("OCCURS_AT", "EVENT", "LOCATION") in declared_triples(ROLE_SCHEMA)


def test_reserved_name_in_a_map_entry_warns():
    schema = _schema(A={"kind": "recurrent", "relates_to": {"B": [{"name": "SUPERSEDES", "role": "about"}]}},
                     B={"kind": "recurrent"})
    assert sv.reserved_relationship_warnings(schema, "s")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_schema_contract.py -k "relationship or role or table2graph or reserved" -v`
Expected: FAIL (`relationship_entries` missing; `relationship_pairs` returns the dict entry itself).

- [ ] **Step 3: Implement**

In `artmind/schema_validate.py`, near `_rel_type_name`, add:

```python
from typing import NamedTuple

#: The closed list of roles an occasion relationship plays (spec 2026-12-10 §7.4, decision B1).
ROLES = ("who", "where", "about", "why")
#: Keys a `relates_to` map entry may carry.
REL_ENTRY_KEYS = ("name", "role")


class RelEntry(NamedTuple):
    name: str          # upper-cased relationship name, inline hint stripped
    role: str | None   # one of ROLES, or None
    text: str          # the entry as the prompt shows it (a string entry verbatim, else the name)


def relationship_entries(entries) -> list[RelEntry]:
    """The one reader of a `relates_to` target's list (spec 2026-12-10 §11.2): each entry a
    string (`'REL'`, `'REL (properties: ...)'`) or a map `{name: REL, role: ROLE}`. Malformed
    entries are skipped here; `validate_schema` reports them."""
    out: list[RelEntry] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            name = _rel_type_name(entry.get("name") or "")
            if name:
                role = entry.get("role")
                out.append(RelEntry(name, role if role in ROLES else None, name))
        elif isinstance(entry, str) and _rel_type_name(entry):
            out.append(RelEntry(_rel_type_name(entry), None, entry.strip()))
    return out


def relationship_role(schema: dict, class_a: str, class_b: str, name: str) -> str | None:
    """The role the schema declares for relationship `name` between `class_a` and `class_b`,
    declared on either side (relates_to is one-sided); None when undeclared or role-less."""
    types = schema.get("entity_types") if isinstance(schema, dict) else None
    types = types if isinstance(types, dict) else {}
    wanted = _rel_type_name(name)
    for src, dst in ((class_a, class_b), (class_b, class_a)):
        decl = types.get(src)
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        for entry in relationship_entries((targets or {}).get(dst) if isinstance(targets, dict) else None):
            if entry.name == wanted and entry.role:
                return entry.role
    return None


def _relates_to_errors(decl: dict, where: str) -> list[str]:
    errors = []
    targets = decl.get("relates_to")
    if not isinstance(targets, dict):
        return errors
    for target, entries in targets.items():
        for entry in entries if isinstance(entries, list) else []:
            at = f"{where}.relates_to.{target}"
            if isinstance(entry, str):
                continue
            if not isinstance(entry, dict):
                errors.append(f"{at}: {entry!r} must be a string or a map {{name: REL, role: ROLE}}")
                continue
            for key in entry:
                if key not in REL_ENTRY_KEYS:
                    errors.append(f"{at}: unknown key {key!r}; expected one of {list(REL_ENTRY_KEYS)}")
            if not _rel_type_name(entry.get("name") or ""):
                errors.append(f"{at}: a map entry needs a `name`")
            if "role" in entry and entry["role"] not in ROLES:
                errors.append(f"{at}: role={entry['role']!r} is not one of {list(ROLES)}")
    return errors
```

Move the `from typing import NamedTuple` import to the module's import block. Change `_rel_type_name` so a map entry gives its name:

```python
def _rel_type_name(entry) -> str:
    """The rel_type a `relates_to` entry names, as the write path sees it: a map entry's `name`,
    else the string's leading word (an inline `(properties: ...)` hint is not part of the name),
    sanitized and upper-cased."""
    if isinstance(entry, dict):
        entry = entry.get("name") or ""
    match = re.match(r"\s*([A-Za-z0-9_]+)", str(entry))
    return match.group(1).upper() if match else ""
```

In `validate_schema`'s per-class loop, after `errors.extend(_types_errors(decl, where))`, add:

```python
        errors.extend(_relates_to_errors(decl, where))
```

In `reserved_relationship_warnings`, the inner loop already calls `_rel_type_name(entry)`; change the message's `{str(entry).strip()!r}` to `{name!r}` so a map entry prints its name.

`artmind/prompt_builder.py` `relationship_pairs`: map each list through the reader so prompts get the strings they showed before (a map entry shows its bare name):

```python
def relationship_pairs(entity_types: dict) -> list[tuple[str, str, list[str]]]:
    """Flatten every class's relates_to into (a, b, [rel_type, ...]) rows.

    Declared from one side only by convention; a defensive dedupe collapses
    the rare case where both sides of a pair declare it (e.g. a harmonized
    child schema pulling in both parent classes independently), merging their
    rel_type lists rather than emitting the pair twice. Entries are read by
    `schema_validate.relationship_entries`: a string entry verbatim, a map entry by name.
    """
    from artmind.schema_validate import relationship_entries

    seen: dict[frozenset, tuple[str, str, list[str]]] = {}
    for cls, decl in entity_types.items():
        for target, rel_types in (decl.get("relates_to") or {}).items():
            texts = [e.text for e in relationship_entries(rel_types)]
            key = frozenset((cls, target))
            if key in seen:
                a, b, existing = seen[key]
                merged = existing + [t for t in texts if t not in existing]
                seen[key] = (a, b, merged)
            else:
                seen[key] = (cls, target, texts)
    return list(seen.values())
```

`artmind/table2graph.py` `_declared_rel_types`:

```python
def _declared_rel_types(schema: dict, class_a: str, class_b: str) -> set[str]:
    """rel_types either class declares for the pair (relates_to is one-sided)."""
    from artmind.schema_validate import relationship_entries

    types = schema.get("entity_types") or {}
    declared: set[str] = set()
    for src, dst in ((class_a, class_b), (class_b, class_a)):
        declared |= {e.name for e in relationship_entries(((types.get(src) or {}).get("relates_to") or {}).get(dst))}
    return declared
```

Note: the old code kept the entry's original case (`str(entry).split("(")[0].strip()`); the reader upper-cases. Before committing, run `grep -n "_declared_rel_types" artmind/table2graph.py` and check each caller compares against upper-cased `rel_type` (mapping `rel_type` values are upper-case in `references/table_mapping.md`); if a caller compares raw mapping text, upper-case that side too.

`artmind/insights/profile.py` `declared_triples`:

```python
def declared_triples(schema: dict) -> set[tuple[str, str, str]]:
    """{(REL_TYPE, SRC, DST)} from every class's `relates_to` (string or map entries)."""
    from artmind.schema_validate import relationship_entries

    out: set[tuple[str, str, str]] = set()
    for src, decl in (schema.get("entity_types") or {}).items():
        for dst, verbs in ((decl or {}).get("relates_to") or {}).items():
            for entry in relationship_entries(verbs):
                out.add((re.sub(r"[^A-Za-z0-9_]", "_", entry.name).upper(), src, dst))
    return out
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_schema_contract.py test/test_prompt_builder.py test/test_table2graph.py test/test_schema_validate.py -v && uv run --group dev pytest test/ -q -k "insights or profile"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py artmind/prompt_builder.py artmind/table2graph.py artmind/insights/profile.py test/test_schema_contract.py
git commit -m "feat(schema): relates_to entries may declare a role (who/where/about/why)"
```

---

### Task 5: `identifier:`, property `unit:` / `values:`, class `admit:`, schema `citations:`

```yaml
citations: [Clause, Section, Schedule, Paragraph, Annex]   # schema level; default English list
entity_types:
  TRANSACTION:
    kind: occurrent
    identifier: transaction_id          # a declared property; its value keys the entity
    properties:
      transaction_id: {description: "The reference as written"}
      amount: {description: "Amount", unit: currency}      # a measure
      channel: {description: "Channel", values: [branch, online, phone]}  # a closed value
  ORGANIZATION:
    kind: recurrent
    admit: always                       # one mention is enough to enter the vocabulary
```

**Files:**
- Modify: `artmind/schema_validate.py` (`ADMIT_VALUES`, `DEFAULT_CITATION_WORDS`, `class_identifier`, `class_admit`, `citation_words`; `_property_decl_errors`; `validate_schema`)
- Test: `test/test_schema_contract.py`

- [ ] **Step 1: Write the failing tests**

```python
# ── Task 5: identifier, unit/values, admit, citations ────────────────────────

ID_SCHEMA = {
    "name": "s",
    "citations": ["Clause", "Article"],
    "entity_types": {
        "TRANSACTION": {"kind": "occurrent", "identifier": "transaction_id", "properties": {
            "transaction_id": {"description": "ref"},
            "amount": {"description": "a", "unit": "currency"},
            "channel": {"description": "c", "values": ["branch", "online"]},
        }},
        "ORGANIZATION": {"kind": "recurrent", "admit": "always"},
    },
}


def test_new_keys_validate():
    assert sv.validate_schema(ID_SCHEMA, META) == []


def test_readers():
    assert sv.class_identifier(ID_SCHEMA, "TRANSACTION") == "transaction_id"
    assert sv.class_identifier(ID_SCHEMA, "ORGANIZATION") is None
    assert sv.class_admit(ID_SCHEMA, "ORGANIZATION") == "always"
    assert sv.class_admit(ID_SCHEMA, "TRANSACTION") == "recurring"
    assert sv.citation_words(ID_SCHEMA) == ["Clause", "Article"]
    assert sv.citation_words({"entity_types": {}}) == list(sv.DEFAULT_CITATION_WORDS)


@pytest.mark.parametrize("patch, fragment", [
    ({"identifier": "nope"}, "identifier"),
    ({"admit": "sometimes"}, "admit"),
    ({"properties": {"x": {"unit": ""}}}, "unit"),
    ({"properties": {"x": {"values": []}}}, "values"),
    ({"properties": {"x": {"values": ["a"], "unit": "kg"}}}, "both"),
])
def test_bad_new_keys_are_errors(patch, fragment):
    decl = {"kind": "occurrent", **patch}
    assert any(fragment in e for e in sv.validate_schema(_schema(X=decl), META))


def test_bad_citations_is_an_error():
    schema = {"name": "s", "citations": "Clause", "entity_types": {}}
    assert any("citations" in e for e in sv.validate_schema(schema, META))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_schema_contract.py -k "new_keys or readers or citations" -v`
Expected: FAIL (`class_identifier` missing; bad keys not reported).

- [ ] **Step 3: Implement**

In `artmind/schema_validate.py` add after the `IDENTITIES` helpers:

```python
#: What a class's `admit:` may say (spec 2026-12-10 §10.2, decision C1): a name enters the domain
#: vocabulary once seen in two documents (`recurring`, the default) or on its first mention (`always`).
ADMIT_VALUES = ("recurring", "always")
#: Words that open a clause citation when a schema declares no `citations:` (spec §8.3, C5).
DEFAULT_CITATION_WORDS = ("Clause", "Section", "Schedule", "Paragraph", "Annex", "Appendix", "Article")


def _class_decl(schema: dict, entity_class: str) -> dict:
    types = schema.get("entity_types") if isinstance(schema, dict) else None
    decl = types.get(entity_class) if isinstance(types, dict) else None
    return decl if isinstance(decl, dict) else {}


def class_identifier(schema: dict, entity_class: str) -> str | None:
    """The property whose value keys the class's entities when present (spec 2026-12-10 §7.2)."""
    value = _class_decl(schema, entity_class).get("identifier")
    return str(value) if isinstance(value, str) and value.strip() else None


def class_admit(schema: dict, entity_class: str) -> str:
    """When a proposed name of this class enters the domain vocabulary (spec §10.2)."""
    value = _class_decl(schema, entity_class).get("admit")
    return value if value in ADMIT_VALUES else "recurring"


def citation_words(schema: dict) -> list[str]:
    """Words that open a clause citation in this domain (spec §8.3)."""
    value = schema.get("citations") if isinstance(schema, dict) else None
    if isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value):
        return [v.strip() for v in value]
    return list(DEFAULT_CITATION_WORDS)
```

In `validate_schema`, after the `preprocess` block and before `entity_types = schema.get("entity_types")`:

```python
    if "citations" in schema:
        value = schema["citations"]
        if not (isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value)):
            errors.append(f"{label}.citations: must be a non-empty list of words, e.g. [Clause, Section]")
```

In the per-class loop, after the identity check:

```python
        identifier = decl.get("identifier")
        if identifier is not None:
            props_map = decl.get("properties") if isinstance(decl.get("properties"), dict) else {}
            if not (isinstance(identifier, str) and identifier in props_map):
                errors.append(f"{where}.identifier: {identifier!r} must name one of the class's declared properties")
        if "admit" in decl and decl["admit"] not in ADMIT_VALUES:
            errors.append(f"{where}.admit: {decl['admit']!r} is not one of {list(ADMIT_VALUES)}")
```

In `_property_decl_errors`, inside the `for prop, pd in props.items()` loop after the `keep_reason` check:

```python
            if "unit" in pd and not (isinstance(pd["unit"], str) and pd["unit"].strip()):
                errors.append(f"{where}.unit: must be a non-empty name, e.g. currency, days, percent")
            if "values" in pd and not (isinstance(pd["values"], list) and pd["values"]
                                       and all(isinstance(v, str) and v.strip() for v in pd["values"])):
                errors.append(f"{where}.values: must be a non-empty list of allowed values")
            if "unit" in pd and "values" in pd:
                errors.append(f"{where}: declares both `unit` and `values`; a property is a measure or a closed value")
```

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_schema_contract.py test/test_schema_validate.py test/test_schema_validate_properties.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py test/test_schema_contract.py
git commit -m "feat(schema): identifier, unit/values, admit and citations declarations"
```

---

### Task 6: Contract warnings in `domains validate`

New rules that shipped schemas do not meet yet are WARNs until P8 rewrites them:

| Warning | When |
|---|---|
| part types | a `part` class without a closed `types:` |
| part free text | a `part` class property that is not a measure (`unit`), a closed value (`values`), temporal, or the identifier |
| occasion roles | a `relates_to` entry between an occasion class and another class with no `role` |
| examples only | an `occasion` or `part` class using `type_examples:` instead of `types:` |
| implicit identity | a class without an explicit `identity:` |

**Files:**
- Modify: `artmind/schema_validate.py` (new `contract_warnings`; `warn_all`)
- Modify: `artmind/cli.py:766-790` (`domains validate --domain`)
- Test: `test/test_schema_contract.py`

- [ ] **Step 1: Write the failing tests**

```python
# ── Task 6: contract warnings ────────────────────────────────────────────────

def test_contract_warnings():
    schema = _schema(
        PROVISION={"kind": "recurrent", "identity": "part", "type_examples": ["rule"],
                   "properties": {"rule_statement": {"description": "free text"},
                                  "amount": {"description": "a", "unit": "currency"}}},
        EVENT={"kind": "occurrent", "identity": "occasion", "types": ["meeting"],
               "relates_to": {"PERSON": ["ATTENDED"]}},
        PERSON={"kind": "recurrent"},
    )
    warnings = " | ".join(sv.contract_warnings(schema, "s"))
    assert "PROVISION: a part class needs a closed `types:`" in warnings
    assert "PROVISION.properties.rule_statement" in warnings
    assert "PROVISION.properties.amount" not in warnings
    assert "EVENT.relates_to.PERSON: ATTENDED declares no role" in warnings
    assert "PROVISION: uses `type_examples`" in warnings
    assert "PERSON: no explicit `identity:`" in warnings


def test_a_fully_declared_schema_has_no_contract_warnings():
    schema = _schema(
        PROVISION={"kind": "recurrent", "identity": "part", "types": {"rule": {"family": "obligation"}},
                   "properties": {"amount": {"description": "a", "unit": "currency"}}},
        EVENT={"kind": "occurrent", "identity": "occasion", "types": ["meeting"],
               "relates_to": {"PERSON": [{"name": "ATTENDED", "role": "who"}]}},
        PERSON={"kind": "recurrent", "identity": "name"},
    )
    assert sv.contract_warnings(schema, "s") == []


def test_shipped_schemas_still_validate():
    from pathlib import Path
    import yaml
    pkg = Path(sv.__file__).parent / "domains" / "schemas"
    meta = sv.load_meta(Path(sv.__file__).parent / "domains" / "meta.yaml")
    for f in sorted(pkg.glob("*_schema.yaml")):
        schema = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        assert sv.validate_schema(schema, meta, f.stem) == [], f.name
```

Before writing `test_shipped_schemas_still_validate`, check `test/test_shipped_schema_identity.py` — if it already validates every packaged schema, drop this test (DRY) and rely on it.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_schema_contract.py -k "contract_warnings" -v`
Expected: FAIL (`contract_warnings` missing).

- [ ] **Step 3: Implement**

In `artmind/schema_validate.py`:

```python
def contract_warnings(schema: dict, schema_name: str = "") -> list[str]:
    """WARNs for the schema-led extraction contract (spec 2026-12-10 §11.5) that a schema not
    yet reworked (plan P8) may break: they become errors only when the rework lands."""
    label = schema_name or schema.get("name", "<unnamed>")
    types = schema.get("entity_types")
    if not isinstance(types, dict):
        return []
    out = []
    for cls, decl in types.items():
        if not isinstance(decl, dict):
            continue
        where = f"{label}.entity_types.{cls}"
        ident = class_identity(schema, cls)
        if "identity" not in decl:
            out.append(f"{where}: no explicit `identity:` (one of {list(IDENTITIES)}); defaulting to {ident}")
        if ident in ("occasion", "part") and "type_examples" in decl and "types" not in decl:
            out.append(f"{where}: uses `type_examples`; an {ident} class needs a closed `types:` list")
        if ident == "part":
            if not decl.get("types"):
                out.append(f"{where}: a part class needs a closed `types:` (the model picks one)")
            props = decl.get("properties") if isinstance(decl.get("properties"), dict) else {}
            identifier = class_identifier(schema, cls)
            for prop, pd in props.items():
                pd = pd if isinstance(pd, dict) else {}
                if prop == identifier or "unit" in pd or "values" in pd or pd.get("temporal"):
                    continue
                out.append(f"{where}.properties.{prop}: a part class keeps measures (`unit:`) and closed "
                           "values (`values:`) only; its text is read from the document")
        targets = decl.get("relates_to") if isinstance(decl.get("relates_to"), dict) else {}
        for target, entries in targets.items():
            touches_occasion = ident == "occasion" or class_identity(schema, target) == "occasion"
            if not touches_occasion:
                continue
            for entry in relationship_entries(entries):
                if entry.role is None:
                    out.append(f"{where}.relates_to.{target}: {entry.name} declares no role "
                               f"(one of {list(ROLES)}); occasion relationships need one")
    return out
```

Note: `class_identity` of an undeclared target class is `occasion`, so a `relates_to` target that is not itself declared counts as an occasion; that matches today's default.

In `warn_all`, add `+ contract_warnings(schema, name)` to the `warnings = (...)` expression.

In `artmind/cli.py` `domains validate`, add `contract_warnings` to the `from artmind.schema_validate import (...)` list and `+ contract_warnings(data, domain)` to the `warnings = {domain: ...}` sum.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_schema_contract.py test/test_schema_validate.py -v`
Expected: PASS.

Then check the CLI by hand on the packaged schemas (warnings only, exit 0):

Run: `cd ~ && ARTMIND_NO_PROXY=1 artmind domains validate --compact 2>&1 | grep -c "WARN"`
Expected: a positive count (shipped schemas predate the contract) and the JSON line ends with `"ok": true` (or the command's existing success field; check `artmind domains validate --help`).

- [ ] **Step 5: Commit**

```bash
git add artmind/schema_validate.py artmind/cli.py test/test_schema_contract.py
git commit -m "feat(schema): contract warnings for parts, roles, closed types and explicit identity"
```

---

### Task 7: Full suite, conventions, docs

**Files:**
- Modify: `CLAUDE.md` (repo-layout table)

- [ ] **Step 1: Run the full suite**

Run: `just dev-test`
Expected: all pass. If `test/test_cli_conventions.py` or plugin-fixture tests fail because `domains validate` JSON gained warnings, regenerate fixtures: `ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py -q` then `just obsidian-plugin-test`.

- [ ] **Step 2: Add the CLAUDE.md row**

In `CLAUDE.md`'s repo-layout table, after the "Schema-bound properties" row, add:

```markdown
| Schema contract (schema-led extraction) | Spec `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §7, §11; plan `docs/superpowers/plans/2026-12-11-schema-led-extraction-p1-schema-contract.md`. `identity:` gains `part` (found by document structure; `schema_validate.identity_tools_apply` keeps parts out of twins, same-as, conflicts and the vocabulary). `types:` may be a map `{type: {family: F}}` (`class_types`, `type_family`). A `relates_to` entry may be `{name: REL, role: who\|where\|about\|why}` (`relationship_entries`, the one reader; `relationship_role`). `identifier:` names the property that keys a class (`class_identifier`); properties take `unit:` (measure) or `values:` (closed); `admit: recurring\|always` (`class_admit`); schema `citations:` (`citation_words`). `contract_warnings` WARNs where a schema predates the contract. |
```

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs(claude): schema contract row"
```

---

## Self-review notes

- Spec coverage: §7.1 (Tasks 1-2), §7.2 declaration (Task 5; keying with it is P5), §7.5 (Task 3), §11.1 per-class rules (Tasks 3, 5, 6), §11.2 roles (Task 4), §11.5 validation (Tasks 3-6). §11.3 / §11.4 (rewriting schemas) are P8; reading roles and families at runtime is P4/P6.
- Backward compatibility: every packaged schema still has zero validation errors (Task 6 test or `test_shipped_schema_identity.py`); string `relates_to` entries and list `types:` behave as before.

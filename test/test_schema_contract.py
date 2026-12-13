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
    ({"name": "X", "role": "when"}, "is not one of"),
    ({"role": "who"}, "needs a `name`"),
    ({"name": 5}, "needs a `name`"),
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


# ── Task 4 follow-up: names sanitised as ingestion stores them ───────────────

@pytest.mark.parametrize("entry", [{"name": "works-with"}, "works-with (properties: x)", "works-with"])
def test_relationship_names_are_sanitised_like_ingestion(entry):
    assert [e.name for e in sv.relationship_entries([entry])] == ["WORKS_WITH"]


def test_hyphenated_declarations_reach_table2graph_and_insights():
    from artmind.insights.profile import declared_triples
    from artmind.table2graph import _declared_rel_types
    schema = _schema(A={"kind": "recurrent", "relates_to": {"B": [{"name": "works-with", "role": "who"}]}},
                     B={"kind": "recurrent"})
    assert _declared_rel_types(schema, "A", "B") == {"WORKS_WITH"}
    assert ("WORKS_WITH", "A", "B") in declared_triples(schema)


def test_reserved_match_is_on_the_sanitised_name():
    def warns(name):
        schema = _schema(A={"kind": "recurrent", "relates_to": {"B": [name]}}, B={"kind": "recurrent"})
        return sv.reserved_relationship_warnings(schema, "s")
    assert warns("relates-to")
    assert not warns("supersedes-x")
    assert "'relates-to'" in warns("relates-to")[0]


def test_relationship_role_ignores_declared_case():
    schema = _schema(A={"kind": "occurrent", "relates_to": {"B": [{"name": "occurs_at", "role": "where"}]}},
                     B={"kind": "recurrent"})
    assert sv.relationship_role(schema, "B", "A", "OCCURS_AT") == "where"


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
    ({"identifier": None}, "identifier"),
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


def test_citation_amend_phrases_reader_and_validation():
    assert sv.citation_amend_phrases({"entity_types": {}}) == list(sv.DEFAULT_CITATION_AMEND_PHRASES)
    assert sv.citation_amend_phrases({"citation_amend_phrases": [" is varied "]}) == ["is varied"]
    assert sv.citation_amend_phrases({"citation_amend_phrases": "is varied"}) == list(
        sv.DEFAULT_CITATION_AMEND_PHRASES)
    good = {"name": "s", "citation_amend_phrases": ["is varied"], "entity_types": {}}
    assert not any("citation_amend_phrases" in e for e in sv.validate_schema(good, META))
    for bad in ("is varied", [], [1], [""]):
        schema = {"name": "s", "citation_amend_phrases": bad, "entity_types": {}}
        assert any("citation_amend_phrases" in e for e in sv.validate_schema(schema, META))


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
    # Linking is the default, so a schema with no `extraction:` key has nothing to flag.
    assert sv.contract_warnings(schema, "s") == []
    # Saying `open` is what flags parts: they are extracted only with linking.
    opened = sv.contract_warnings(dict(schema, extraction="open"), "s")
    assert any("PROVISION: parts are extracted only with `extraction: linking`" in w for w in opened)
    # `extraction:` itself is going (P8c), so a schema that sets it earns the [mode] note.
    linked = sv.contract_warnings(dict(schema, extraction="linking"), "s")
    assert len(linked) == 1 and linked[0].startswith("[mode] s: `extraction:`")


def test_role_rule_skips_undeclared_targets():
    schema = _schema(
        PERSON={"kind": "recurrent", "identity": "name", "relates_to": {"GHOST": ["KNOWS"]}},
        EVENT={"kind": "occurrent", "identity": "occasion", "relates_to": {"GHOST": ["ATTENDED"], "PERSON": ["WITH"]}},
    )
    warnings = " | ".join(sv.contract_warnings(schema, "s"))
    assert "GHOST" not in warnings
    assert "EVENT.relates_to.PERSON: WITH declares no role" in warnings


def test_a_part_class_in_an_open_schema_warns_parts_need_linking():
    schema = dict(_schema(PROVISION={"kind": "recurrent", "identity": "part", "types": ["rule"]}), extraction="open")
    assert any("extraction: linking" in w and "s.entity_types.PROVISION" in w
               for w in sv.contract_warnings(schema, "s"))
    other = _schema(PERSON={"kind": "recurrent", "identity": "name"})
    assert not any("P5" in w for w in sv.contract_warnings(other, "s"))


# ── P8a Task 1: contract_issues with codes ───────────────────────────────────

from artmind.schema_validate import contract_issues  # noqa: E402


def _base():
    return {"name": "d", "entity_types": {
        "PERSON": {"identity": "name", "relates_to": {"HAPPENING": [{"name": "ATTENDED", "role": "who"}]}},
        "HAPPENING": {"identity": "occasion", "types": {"meal": {"family": "social"}}},
    }}


def _codes(schema):
    return [c for c, _ in contract_issues(schema, "d")]


def test_a_contract_schema_has_no_issues():
    assert _codes(_base()) == []


def test_category_class_needs_closed_types():
    s = _base()
    s["entity_types"]["MOOD"] = {"identity": "category"}
    assert _codes(s) == ["types"]


def test_type_examples_on_an_occasion_warns_even_with_types():
    s = _base()
    s["entity_types"]["HAPPENING"]["type_examples"] = ["dinner"]
    assert _codes(s) == ["type_examples"]


def test_inline_relationship_properties_warn():
    s = _base()
    s["entity_types"]["PERSON"]["relates_to"]["HAPPENING"] = ["attended (properties: {role: host})"]
    assert "rel_properties" in _codes(s)


def test_an_occasion_with_no_who_or_where_warns():
    s = _base()
    s["entity_types"]["PERSON"]["relates_to"] = {}
    assert _codes(s) == ["roles"]


def test_extraction_key_warns_mode():
    s = _base()
    s["extraction"] = "linking"
    assert _codes(s) == ["mode"]


def test_chunks_only_schema_has_no_issues():
    assert _codes({"name": "d", "graph_extraction": False}) == []


def test_family_needed_only_where_a_mart_or_view_reads_it(monkeypatch):
    s = _base()
    s["entity_types"]["HAPPENING"]["types"] = {"meal": {}}
    monkeypatch.setattr("artmind.schema_validate._families_read", lambda name: set())
    assert _codes(s) == []
    monkeypatch.setattr("artmind.schema_validate._families_read", lambda name: {"HAPPENING"})
    assert _codes(s) == ["family"]


def test_families_read_never_raises_on_a_bad_store(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("unreadable")
    monkeypatch.setattr("artmind.mart.declaration.load_declaration", boom)
    monkeypatch.setattr("artmind.kg_views.store.list_views", boom)
    assert sv._families_read("d") == set()


def test_contract_warnings_text_starts_with_its_code():
    s = _base()
    s["entity_types"]["MOOD"] = {"identity": "category"}
    assert sv.contract_warnings(s, "d")[0].startswith("[types] d.entity_types.MOOD")


def test_contract_issues_never_make_validate_schema_fail():
    s = _base()
    s["entity_types"]["MOOD"] = {"identity": "category", "kind": "recurrent"}
    s["extraction"] = "linking"
    before = sv.validate_schema(_base(), META)
    assert sv.validate_schema(s, META) == before or all("MOOD" not in e and "contract" not in e
                                                        for e in sv.validate_schema(s, META))

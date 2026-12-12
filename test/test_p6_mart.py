"""P6 Task 4: the mart reads the schema's roles, families and derivation (invented names only)."""
from types import SimpleNamespace

from artmind import graph_query
from artmind.mart import graph as mg
from artmind.mart import links, metadata, tables, words
from artmind.mart.declaration import (MartDeclaration, PersonDim, PlaceDim, TypeDim, resolve_from_schema,
                                      validate_declaration)


def _schema(extra_who=False):
    s = {"entity_types": {
        "EVENT": {"identity": "occasion",
                  "types": {"joined": {"family": "transition"}, "lunch": {"family": "social"}},
                  "relates_to": {"PLACE": [{"name": "HELD_AT", "role": "where"}]}},
        "PERSON": {"identity": "name", "relates_to": {"EVENT": [{"name": "ATTENDED", "role": "who"}]}},
        "PLACE": {"identity": "name"},
        "CLAUSE": {"identity": "part"}}}
    if extra_who:
        s["entity_types"]["GROUP"] = {"identity": "name", "relates_to": {"EVENT": [{"name": "PRESENT_AT", "role": "who"}]}}
    return s


def _decl(**kw):
    return MartDeclaration("j", 1, "Hometown", ["EVENT"], ["EVENT"], True, kw.get("person", PersonDim()),
                           kw.get("place", PlaceDim()), TypeDim(["EVENT"], "type", {}), {}, {})


# --- dimension classes ----------------------------------------------------------------------------------

def test_omitted_class_takes_the_single_role_class():
    d = resolve_from_schema(_decl(), _schema(), person_given=False, place_given=False)
    assert (d.person.entity_class, d.place.entity_class) == ("PERSON", "PLACE")
    assert d.dimension_errors == []


def test_given_class_is_never_replaced():
    d = resolve_from_schema(_decl(person=PersonDim("PERSON")), _schema(extra_who=True), person_given=True,
                            place_given=False)
    assert d.person.entity_class == "PERSON" and d.dimension_errors == []


def test_several_who_classes_is_a_validate_error_naming_them():
    d = resolve_from_schema(_decl(), _schema(extra_who=True), person_given=False, place_given=False)
    errors, _ = validate_declaration(d, _schema(extra_who=True))
    assert any("GROUP" in e and "PERSON" in e and "class:" in e for e in errors)


def test_no_where_class_keeps_legacy_default_with_a_warning():
    s = _schema()
    del s["entity_types"]["EVENT"]["relates_to"]
    d = resolve_from_schema(_decl(), s, person_given=False, place_given=False)
    assert d.place.entity_class == "LOCATION"
    assert any("where" in w for w in d.dimension_warnings)


def test_a_schema_without_roles_changes_nothing():
    s = {"entity_types": {"EVENT": {"relates_to": {"PERSON": ["WITH"]}}, "PERSON": {}, "LOCATION": {}}}
    d = resolve_from_schema(_decl(), s, person_given=False, place_given=False)
    assert (d.person.entity_class, d.place.entity_class) == ("PERSON", "LOCATION")
    assert d.dimension_errors == [] and d.dimension_warnings == []


# --- links ------------------------------------------------------------------------------------------------

def _edge(member_class, rel_type, edge_role=None, key="m1", derivation="stated"):
    return {"fact_key": "f1", "member_key": key, "member_class": member_class, "role": rel_type, "rel_type": rel_type,
            "edge_role": edge_role, "derivation": derivation}


def test_a_role_edge_links_whatever_its_rel_type_and_records_the_role():
    out = links.link_all([], [_edge("PERSON", "ATTENDED", "who"), _edge("PLACE", "ANYTHING", "where", "p1")], {},
                         PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert [(r["member_key"], r["role"]) for r in out] == [("m1", "who"), ("p1", "where")]


def test_a_role_edge_to_the_wrong_dimension_does_not_link():
    out = links.link_all([], [_edge("PERSON", "X", "where")], {}, PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert out == []


def test_a_roleless_edge_keeps_its_rel_type_as_role_and_has_member_never_links():
    out = links.link_all([], [_edge("PERSON", "WITH"), _edge("PERSON", "HAS_MEMBER", key="m2")], {},
                         PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert [(r["member_key"], r["role"]) for r in out] == [("m1", "WITH")]


def test_a_link_carries_its_derivation():
    out = links.link_all([], [_edge("PERSON", "ATTENDED", "who", derivation="inferred")], {},
                         PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert out[0]["derivation"] == "inferred"


def test_bridges_cypher_skips_has_member_and_parts_and_returns_role_and_derivation(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_query, "_run_read_query", lambda c, p: calls.append((c, p)) or [])
    mg.bridges(["j"], ["EVENT"], ["PERSON"], ["CLAUSE"])
    cypher, params = calls[0]
    assert "r.rel_type <> 'HAS_MEMBER'" in cypher and "r.role AS edge_role" in cypher
    assert "coalesce(r._derivation, 'stated') AS derivation" in cypher
    assert params["partClasses"] == ["CLAUSE"] and params["dims"] == ["PERSON"]


# --- derivation columns ---------------------------------------------------------------------------------

def test_tables_carry_derivation_default_stated():
    happen = [{"key": "e1", "name": "N", "class": "EVENT", "date": "2025-03-02", "type": "lunch", "obs": [],
               "chunks": [], "docs": [], "derivation": "inferred"}]
    mention = [{"id": "o1", "entity_key": "e1", "class": "EVENT", "date": "2025-03-02", "type": "lunch"}]
    bridge = [_edge("PERSON", "ATTENDED", "who", derivation="inferred"), _edge("PLACE", "H", "where", "p1")]
    t = tables.assemble(_decl(person=PersonDim("PERSON"), place=PlaceDim("PLACE")), happen, mention, bridge, {}, [],
                        members={"PERSON": [], "PLACE": []})
    assert t["fact_happening"][0]["derivation"] == "inferred"
    assert t["fact_mention"][0]["derivation"] == "stated"
    assert t["bridge_person"][0]["derivation"] == "inferred" and t["bridge_place"][0]["derivation"] == "stated"


def test_metadata_rule_filters_inferred(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "DOMAIN_METADATA_DIR", tmp_path)
    p = metadata.write("j", {"fact_happening": []})
    import yaml
    rules = yaml.safe_load(p.read_text())["rules"]
    assert any("derivation <> 'inferred'" in r for r in rules)


# --- families -------------------------------------------------------------------------------------------

def test_family_comes_from_the_schema_with_the_declaration_as_override():
    d = _decl(person=PersonDim("PERSON"), place=PlaceDim("PLACE"))
    resolve_from_schema(d, _schema(), True, True)
    happen = [{"key": "e1", "name": "N", "class": "EVENT", "date": "2025-03-02", "type": "Joined", "obs": [],
               "chunks": [], "docs": []},
              {"key": "e2", "name": "M", "class": "EVENT", "date": "2025-03-03", "type": "lunch", "obs": [],
               "chunks": [], "docs": []}]
    t = tables.assemble(d, happen, [], [], {}, [], members={})
    assert [r["type_family"] for r in t["fact_happening"]] == ["transition", "social"]
    d.type.families = {"meal": ["lunch"]}
    t = tables.assemble(d, happen, [], [], {}, [], members={})
    assert t["fact_happening"][1]["type_family"] == "meal"


# --- part sentences -------------------------------------------------------------------------------------

def test_part_mention_sentence_is_its_span_in_the_chunk():
    row = {"sentence": "ctx", "span_start": 110, "span_end": 125, "chunk_start": 100,
           "chunk_text": "0123456789The clause text. tail"}
    assert mg.part_sentence(row) == "The clause text"
    assert mg.part_sentence({**row, "span_start": None}) == "ctx"


def test_part_sentence_is_capped():
    row = {"sentence": None, "span_start": 0, "span_end": 5000, "chunk_start": 0, "chunk_text": "x" * 5000}
    assert len(mg.part_sentence(row)) == mg.PART_SENTENCE_CHARS


def test_mentions_cypher_reads_the_chunk_span(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_query, "_run_read_query", lambda c, p: calls.append((c, p)) or [
        {"id": "o", "sentence": "s", "span_start": None, "span_end": None, "chunk_start": None, "chunk_text": None}])
    out = mg.mentions(["j"], ["EVENT"])
    assert "o._span_start" in calls[0][0] and "c.char_start" in calls[0][0] and "AS derivation" in calls[0][0]
    assert out[0]["sentence"] == "s" and "chunk_text" not in out[0]


# --- kinship --------------------------------------------------------------------------------------------

def test_vocabulary_aliases_join_the_kinship_words():
    base = words.load("kinship")
    entry = SimpleNamespace(name="Asha", aliases=["Mummy", "Mother"], status="accepted")
    out = words.add_vocabulary_aliases(base, [entry])
    assert out["exact"]["mummy"]["relation"] == "parent"
    assert out["exact"]["mother"] == base["exact"]["mother"]  # shipped levels win
    assert "mummy" not in base["exact"]  # base untouched
    pending = SimpleNamespace(name="Zed", aliases=["Dad"], status="pending")
    assert "zed" not in words.add_vocabulary_aliases(base, [pending])["exact"]

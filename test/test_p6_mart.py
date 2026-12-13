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
    return MartDeclaration("j", 1, "Hometown", ["EVENT"], ["EVENT"], True, kw.get("person", PersonDim("PERSON")),
                           kw.get("place", PlaceDim("LOCATION")), TypeDim(["EVENT"], "type", {}), {}, {})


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


def test_no_where_class_and_no_explicit_class_is_an_error():
    s = _schema()
    del s["entity_types"]["EVENT"]["relates_to"]
    d = resolve_from_schema(_decl(person=PersonDim(), place=PlaceDim()), s, person_given=False, place_given=False)
    assert d.place.entity_class == ""
    assert any("`where` role class" in e and "class:" in e for e in d.dimension_errors)
    assert d.person.entity_class == "PERSON" and len(d.dimension_errors) == 1
    errors, _ = validate_declaration(d, s)
    assert [e for e in errors if "dimensions.place.class" in e] == [e for e in d.dimension_errors if "place" in e]


def test_a_schema_without_roles_takes_no_default_class():
    s = {"entity_types": {"EVENT": {"relates_to": {"PERSON": ["WITH"]}}, "PERSON": {}, "LOCATION": {}}}
    d = resolve_from_schema(_decl(person=PersonDim(), place=PlaceDim()), s, person_given=False, place_given=False)
    assert (d.person.entity_class, d.place.entity_class) == ("", "")
    assert len(d.dimension_errors) == 2


def test_a_schema_without_roles_keeps_an_explicit_class():
    s = {"entity_types": {"EVENT": {"relates_to": {"PERSON": ["WITH"]}}, "PERSON": {}, "LOCATION": {}}}
    d = resolve_from_schema(_decl(), s, person_given=True, place_given=True)
    assert (d.person.entity_class, d.place.entity_class) == ("PERSON", "LOCATION")
    assert d.dimension_errors == []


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


def test_a_roleless_edge_is_not_linked_by_its_member_class():
    out = links.link_all([], [_edge("PERSON", "WITH")], {}, PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert out == []


def test_a_schema_declared_has_member_with_a_role_links_like_any_relationship():
    # only part classes keep a part list's HAS_MEMBER out (the Cypher's $partClasses); an org unit's
    # declared HAS_MEMBER to a person with a `who` role is a real membership
    out = links.link_all([], [_edge("PERSON", "HAS_MEMBER", "who", key="m2")], {}, PersonDim("PERSON"),
                         PlaceDim("PLACE"), {})
    assert [(r["member_key"], r["role"]) for r in out] == [("m2", "who")]


def test_a_link_carries_its_derivation():
    out = links.link_all([], [_edge("PERSON", "ATTENDED", "who", derivation="inferred")], {},
                         PersonDim("PERSON"), PlaceDim("PLACE"), {})
    assert out[0]["derivation"] == "inferred"


def test_bridges_cypher_skips_parts_and_returns_role_and_derivation(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_query, "_run_read_query", lambda c, p: calls.append((c, p)) or [])
    mg.bridges(["j"], ["EVENT"], ["PERSON"], ["CLAUSE"])
    cypher, params = calls[0]
    assert "HAS_MEMBER" not in cypher and "r.role AS edge_role" in cypher
    assert "NOT f.entity_class IN $partClasses AND NOT d.entity_class IN $partClasses" in cypher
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
    row = {"sentence": "ctx", "span_start": 110, "span_end": 125, "chunk_start": 100, "chunk_end": 131,
           "chunk_text": "0123456789The clause text. tail"}
    assert mg.part_sentence(row) == "The clause text"
    assert mg.part_sentence({**row, "span_start": None}) == "ctx"


def test_part_sentence_is_capped():
    row = {"sentence": None, "span_start": 0, "span_end": 5000, "chunk_start": 0, "chunk_end": 5000, "chunk_text": "x" * 5000}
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


# --- review fixes -----------------------------------------------------------------------------------------

def test_part_sentence_skips_a_reattached_table_header():
    # chunk text = 8-char header + body; body starts at char_start 100, so index 0 is body offset 92
    row = {"sentence": "ctx", "span_start": 100, "span_end": 110, "chunk_start": 100, "chunk_end": 120,
           "chunk_text": "|a|b|\n--" + "0123456789" + "abcdefghij"}
    assert mg.part_sentence(row) == "0123456789"


def test_part_sentence_falls_back_when_the_chunk_is_unanchored():
    row = {"sentence": "ctx", "span_start": 0, "span_end": 5, "chunk_start": -1, "chunk_end": -1, "chunk_text": "abcdef"}
    assert mg.part_sentence(row) == "ctx"


def test_mentions_cypher_returns_chunk_end_and_size(monkeypatch):
    calls = []
    monkeypatch.setattr(graph_query, "_run_read_query", lambda c, p: calls.append(c) or [])
    mg.mentions(["j"], ["EVENT"])
    assert "c.char_end" in calls[0]


def test_one_key_with_stated_and_inferred_edges_is_stated():
    for order in (("inferred", "stated"), ("stated", "inferred")):
        edges = [_edge("PERSON", "ATTENDED", "who", derivation=d) for d in order]
        out = links.link_all([], edges, {}, PersonDim("PERSON"), PlaceDim("PLACE"), {})
        assert len(out) == 1 and out[0]["derivation"] == "stated"


def test_same_chunk_links_are_inferred():
    facts = [{"key": "f1", "class": "EVENT", "dim_props": {}}]
    out = links.link_all(facts, [], {"PLACE": [{"fact_key": "f1", "member_key": "p1"}]}, PersonDim("PERSON"),
                         PlaceDim("PLACE", same_chunk=True), {"PLACE": []})
    assert out[0]["role"] == "same_chunk" and out[0]["derivation"] == "inferred"


def test_several_role_classes_stop_build_enrich_and_the_hook(tmp_path, monkeypatch):
    import click
    import pytest
    from artmind.mart import build, enrich, hooks
    d = resolve_from_schema(_decl(), _schema(extra_who=True), False, False)
    with pytest.raises(click.ClickException, match="GROUP"):
        build.build(d, ["j"], dry_run=True)
    with pytest.raises(click.ClickException, match="GROUP"):
        enrich.enrich(d, ["j"], dry_run=True, use_llm=False)
    monkeypatch.setattr(hooks, "_declared", lambda ds: list(ds))
    monkeypatch.setattr("artmind.mart.declaration.load_declaration", lambda dom: d)
    out = hooks.build_after(["j"])
    assert out["j"].startswith("skipped") and "GROUP" in out["j"]


def test_a_schema_family_type_is_decided_by_rule_with_no_llm_call(monkeypatch):
    from artmind.mart import enrich, records, rules
    d = _decl(person=PersonDim("PERSON"), place=PlaceDim("PLACE"))
    resolve_from_schema(d, _schema(), True, True)
    assert rules.decide_type("Joined", d.type, d.schema_families) == {"family": "transition"}
    d.type.families = {"meal": ["joined"]}
    assert rules.decide_type("joined", d.type, d.schema_families) == {"family": "meal"}  # declaration overrides
    d.type.families = {}
    monkeypatch.setattr(records, "load_dimensions", lambda *a, **k: {})
    monkeypatch.setattr(mg, "members", lambda *a: [])
    monkeypatch.setattr(mg, "happenings", lambda *a: [{"type": "joined"}, {"type": "mystery"}])
    r = enrich.enrich(d, ["j"], dry_run=True, use_llm=True)
    assert r["decided"]["type"] == {"rule": 1} and r["llm_calls"] == 1 and r["undecided"] == {"type": 1}


def test_llm_allowed_families_include_the_schema_families():
    from artmind.mart import llm
    d = _decl()
    resolve_from_schema(d, _schema(), True, True)
    d.type.families = {"meal": []}
    assert llm.allowed_families(d) == ["meal", "social", "transition"]


def test_kinship_takes_aliases_only_and_exact_forms_only():
    base = words.load("kinship")
    entry = SimpleNamespace(name="Asha", aliases=["Mummy", "Mother"], status="accepted")
    out = words.add_vocabulary_aliases(base, [entry])
    assert "asha" not in out["exact"]
    # a substring match is not a form match: "Brother Tom" must not lend its levels to its alias
    e2 = SimpleNamespace(name="Tom", aliases=["Tommy", "my brother tom"], status="accepted")
    out = words.add_vocabulary_aliases(base, [e2])
    assert "tommy" not in out["exact"]


def test_fact_whole_and_whole_rows_carry_derivation():
    from artmind.mart import wholes
    from artmind.mart.declaration import Whole
    d = _decl()
    d.wholes = {"trip": Whole("trip", families=["travel"])}
    d.type.families = {"travel": ["trip"]}
    fh = [{"entity_key": "a", "name": "A", "date": "2025-01-01", "type_family": "travel", "home_away": "away",
           "derivation": "inferred"},
          {"entity_key": "b", "name": "B", "date": "2025-01-02", "type_family": "travel", "home_away": "away",
           "derivation": "stated"}]
    out = wholes.compute(d, {"fact_happening": fh, "bridge_person": [], "bridge_place": [], "dim_person": [],
                             "dim_place": []})
    assert {r["entity_key"]: r["derivation"] for r in out["fact_whole"]} == {"a": "inferred", "b": "stated"}
    assert out["whole_trip"][0]["derivation"] == "stated"


def test_derivation_rule_uses_view_names(tmp_path, monkeypatch):
    import paths, yaml
    monkeypatch.setattr(paths, "DOMAIN_METADATA_DIR", tmp_path)
    p = metadata.write("j", {"fact_happening": []})
    text = " ".join(yaml.safe_load(p.read_text())["rules"])
    assert "j__mart_fact_happening" in text and "j__mart_bridge_person" in text


# --- found on kgx_bank_d (2026-12-12): undated occasions and role participants ---------------------------

def test_happenings_cypher_returns_precision():
    calls = []
    import artmind.graph_query as gq
    orig = gq._run_read_query
    gq._run_read_query = lambda c, p: calls.append((c, p)) or []
    try:
        mg.happenings(["j"], ["EVENT"])
    finally:
        gq._run_read_query = orig
    assert "e._valid_precision AS precision" in calls[0][0]


def _bankd_decl():
    from artmind.mart.declaration import MartDeclaration, PersonDim, PlaceDim, TypeDim
    return MartDeclaration("j", 1, "Hometown", ["EVENT"], [], True, PersonDim("PERSON"), PlaceDim("PLACE"),
                           TypeDim(["EVENT"], "type", {}), {}, {})


def test_an_undated_occasion_has_no_date_in_the_mart():
    from artmind.mart import tables
    happen = [{"key": "e1", "name": "Undated", "class": "EVENT", "date": "2026-07-02", "precision": "none",
               "type": None, "obs": [], "chunks": [], "docs": []},
              {"key": "e2", "name": "Dated", "class": "EVENT", "date": "2026-07-02", "precision": "day",
               "type": None, "obs": [], "chunks": [], "docs": []}]
    t = tables.assemble(_bankd_decl(), happen, [], [], {}, [], members={"PERSON": [], "PLACE": []})
    dates = {r["entity_key"]: r["date"] for r in t["fact_happening"]}
    assert dates == {"e1": None, "e2": "2026-07-02"}
    assert [r["date"] for r in t["dim_time"]] == ["2026-07-02"]


def test_participants_come_from_who_links_when_the_fact_has_no_participants_property():
    from artmind.mart import tables
    happen = [{"key": "e1", "name": "Hold", "class": "EVENT", "date": "2026-07-07", "precision": "day",
               "type": None, "participants": [], "obs": [], "chunks": [], "docs": []}]
    bridge = [{"fact_key": "e1", "member_key": "p1", "member_class": "PERSON", "role": "ACTED_BY",
               "rel_type": "ACTED_BY", "edge_role": "who", "derivation": "stated"}]
    t = tables.assemble(_bankd_decl(), happen, [], bridge, {}, [],
                        members={"PERSON": [{"key": "p1", "props": {"name": "Data Officer"}}], "PLACE": []})
    assert t["fact_happening"][0]["participants"] == ["Data Officer"]

"""P6 Task 6: content-dated share, role-carrying shapes, role answerability steps."""
import json

from artmind import graph_query
from artmind.catalogue import parts
from artmind.catalogue.model import CATALOGUE_FORMAT, DomainCatalogue
from artmind.date_audit import audit_folders
from artmind.reviews import answerability


def _capture(monkeypatch, rows):
    calls = []

    def run(cypher, params):
        calls.append((cypher, params))
        return rows

    monkeypatch.setattr(graph_query, "_run_read_query", run)
    return calls


def test_types_dated_share_counts_content_sources(monkeypatch):
    calls = _capture(monkeypatch, [])
    parts.build_types("d")
    cypher = calls[0][0]
    for source in ("property", "phrase", "model"):
        assert f"'{source}'" in cypher
    assert "_valid_time_source IN" in cypher
    assert "default_ingestion" not in cypher


def test_shapes_carry_most_common_role_and_structural(monkeypatch):
    rows = [{"src": "TRIP", "rel": "ATTENDED", "dst": "PERSON", "n": 5,
             "roles": [{"role": "who", "c": 2}, {"role": "where", "c": 3}, {"role": None, "c": 0}]},
            {"src": "LIST", "rel": "HAS_MEMBER", "dst": "ITEM", "n": 4, "roles": [{"role": None, "c": 0}]},
            {"src": "A", "rel": "KNOWS", "dst": "B", "n": 1, "roles": []},
            {"src": "UNIT", "rel": "HAS_MEMBER", "dst": "PERSON", "n": 2, "roles": []}]
    calls = _capture(monkeypatch, rows)
    monkeypatch.setattr(parts, "_part_classes", lambda domain: {"LIST", "ITEM"})
    shapes = parts.build_shapes("d")["shapes"]
    assert "r.role" in calls[0][0] and calls[0][1]["domains"] == ["d"]
    assert shapes[0] == ("TRIP", "ATTENDED", "PERSON", 5, "where", False)
    assert shapes[1] == ("LIST", "HAS_MEMBER", "ITEM", 4, None, True)
    assert shapes[2] == ("A", "KNOWS", "B", 1, None, False)
    # a schema's own HAS_MEMBER between named classes is a statement, not structure
    assert shapes[3] == ("UNIT", "HAS_MEMBER", "PERSON", 2, None, False)


def test_shapes_with_role_and_structural_round_trip_through_json():
    cat = DomainCatalogue(domain="d", fingerprint=(0,), built_at="2026-01-01T00:00:00+00:00",
                          shapes=(("A", "R", "B", 2, "who", False),))
    back = DomainCatalogue.from_json(cat.to_json())
    assert back.shapes == (("A", "R", "B", 2, "who", False),)
    assert CATALOGUE_FORMAT >= 6


def test_date_audit_counts_phrase_and_model_not_default(tmp_path):
    f = tmp_path / "dom" / "doc"
    f.mkdir(parents=True)
    obs = [{"entity_class": "EVENT", "name": n, "_valid_time_source": s, "_valid_precision": "day"}
           for n, s in [("a", "property"), ("b", "phrase"), ("c", "model"), ("d", "default_ingestion"),
                        ("e", "undated")]]
    (f / "observations.json").write_text(json.dumps(obs))
    schema = {"entity_types": {"EVENT": {"properties": {"when": {"temporal": "valid_from"}}}}}
    rows = audit_folders([f], schema)
    assert rows[0]["dated_by_property"] == 3 and rows[0]["observations"] == 5


def _graph():
    nodes = [{"id": "t", "name": "T", "class": "TRIP", "properties": {}},
             {"id": "p", "name": "P", "class": "PLACE", "properties": {}}]
    edges = [{"source": "t", "target": "p", "rel_type": "WENT_TO", "properties": {"role": "where"}}]
    return {"nodes": nodes, "edges": edges}


def test_role_step_matches_any_edge_with_that_role():
    pat = [{"class": "TRIP"}, {"role": "where", "dir": "any"}, {"class": "PLACE"}]
    assert answerability.match(pat, _graph())["matched"]
    pat[1] = {"role": "who", "dir": "any"}
    assert not answerability.match(pat, _graph())["matched"]
    assert answerability.match([{"class": "TRIP"}, {"rel": "went_to"}, {"class": "PLACE"}], _graph())["matched"]


def test_role_step_with_rel_rejects_unknown_keys():
    import pytest
    with pytest.raises(answerability.PatternError):
        answerability.parse_pattern([{"class": "A"}, {"rol": "x"}, {"class": "B"}])


def test_role_in_staging_relationship_folds_into_properties():
    obs = [{"name": "T", "entity_class": "TRIP"}, {"name": "P", "entity_class": "PLACE"}]
    rels = [{"source_name": "T", "target_name": "P", "rel_type": "WENT_TO", "role": "where"}]
    sub = answerability.from_staging(obs, rels)
    assert sub["edges"][0]["properties"]["role"] == "where"
    assert answerability.match([{"class": "TRIP"}, {"role": "where"}, {"class": "PLACE"}], sub)["matched"]
    ext = answerability.from_extraction(
        [{"id": "1", "name": "T", "entity_class": "TRIP"}, {"id": "2", "name": "P", "entity_class": "PLACE"}],
        [{"source_id": "1", "target_id": "2", "rel_type": "WENT_TO", "role": "where"}])
    assert ext["edges"][0]["properties"]["role"] == "where"


def test_shape_graph_cypher_returns_role_into_edge_properties(monkeypatch):
    from artmind.reviews import shape

    assert "role: r.role" in shape.GRAPH_CYPHER

    class Session:
        def run(self, cypher, **kw):
            class R:
                def data(self_):
                    return [{"entity": {"_id": "a", "name": "A", "entity_class": "X"},
                             "rels": [{"rel_type": "R", "out": True, "other": "b", "other_name": "B",
                                       "other_class": "Y", "observation_count": 1, "chunk_ids": [],
                                       "role": "where"}]}]
            return R()

    import contextlib
    monkeypatch.setattr(graph_query, "read_session", lambda: contextlib.nullcontext(Session()))
    out = shape.graph_for_chunks(["d"], ["c"])
    assert out["edges"][0]["properties"]["role"] == "where"


def test_date_audit_includes_classes_without_temporal_property(tmp_path):
    f = tmp_path / "dom" / "doc"
    f.mkdir(parents=True)
    obs = [{"entity_class": "OCCASION", "name": "a", "_valid_time_source": "phrase", "_valid_precision": "day"},
           {"entity_class": "OCCASION", "name": "b", "_valid_time_source": "undated"},
           {"entity_class": "PERSON", "name": "c", "_valid_time_source": "undated"}]
    (f / "observations.json").write_text(json.dumps(obs))
    rows = audit_folders([f], {"entity_types": {"OCCASION": {}, "PERSON": {}}})
    assert [r["class"] for r in rows] == ["OCCASION"]
    assert rows[0]["dated_by_property"] == 1 and rows[0]["observations"] == 2


def test_orient_classes_carry_families_from_schema_facts():
    from artmind.orient import domain as block, schema_facts

    schema = {"entity_types": {"EVENT": {"types": {"wedding": {"family": "life_event"},
                                                    "birth": {"family": "life_event"},
                                                    "visit": {}}},
                               "PERSON": {"types": ["a", "b"]}}}
    facts = schema_facts.class_facts(schema)
    assert facts["EVENT"]["families"] == {"life_event": ["wedding", "birth"]}
    assert "families" not in facts["PERSON"]
    cat = DomainCatalogue(domain="d", fingerprint=(0,), built_at="t", classes=(("EVENT", 3, ""),))
    rows = block._classes(cat, {"classes": facts})
    assert rows[0]["families"] == {"life_event": ["wedding", "birth"]}


def test_families_are_cut_before_definitions():
    from artmind.orient import budget

    assert budget.CUT_ORDER.index("families") < budget.CUT_ORDER.index("definitions")
    block_ = {"domain": "d", "classes": [{"class": "E", "count": 1, "definition": "x",
                                          "families": {"f": ["t"] * 50}}]}
    cuts = budget._fit_block(block_, 50)
    assert any(c["part"] == "families" for c in cuts)
    assert "families" not in block_["classes"][0]

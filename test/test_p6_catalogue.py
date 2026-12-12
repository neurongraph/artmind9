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
            {"src": "A", "rel": "KNOWS", "dst": "B", "n": 1, "roles": []}]
    calls = _capture(monkeypatch, rows)
    shapes = parts.build_shapes("d")["shapes"]
    assert "r.role" in calls[0][0] and calls[0][1]["domains"] == ["d"]
    assert shapes[0] == ("TRIP", "ATTENDED", "PERSON", 5, "where", False)
    assert shapes[1] == ("LIST", "HAS_MEMBER", "ITEM", 4, None, True)
    assert shapes[2] == ("A", "KNOWS", "B", 1, None, False)


def test_shapes_round_trip_and_old_four_tuples_read():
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

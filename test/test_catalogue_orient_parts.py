"""Catalogue parts orient reads (spec 2026-11-09 §4, §4.1, §5.3): shapes, types, versions, time."""
import json

import pytest

from artmind import graph_query
from artmind.catalogue import cache, parts
from artmind.catalogue.model import CATALOGUE_FORMAT, DomainCatalogue


class Graph:
    def __init__(self):
        self.calls = []

    def __call__(self, cypher, params):
        self.calls.append((cypher, params))
        if "AS src" in cypher:
            return [{"src": "PERSON", "rel": "VISITED", "dst": "PLACE", "n": 7},
                    {"src": "PERSON", "rel": "KNOWS", "dst": "PERSON", "n": 3}]
        if "AS types" in cypher:
            return [{"cls": "EVENT", "total": 6, "dated": 5,
                     "types": [{"type": "visit", "n": 3}, {"type": "party", "n": 2}, {"type": "x", "n": 1}]},
                    {"cls": "PERSON", "total": 2, "dated": 0, "types": [{"type": None, "n": 2}]}]
        if "AS successor" in cypher:
            return [{"name": "policy_a.md", "status": "retired", "valid_from": "2026-01-01",
                     "successor": "policy_a_v2.md", "replaces": 0},
                    {"name": "policy_a_v2.md", "status": "current", "valid_from": "2026-06-01",
                     "successor": None, "replaces": 1}]
        if "from_content" in cypher:
            return [{"documents": 4, "with_valid_from": 4, "from_content": 3,
                     "earliest": "2025-01-01", "latest": "2026-03-01",
                     "content_earliest": "2026-01-01", "content_latest": "2026-03-01"}]
        raise AssertionError(cypher)


@pytest.fixture
def graph(monkeypatch):
    g = Graph()
    monkeypatch.setattr(graph_query, "_run_read_query", g)
    return g


def test_shapes_are_class_rel_class_with_counts(graph):
    out = parts.build_shapes("journal")
    assert out == {"shapes": (("PERSON", "VISITED", "PLACE", 7, None, False),
                          ("PERSON", "KNOWS", "PERSON", 3, None, False))}
    cypher, params = graph.calls[0]
    assert params == {"domains": ["journal"], "limit": parts.SHAPES_MAX}
    assert "a.entity_class" in cypher and "b.entity_class" in cypher and "_domain IN $domains" in cypher


def test_types_top_values_distinct_and_dated_share(graph):
    out = parts.build_types("journal")["types"]
    event = dict(out)["EVENT"]
    assert event == {"total": 6, "distinct": 3, "dated": 5, "top": [["visit", 3], ["party", 2]]}
    person = dict(out)["PERSON"]
    assert person == {"total": 2, "distinct": 0, "dated": 0, "top": []}  # a null type is no value
    cypher, _ = graph.calls[0]
    assert "toLower(trim(toString(e.type)))" in cypher and "_valid_time_source IN ['property', 'phrase', 'model']" in cypher


def test_types_keep_only_values_on_two_or_more_entities_and_cap(graph, monkeypatch):
    monkeypatch.setattr(parts, "TYPES_TOP", 1)
    event = dict(parts.build_types("journal")["types"])["EVENT"]
    assert event["top"] == [["visit", 3]] and event["distinct"] == 3


def test_versions_list_retired_and_replacing_documents(graph):
    out = parts.build_versions("bank.policy")["versions"]
    assert out == (
        {"name": "policy_a.md", "status": "retired", "valid_from": "2026-01-01", "successor": "policy_a_v2.md"},
        {"name": "policy_a_v2.md", "status": "current", "valid_from": "2026-06-01", "successor": None,
         "replaces": 1},
    )
    cypher, _ = graph.calls[0]
    assert "DocumentHistory" in cypher and "SUPERSEDES" in cypher


def test_time_counts_content_dated_documents_apart(graph):
    t = parts.build_time("journal")["time"]
    assert t["documents"] == 4 and t["with_valid_from"] == 4 and t["share"] == 1.0  # unchanged meaning
    assert t["from_content"] == 3
    assert (t["content_earliest"], t["content_latest"]) == ("2026-01-01", "2026-03-01")
    assert "default_ingestion" in graph.calls[0][0]


def test_parts_are_registered_keyed_on_the_graph_and_round_trip(graph):
    assert {"shapes", "types", "versions"} <= set(parts.BUILDERS)
    fp = (5, 3, 2, 1, "s:1|v:2")
    for p in ("shapes", "types", "versions"):
        assert parts.part_key(p, fp) == [5, 3, 2, 1]
    cat = cache.build("journal", fp, ("shapes", "types", "versions", "time"))
    again = DomainCatalogue.from_json(json.loads(json.dumps(cat.to_json())))
    assert again == cat and CATALOGUE_FORMAT == 6


def test_levels_part_counts_the_ladder_and_round_trips(graph, monkeypatch):
    calls = _fake(monkeypatch, "levels", [{"n": 7, "entities": 100, "anchors": 9, "passages": 400,
                                           "document_summaries": 20, "chunk_summaries": 80}])
    out = parts.build_levels("journal")
    assert out == {"levels": {"n": 7, "anchor_entities": 9, "focused_entities": 91, "passages": 400,
                              "document_summaries": 20, "chunk_summaries": 80}}
    cypher, params = calls[0]
    assert params == {"domains": ["journal"], "min_n": 5}
    assert "percentileDisc(e._observation_count, 0.9)" in cypher and "e._observation_count >= n" in cypher
    assert parts.part_key("levels", (5, 3, 2, 1, "x")) == [5, 3, 2, 1]


def test_report_marks_new_parts_as_graph_parts():
    from artmind.catalogue import report

    assert {"shapes", "types", "versions", "levels"} <= report.GRAPH_PARTS


def _fake(monkeypatch, marker, rows):
    calls = []

    def run(cypher, params):
        calls.append((cypher, params))
        return rows

    monkeypatch.setattr(graph_query, "_run_read_query", run)
    return calls


def test_params_sent_for_types_versions_and_time(graph):
    parts.build_types("d1")
    parts.build_versions("d1")
    parts.build_time("d1")
    assert [p for _, p in graph.calls] == [{"domains": ["d1"]}] * 3


def test_types_output_is_sorted(monkeypatch):
    rows = [{"cls": "B", "total": 2, "dated": 0, "types": [{"type": "y", "n": 2}]},
            {"cls": "A", "total": 2, "dated": 0, "types": [{"type": "z", "n": 2}, {"type": "x", "n": 2},
                                                           {"type": "w", "n": 5}]},
            {"cls": "C", "total": 9, "dated": 0, "types": []}]
    _fake(monkeypatch, "types", rows)
    out = parts.build_types("d")["types"]
    assert [c for c, _ in out] == ["C", "A", "B"]
    assert dict(out)["A"]["top"] == [["w", 5], ["x", 2], ["z", 2]]


def test_versions_sorted_and_deduplicated(monkeypatch):
    a = {"name": "b.md", "status": "retired", "valid_from": "2026-01-01", "successor": "c.md", "replaces": 0}
    b = {"name": "a.md", "status": "current", "valid_from": None, "successor": None, "replaces": 1}
    _fake(monkeypatch, "versions", [a, b, dict(a)])
    out = parts.build_versions("d")["versions"]
    assert [r["name"] for r in out] == ["a.md", "b.md"]


def test_time_without_content_dated_documents(monkeypatch):
    _fake(monkeypatch, "time", [{"documents": 2, "with_valid_from": 2, "from_content": 0,
                                 "earliest": "2026-01-01", "latest": "2026-02-01",
                                 "content_earliest": None, "content_latest": None}])
    t = parts.build_time("d")["time"]
    assert t["from_content"] == 0 and t["content_earliest"] is None and t["content_latest"] is None

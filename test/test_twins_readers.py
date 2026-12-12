"""Task 8 of the P7b plan: readers fold a SAME_AS link member into its canonical.

Assert on the Cypher and params sent (a recorder stands in for Neo4j); invented names only.
"""
import pytest

from _neo4j_recorder import Recorder
from artmind import graph_query as gq

SCHEMA = {"entity_types": {"ASSESSMENT": {"kind": "occurrent", "identity": "occasion"},
                           "TEAM": {"kind": "recurrent"}}}


def _happenings_cypher(monkeypatch, **kw):
    monkeypatch.setattr("artmind.temporal.load_schema", lambda d, **k: SCHEMA)
    rows = [{"scanned": 1, "rows_total": 1, "undated": 0, "period_keys": ["2026"],
             "documents_in_rows": 1, "rows": []}]

    def respond(cypher, params):
        if "entity_name_ft" in cypher:
            return rows
        if "passage_text_ft" in cypher:
            return [{"scanned": 0, "docs": []}]
        return []

    rec = Recorder(respond)
    monkeypatch.setattr(gq, "neo4j_session", lambda *a, **k: rec)
    gq.happenings(["bank"], "count", **kw)
    (cypher, params), = rec.queries_containing("entity_name_ft")
    return cypher, params


def test_canonical_of_follows_member_to_canonical_in_scope_and_class():
    frag = gq.canonical_of("e")
    assert "(e)-[:SAME_AS]->(c:Entity)" in frag
    assert gq.domain_predicate("c") in frag
    assert "c.entity_class = e.entity_class" in frag
    assert frag.startswith("coalesce(") and frag.rstrip().endswith(", e)")


def test_hidden_member_predicate_only_hides_when_canonical_is_in_scope():
    frag = gq.member_hidden("e")
    assert frag.startswith("NOT EXISTS {") and "(e)-[:SAME_AS]->(c:Entity)" in frag
    assert gq.domain_predicate("c") in frag


def test_happenings_fold_found_set_into_canonicals_before_counting(monkeypatch):
    cypher, params = _happenings_cypher(monkeypatch)
    flat = " ".join(cypher.split())
    folded_at = flat.index("AS found")
    # the found set is mapped through canonical_of (scope + class checked) and de-duplicated
    assert " ".join(gq.canonical_of("e").split()) in flat[:folded_at]
    assert "collect(DISTINCT canon) AS found" in flat
    # the window and the undated count read the canonical's date, after the fold
    assert flat.index("e._valid_from >= $from_") > folded_at
    # members and their documents ride on the canonical's row
    assert "members: COUNT {" in flat and "member_doc_ids: COLLECT {" in flat
    assert "(x:Entity)-[:SAME_AS]->(e)" in flat and gq.domain_predicate("x") in flat
    assert params["domains"] == ["bank"]
    # the UNION branch that reaches a canonical from a member's name hit stays
    assert "UNWIND hits AS h MATCH (h)-[:SAME_AS]-(e:Entity)" in flat


def test_timeline_hides_a_member_whose_canonical_is_in_scope(monkeypatch):
    monkeypatch.setattr("artmind.temporal.load_schema", lambda d, **k: SCHEMA)
    rec = Recorder()
    monkeypatch.setattr(gq, "neo4j_session", lambda *a, **k: rec)
    gq.timeline(["bank"], from_="2026-07-01")
    (cypher, params), = [c for c in rec.calls if "MATCH (e:Entity)" in c[0]]
    assert " ".join(gq.member_hidden("e").split()) in " ".join(cypher.split())
    assert params["domains"] == ["bank"]


def _contains(cypher: str, frag: str) -> bool:
    return " ".join(frag.split()) in " ".join(cypher.split())


def test_entity_listing_and_its_count_skip_members_with_a_canonical_in_scope(monkeypatch):
    seen = []

    def fake(cypher, params):
        seen.append((cypher, params))
        return [{"total": 1}] if "count(DISTINCT n)" in cypher else []

    monkeypatch.setattr(gq, "_run_read_query", fake)
    gq.entity_listing("bank", count_all=True)
    assert len(seen) == 2
    for cypher, params in seen:
        assert _contains(cypher, gq.member_hidden("n"))
        assert params["domains"] == ["bank"]


def test_pattern7_folds_a_member_hit_into_its_canonical_before_counting():
    cypher, params = gq._pattern_query("pattern7", {"domains": ["bank"], "searchTerm": "count", "limit": 10})
    flat = " ".join(cypher.split())
    assert " ".join(gq.canonical_of("h").split()) in flat
    # canonicals are de-duplicated (best score kept) before _rowsTotal is taken
    assert "max(ftScore) AS ftScore" in flat
    assert flat.index("max(ftScore)") < flat.index("size(hits) AS _rowsTotal")
    # the canonical's documents include its in-scope members'
    assert "(e)<-[:SAME_AS*0..1]-(x:Entity)" in flat
    assert params["domains"] == ["bank"]


def test_same_as_links_name_each_far_node_s_role():
    s = Recorder(lambda c, p: [{"id": "m1", "same_as": [
        {"_id": "c1", "name": "Security count of 40", "same_as_role": "canonical"}]}])
    out = gq.same_as_links(s, ["m1"])
    (cypher, _), = s.calls
    flat = " ".join(cypher.split())
    # this one points at the far node: the far node is its canonical; the reverse: a member
    assert "WHEN startNode(r) = e THEN 'canonical' ELSE 'member'" in flat
    assert ".same_as_role" in flat or "same_as_role:" in flat
    assert out["m1"][0]["same_as_role"] == "canonical"


def test_catalogue_types_count_canonicals_once_and_bump_the_cache_format():
    from artmind.catalogue import parts
    from artmind.catalogue.model import CATALOGUE_FORMAT

    flat = " ".join(parts._TYPES_CYPHER.split())
    # a link member is not counted when its canonical is in scope; the canonical counts once
    assert " ".join(gq.member_hidden("e").split()) in flat
    assert gq.domain_predicate("e") in parts._TYPES_CYPHER
    assert CATALOGUE_FORMAT == 7  # 7: types count a linked twin once (P7b); an older cache file is discarded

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
    assert "(e)-[:SAME_AS {mode: 'link'}]->(_sa_t:Entity)" in frag      # link-mode edges only
    assert gq.domain_predicate("_sa_t") in frag
    assert "_sa_t.entity_class = e.entity_class" in frag
    assert "ORDER BY _sa_t._id" in frag                                    # two canonicals: the lowest _id
    # a chain's far end is not followed: the target has no in-scope link edge of its own
    assert "NOT EXISTS { MATCH (_sa_t)-[:SAME_AS {mode: 'link'}]->(_sa_u:Entity)" in frag
    assert frag.startswith("coalesce(") and frag.rstrip().endswith(", e)")


def test_hidden_member_predicate_only_hides_when_canonical_is_in_scope():
    frag = gq.member_hidden("e")
    assert frag.startswith("NOT EXISTS {") and "(e)-[:SAME_AS {mode: 'link'}]->(_sa_t:Entity)" in frag
    assert gq.domain_predicate("_sa_t") in frag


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
    assert " ".join(gq.link_members("e", "x").split()) in flat and gq.domain_predicate("x") in flat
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
    assert " ".join(gq.members_pattern("e", "x").split()) in flat
    assert " ".join(gq.member_of("x", "e").split()) in flat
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


# --- review 2026-12-12 --------------------------------------------------------------------------------


import re


def _no_inner_name_elsewhere(cypher: str, name: str, helper_texts: list[str]) -> bool:
    """True when `name` occurs only inside the helper fragments (never as a variable of the enclosing query)."""
    rest = " ".join(cypher.split())
    for h in helper_texts:
        rest = rest.replace(" ".join(h.split()), "")
    return re.search(rf"\b{name}\b", rest) is None


def test_helper_inner_names_never_collide_with_a_variable_of_the_enclosing_query(monkeypatch):
    from artmind.catalogue import parts
    from artmind.insights.projections import PROJECTIONS
    from artmind.mart import graph as mg

    seen = []
    monkeypatch.setattr(gq, "_run_read_query", lambda cypher, params: seen.append(cypher) or [])
    mg.happenings(["j"], ["EVENT"])
    mg.mentions(["j"], ["EVENT"])
    gq.entity_listing("j", count_all=True)
    sites = list(seen) + [parts._TYPES_CYPHER, parts._CLASSES_CYPHER, parts._LEVELS_CYPHER,
                          PROJECTIONS["entity_evidence"],
                          gq._pattern_query("pattern7", {"domains": ["j"], "searchTerm": "t", "limit": 5})[0]]
    assert len(sites) >= 8
    scope = lambda v: f"{v}._domain IN $domains"
    for cypher in sites:
        flat = " ".join(cypher.split())
        for var in ("e", "n", "h", "x"):
            for sc in (gq._in_domains, scope):
                for frag in (gq.canonical_of(var, sc), gq.member_hidden(var, sc), gq.member_of("x", "e", sc),
                             gq.members_pattern("e", "x"), gq.link_members("e", "x", sc)):
                    flat = flat.replace(" ".join(frag.split()), "")
        # with every helper fragment removed, the host query never mentions the reserved `_sa_` names
        assert "_sa_" not in flat, flat
        assert not re.search(r"\(c:Entity\)", flat.split("SAME_AS")[0]) or "SAME_AS" not in flat
    # the old colliding name is gone from the helpers
    for frag in (gq.canonical_of("e"), gq.member_hidden("e")):
        assert not re.search(r"\(c:Entity\)", frag)


def test_mart_mentions_compute_the_canonical_before_a_docchunk_is_bound():
    from artmind.mart import graph as mg
    seen = []
    import artmind.graph_query as g
    orig = g._run_read_query
    g._run_read_query = lambda cypher, params: seen.append(cypher) or []
    try:
        mg.mentions(["j"], ["EVENT"])
    finally:
        g._run_read_query = orig
    flat = " ".join(seen[0].split())
    assert flat.index("_sa_t") < flat.index("(c:DocChunk)")
    assert not re.search(r"\(c:Entity\)", flat)


def test_catalogue_classes_and_levels_hide_members_but_names_keep_them():
    from artmind.catalogue import parts
    hidden = " ".join(gq.member_hidden("e").split())
    assert hidden in " ".join(parts._CLASSES_CYPHER.split())
    assert " ".join(parts._LEVELS_CYPHER.split()).count(hidden) == 2     # entity count and anchor count
    assert "SAME_AS" not in parts._NAMES_CYPHER                         # members stay resolvable names


def test_member_of_pins_a_double_linked_member_to_one_canonical():
    pred = " ".join(gq.member_of("x", "e").split())
    assert pred.startswith("(x = e OR (x.entity_class = e.entity_class AND ")
    assert " ".join(gq.canonical_of("x").split()) + " = e" in pred


def test_link_members_binds_only_link_edges_into_the_canonical():
    frag = " ".join(gq.link_members("e", "x").split())
    assert "MATCH (x:Entity)-[:SAME_AS {mode: 'link'}]->(e)" in frag and "x <> e" in frag


def test_same_as_cypher_reads_the_canonical_side_as_member_role():
    s = Recorder(lambda c, p: [{"id": "c1", "same_as": [{"_id": "m1", "name": "x", "same_as_role": "member"}]}])
    out = gq.same_as_links(s, ["c1"])
    flat = " ".join(s.calls[0][0].split())
    assert "-[r:SAME_AS]-" in flat                                    # undirected: the canonical sees members
    assert "CASE WHEN startNode(r) = e THEN 'canonical' ELSE 'member' END" in flat
    assert out["c1"][0]["same_as_role"] == "member"


def test_entity_listing_all_total_counts_one_canonical_for_two_members(monkeypatch):
    seen = []
    monkeypatch.setattr(gq, "_run_read_query", lambda c, p: seen.append(c) or ([{"total": 1}] if "count(DISTINCT n)" in c else []))
    out = gq.entity_listing("bank", count_all=True)
    assert out["total_entities"] == 1
    count_cypher = next(c for c in seen if "count(DISTINCT n)" in c)
    assert " ".join(gq.member_hidden("n").split()) in " ".join(count_cypher.split())


def test_a_member_whose_canonical_is_out_of_scope_stays_as_itself():
    # the target must satisfy the scope fragment, so a canonical outside $domains is no target:
    # member_hidden is false for the member (it shows) and canonical_of falls back to the member
    frag = gq.canonical_of("e")
    assert gq.domain_predicate("_sa_t") in frag and frag.rstrip().endswith(", e)")
    assert gq.member_hidden("e").startswith("NOT EXISTS { MATCH (e)-[:SAME_AS {mode: 'link'}]->(_sa_t:Entity)")


def test_tables_assemble_joins_member_mentions_to_the_canonical_fact():
    from artmind.mart.tables import assemble
    from artmind.mart.declaration import load_declaration  # noqa: F401
    import types

    decl = types.SimpleNamespace(
        person=types.SimpleNamespace(entity_class="PERSON", from_properties={}, same_chunk=False, collectives={}),
        place=types.SimpleNamespace(entity_class="PLACE", from_properties={}, same_chunk=False, collectives={}),
        type=types.SimpleNamespace(family_by_name=lambda n: None, family_of=lambda v: None),
        home_city=None, away_place_types=(), same_chunk=None)
    happenings = [{"key": "count|ASSESSMENT|bank", "name": "count", "class": "ASSESSMENT", "date": "2026-07-02",
                   "precision": "day", "obs": ["o1", "o2"], "chunks": ["c1", "c2"], "docs": ["d1", "d2"]}]
    mentions = [{"id": "o1", "entity_key": "count|ASSESSMENT|bank", "class": "ASSESSMENT", "date": "2026-07-02",
                 "doc_id": "d1"},
                {"id": "o2", "entity_key": "count|ASSESSMENT|bank", "class": "ASSESSMENT", "date": "2026-07-02",
                 "doc_id": "d2"}]   # o2 is the member's, reported under the canonical's key by graph.mentions
    out = assemble(decl, happenings, mentions, [], {}, {}, members={})
    fact_keys = {h["entity_key"] for h in out["fact_happening"]}
    assert {m["entity_key"] for m in out["fact_mention"]} <= fact_keys
    assert out["fact_happening"][0]["mention_count"] == 2


def test_members_pattern_puts_the_length_before_the_property_map():
    # Cypher's grammar: `[:TYPE*0..1 {k: v}]`; `[:TYPE {k: v}*0..1]` is a syntax error (pilot, Neo4j 5).
    pattern = gq.members_pattern("e", "x")
    assert "[:SAME_AS*0..1 {mode: 'link'}]" in pattern
    assert "}*" not in pattern

"""P6 Task 3: roles, derivation and parts in entity rows. Assert on the Cypher sent and the rows built."""
from artmind import brief, graph_query as gq


def test_connection_rows_carry_role_and_derivation():
    q = gq._entity_context_queries()["connections"]
    assert "r.role AS role" in q
    assert "coalesce(r._derivation, 'stated') AS derivation" in q
    assert "r.stated_count AS stated_count" in q and "r.inferred_count AS inferred_count" in q


def test_rank_connections_keeps_role_derivation_and_counts_when_present():
    rows = [
        {"rel_type": "WITH", "direction": "out", "target_id": "p1", "target_name": "Alex",
         "target_class": "PERSON", "observation_count": 2, "doc_count": 1, "role": "who",
         "derivation": "inferred", "stated_count": 1, "inferred_count": 3, "score": 0},
        {"rel_type": "AT", "direction": "out", "target_id": "l1", "target_name": "Club",
         "target_class": "PLACE", "observation_count": 1, "doc_count": 1, "role": None,
         "derivation": None, "score": 0},
    ]
    out = gq._rank_connections(rows, ranked=False, terms=[], anchor_terms=[], rel_types=[],
                               max_connections=10)
    by = {c["target"]["name"]: c for c in out["connections"]}
    assert by["Alex"]["role"] == "who" and by["Alex"]["derivation"] == "inferred"
    assert by["Alex"]["stated_count"] == 1 and by["Alex"]["inferred_count"] == 3
    assert by["Club"]["role"] is None and by["Club"]["derivation"] == "stated"
    assert "stated_count" not in by["Club"]


def test_brief_connection_line_has_role_and_derivation_only():
    line = brief.connection_line({"rel_type": "WITH", "direction": "out", "target": {"id": "p1"},
                                  "role": "who", "derivation": "inferred", "stated_count": 1})
    assert line["role"] == "who" and line["derivation"] == "inferred"
    assert "stated_count" not in line and "inferred_count" not in line


def test_pattern3_and_pattern4_cypher_return_role_derivation_counts():
    for pattern, extra in (("pattern3", {"entityNameList": ["Holmes"]}),
                           ("pattern4", {"entityClass": "PERSON", "entityName": "Holmes"})):
        cypher, _ = gq._pattern_query(pattern, {"domains": ["d"], **extra})
        assert "role: r.role" in cypher
        assert "derivation: coalesce(r._derivation, 'stated')" in cypher
        assert "stated_count: r.stated_count" in cypher and "inferred_count: r.inferred_count" in cypher


def test_pattern6_and_pattern8_cypher_return_role_and_derivation():
    for pattern, extra in (("pattern6", {"entityName1": "A", "entityName2": "B"}),
                           ("pattern8", {"entityClass": "PERSON", "entityName": "A", "offset": 0, "limit": 10})):
        cypher, _ = gq._pattern_query(pattern, {"domains": ["d"], **extra})
        assert "r.role AS role" in cypher
        assert "coalesce(r._derivation, 'stated') AS derivation" in cypher


def test_brief_pattern8_and_part_rows():
    row = {"entityData": {"_id": "e1", "name": "A", "entity_class": "CLAUSE"}, "relType": "X",
           "role": "who", "derivation": "inferred", "relProps": {"observation_count": 1, "doc_count": 1},
           "part": {"number": "4.2", "path": "Terms > 4", "kind": "clause"}}
    out = brief.pattern_row("pattern8", row)
    assert out["role"] == "who" and out["derivation"] == "inferred"
    assert out["part"] == {"number": "4.2", "path": "Terms > 4", "kind": "clause"}


def test_part_place_only_for_part_entities():
    assert gq.part_place({"name": "x"}) is None
    assert gq.part_place({"_part_number": "4.2", "_part_kind": "clause"}) == \
        {"number": "4.2", "path": None, "kind": "clause"}


def test_null_counts_are_dropped_from_pattern_rows(monkeypatch):
    rows3 = [{"entityData": {"name": "H"}, "doc_sources": [], "source_documents": [], "connections": [
        {"rel_type": "K", "role": None, "derivation": "stated",
         "properties": {"observation_count": 1, "doc_count": 1, "stated_count": None, "inferred_count": None}},
        {"rel_type": "K", "role": "who", "derivation": "stated",
         "properties": {"observation_count": 1, "doc_count": 1, "stated_count": 2, "inferred_count": None}}]}]
    monkeypatch.setattr(gq, "_run_read_query", lambda c, p: rows3)
    out = gq.execute_pattern("d", "pattern3", entityNameList=["H"])
    props = [c["properties"] for c in out["rows"][0]["connections"]]
    assert props[0] == {"observation_count": 1, "doc_count": 1}
    assert props[1] == {"observation_count": 1, "doc_count": 1, "stated_count": 2}


def test_hierarchy_via_and_candidates_carry_role():
    q = gq._hierarchy_level_query("down")
    assert "r.role AS role" in q
    import inspect
    assert "r.role AS role" in inspect.getsource(gq.hierarchy_edge_candidates)

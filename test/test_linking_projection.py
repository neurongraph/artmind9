"""RELATES_TO carries a role and a merged derivation (P4a Task 9). Invented names."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _neo4j_recorder import Recorder  # noqa: E402

from artmind import ingest as ing  # noqa: E402
from artmind import projection  # noqa: E402
from artmind.projection import _group_relations  # noqa: E402


def test_group_relations_merges_role_and_derivation():
    rows = [
        {"rel_type": "PARTICIPATES_IN", "other_key": "k1", "doc_id": "d1", "chunk_id": "c1", "role": "who", "derivation": "inferred"},
        {"rel_type": "PARTICIPATES_IN", "other_key": "k1", "doc_id": "d2", "chunk_id": "c2", "role": "who", "derivation": "stated"},
        {"rel_type": "KNOWS", "other_key": "k2", "doc_id": "d1", "chunk_id": "c1"},
    ]
    g = _group_relations(rows)
    p = g[("PARTICIPATES_IN", "k1")]
    assert (p["role"], p["_derivation"], p["stated_count"], p["inferred_count"]) == ("who", "stated", 1, 1)
    k = g[("KNOWS", "k2")]
    assert k["role"] is None and k["_derivation"] is None and k["stated_count"] == 0


def test_inferred_only_and_interpreted():
    g = _group_relations([{"rel_type": "X", "other_key": "k", "derivation": "inferred"}])
    assert g[("X", "k")]["_derivation"] == "inferred"
    g = _group_relations([{"rel_type": "X", "other_key": "k", "derivation": "interpreted"},
                          {"rel_type": "X", "other_key": "k", "derivation": "inferred"}])
    assert g[("X", "k")]["_derivation"] == "interpreted"


def test_role_most_common_ties_by_name():
    rows = [{"rel_type": "X", "other_key": "k", "role": r} for r in ("where", "who", "who")]
    assert _group_relations(rows)[("X", "k")]["role"] == "who"
    rows = [{"rel_type": "X", "other_key": "k", "role": r} for r in ("where", "about")]
    assert _group_relations(rows)[("X", "k")]["role"] == "about"


def test_batch_read_returns_role_and_derivation():
    tx = Recorder()
    projection._relation_groups_batch(tx, [("a", "PERSON", "d")])
    assert len(tx.calls) == 2
    for cypher, _ in tx.calls:
        assert "r.role AS role" in cypher and "r._derivation AS derivation" in cypher


def test_single_read_returns_role_and_derivation():
    tx = Recorder()
    projection._relation_groups(tx, [("a", "PERSON", "d")])
    assert len(tx.calls) == 2
    for cypher, _ in tx.calls:
        assert "r.role AS role" in cypher and "r._derivation AS derivation" in cypher


def test_batch_write_sends_and_sets_role_and_derivation():
    tx = Recorder()
    agg = _group_relations([
        {"rel_type": "X", "other_key": "k", "role": "who", "derivation": "stated"},
        {"rel_type": "X", "other_key": "k", "role": "who", "derivation": "inferred"},
    ])[("X", "k")]
    projection._write_relates_to_batch(tx, [{"src": "a", "tgt": "b", "rel_type": "X", **projection._edge_agg(agg)}])
    (cypher, params), = tx.calls
    for field in ("role", "_derivation", "stated_count", "inferred_count"):
        assert f"r.{field} = row.{field}" in cypher
    row = params["rows"][0]
    assert (row["role"], row["_derivation"], row["stated_count"], row["inferred_count"]) == ("who", "stated", 1, 1)
    assert "interpreted_count" not in cypher


def test_open_mode_per_instance_role_never_reaches_the_edge():
    tx = Recorder()
    agg = _group_relations([{"rel_type": "X", "other_key": "k", "role": "boss", "doc_id": "d", "chunk_id": "c"}])[("X", "k")]
    projection._write_relates_to_batch(tx, [{"src": "a", "tgt": "b", "rel_type": "X", **projection._edge_agg(agg)}])
    assert tx.calls[0][1]["rows"][0]["role"] is None


def test_open_mode_edge_sends_no_role_or_derivation():
    tx = Recorder()
    agg = _group_relations([{"rel_type": "X", "other_key": "k", "doc_id": "d", "chunk_id": "c"}])[("X", "k")]
    row = {"src": "a", "tgt": "b", "rel_type": "X", **projection._edge_agg(agg)}
    projection._write_relates_to_batch(tx, [row])
    row = tx.calls[0][1]["rows"][0]
    assert row["role"] is None and row["_derivation"] is None
    assert row["stated_count"] is None and row["inferred_count"] is None


def test_single_entity_sync_sets_role_and_derivation():
    rows = {
        "outgoing": [{"rel_type": "X", "other_key": "n|C|d", "role": "who", "derivation": "inferred",
                      "doc_id": "d", "chunk_id": "c"}],
    }

    def respond(cypher, params):
        if "MATCH (o:Observation {key: $key})-[r:ASSERTS_RELATION]->" in cypher:
            return rows["outgoing"]
        return []

    tx = Recorder(respond)
    projection._sync_relates_to(tx, [("n", "C", "d")], "eid", {})
    writes = tx.queries_containing("MERGE (e)-[r:RELATES_TO")
    assert len(writes) == 1
    cypher, params = writes[0]
    assert "r.role = $role" in cypher and "r._derivation = $_derivation" in cypher
    assert (params["role"], params["_derivation"], params["stated_count"], params["inferred_count"]) == (
        "who", "inferred", 0, 1)
    assert "interpreted_count" not in params


def test_asserts_relation_receives_role_and_derivation():
    observations, _ = ing._build_observations(
        [{"id": "e1", "name": "Alex", "entity_class": "PERSON", "chunk_id": "c1", "_domain": "pj"},
         {"id": "e2", "name": "Picnic", "entity_class": "ACTIVITY", "chunk_id": "c1", "_domain": "pj"}],
        [{"id": "e1", "properties": {}}, {"id": "e2", "properties": {}}], {},
        {"entity_types": {"PERSON": {"kind": "recurrent", "identity": "name", "properties": {}},
                          "ACTIVITY": {"kind": "occurrent", "identity": "name", "properties": {}}},
         "temporal": {"defaults": {"time_source": "default_ingestion"}}},
        {"id": "d1", "_valid_from": "2024-03-30", "_valid_time_source": "filename"},
    )
    rels = [{"source_name": "Picnic", "target_name": "Alex", "rel_type": "PARTICIPATES_IN", "chunk_id": "c1",
             "role": "who", "_derivation": "stated", "context": "Alex came to the picnic."}]
    tx = Recorder()
    assert ing._write_relation_observations(tx, rels, {"id": "d1"}, observations) == 1
    (_, params), = tx.queries_containing("ASSERTS_RELATION")
    assert params["props"]["role"] == "who"
    assert params["props"]["_derivation"] == "stated"


def _occ(oid, derivation=None):
    obs = {"id": oid, "name": "Picnic~2024-03-30", "entity_class": "OCCASION", "_domain": "d",
           "doc_id": "doc", "chunk_id": "c"}
    if derivation:
        obs["_derivation"] = derivation
    return obs


def test_entity_merges_derivation_and_counts():
    props = projection.merge_observations(
        [_occ("a", "stated"), _occ("b", "inferred"), _occ("c", "interpreted")])["props"]
    assert (props["_derivation"], props["stated_count"], props["inferred_count"]) == ("stated", 1, 1)


def test_entity_all_inferred_and_interpreted():
    props = projection.merge_observations([_occ("a", "inferred"), _occ("b", "inferred")])["props"]
    assert (props["_derivation"], props["stated_count"], props["inferred_count"]) == ("inferred", 0, 2)
    props = projection.merge_observations([_occ("a", "interpreted"), _occ("b", "inferred")])["props"]
    assert props["_derivation"] == "interpreted"


def test_entity_without_derivation_has_no_keys():
    props = projection.merge_observations([_occ("a"), _occ("b")])["props"]
    for key in ("_derivation", "stated_count", "inferred_count"):
        assert key not in props


def test_entity_write_removes_stale_derivation_keys_when_absent():
    """The write REMOVEs every key not in `keep`, so an entity that left linking mode loses them."""
    props = projection.merge_observations([_occ("a"), _occ("b")])["props"]
    keep = list(props.keys()) + list(projection._PRESERVED_ENTITY_KEYS)
    for key in ("_derivation", "stated_count", "inferred_count"):
        assert key not in keep

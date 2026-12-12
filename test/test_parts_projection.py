"""Parts and HAS_MEMBER reach the graph (P5a Task 7). Invented text only; asserts on Cypher and params sent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _neo4j_recorder import Recorder  # noqa: E402

from artmind import ingest as ing  # noqa: E402
from artmind import projection  # noqa: E402
from artmind.projection import _group_relations  # noqa: E402

PART_KEYS = ("_part_kind", "_part_number", "_part_path", "_span_start", "_span_end")


def _part(oid="p1", **extra):
    obs = {"id": oid, "name": "Branch managers may approve loans up to 50,000", "entity_class": "POLICY_PROVISION",
           "canonical_name": "ctl17", "_domain": "lending", "doc_id": "doc", "chunk_id": "c1", "key": "ctl17|POLICY_PROVISION|lending",
           "_key_identity": "ctl17", "type": "approval_threshold", "amount": "£50,000",
           "_part_kind": "numbered_section", "_part_number": "2.1", "_part_path": "2 Approval Limits › 2.1",
           "_span_start": 120, "_span_end": 190}
    obs.update(extra)
    return obs


def test_part_markers_are_not_merged_as_domain_properties():
    props = projection.merge_observations([_part()])["props"]
    assert props["amount"] == "£50,000" and props["type"] == "approval_threshold"
    assert "_key_identity" not in props and "_member_of" not in props
    # the part's place in the body is carried onto the entity by the winner, as a valid-time window is
    assert (props["_part_kind"], props["_part_number"], props["_span_start"], props["_span_end"]) == (
        "numbered_section", "2.1", 120, 190)
    assert props["_part_path"] == "2 Approval Limits › 2.1"


def test_member_marker_is_not_a_property():
    member = _part("m1", _part_kind="item", _member_of="list-key", _key_identity="list-key/item:1")
    member.pop("_part_number")
    props = projection.merge_observations([member])["props"]
    assert "_member_of" not in props and "_key_identity" not in props
    assert props["_part_kind"] == "item" and "_part_number" not in props


def test_entity_write_removes_part_keys_when_absent():
    props = projection.merge_observations([{k: v for k, v in _part().items() if k not in PART_KEYS}])["props"]
    keep = list(props.keys()) + list(projection._PRESERVED_ENTITY_KEYS)
    for key in PART_KEYS:
        assert key not in keep


def test_part_observation_is_written_whole_with_its_markers():
    tx = Recorder()
    obs = _part()
    assert ing._write_observations(tx, [obs], "doc") == 1
    merged = [p for c, p in tx.calls if "Observation" in c and "props" in p or "properties" in p]
    flat = repr(tx.calls)
    for key in ("_key_identity", "_span_start", "_part_path", "_part_kind", "_part_number"):
        assert key in flat
    assert merged


def _has_member(src="l1", tgt="m1", chunk="c1"):
    return {"rel_type": "HAS_MEMBER", "source_id": src, "source_name": "Required documents",
            "target_id": tgt, "target_name": "Proof of identity",
            "source_observation_id": src, "target_observation_id": tgt,
            "chunk_id": chunk, "_derivation": "stated"}


def _observations():
    return [
        _part("l1", name="Required documents", _part_kind="titled_list", key="listk|REQUIRED_DOCUMENTS|lending",
              _key_identity="listk"),
        _part("m1", name="Proof of identity", _part_kind="item", key="listk/item:1|REQUIRED_DOCUMENTS|lending",
              _key_identity="listk/item:1", _member_of="listk"),
    ]


def test_has_member_commits_through_observation_id_endpoints():
    tx = Recorder()
    n = ing._write_relation_observations(tx, [_has_member()], {"id": "doc"}, _observations())
    assert n == 1
    (cypher, params), = tx.queries_containing("ASSERTS_RELATION")
    assert (params["src"], params["tgt"], params["rel_type"]) == ("l1", "m1", "HAS_MEMBER")
    assert params["props"]["_derivation"] == "stated"
    assert "source_observation_id" not in params["props"] and "target_observation_id" not in params["props"]


def test_has_member_to_an_unknown_observation_is_dropped():
    tx = Recorder()
    assert ing._write_relation_observations(tx, [_has_member(tgt="zz")], {"id": "doc"}, _observations()) == 0
    assert tx.calls == []


def test_has_member_projects_as_relates_to_with_rel_type():
    """Declared relationships project as `RELATES_TO {rel_type}`; HAS_MEMBER is no exception."""
    rows = [{"rel_type": "HAS_MEMBER", "other_key": "listk/item:1|REQUIRED_DOCUMENTS|lending", "doc_id": "doc",
             "chunk_id": "c1", "derivation": "stated"}]
    agg = _group_relations(rows)[("HAS_MEMBER", "listk/item:1|REQUIRED_DOCUMENTS|lending")]
    assert agg["_derivation"] == "stated" and agg["stated_count"] == 1
    tx = Recorder()
    projection._write_relates_to_batch(tx, [{"src": "a", "tgt": "b", "rel_type": "HAS_MEMBER",
                                              **projection._edge_agg(agg)}])
    (cypher, params), = tx.calls
    assert "RELATES_TO" in cypher and params["rows"][0]["rel_type"] == "HAS_MEMBER"
    assert params["rows"][0]["_derivation"] == "stated"


def test_recommit_retires_the_prior_versions_parts():
    """A re-commit demotes every observation of the document first; parts whose keys left stay history."""
    tx = Recorder(lambda c, p: [{"n": 3}])
    result = ing._retract_prior_version(tx, "lending", "doc", retired_by="version:2", retired_at="T")
    (cypher, params), = tx.queries_containing("MATCH (o:Observation {doc_id: $doc_id})")
    assert "REMOVE o:Observation SET o:ObservationHistory" in cypher
    assert params == {"doc_id": "doc", "now": "T", "by": "version:2"}
    assert result["observations_demoted"] == 3

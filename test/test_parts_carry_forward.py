"""P5a review fixes: a part's version suffix carries forward; retime keeps structure-derived keys."""
from _parts import PART_SCHEMA
from artmind.observations import aggregate_key, key_string, observation_id
from artmind.parts.candidates import candidates
from artmind.parts.keys import assign_keys, prior_titles
from artmind.retime import retime_observations
from artmind.structure import parse

_A = "## 2 Limits\n2.1 Managers approve loans.\n2.2 Other rule.\n"
_B = "## 2 Limits\n2.1 Directors approve loans.\n2.2 Other rule.\n"


def _run(body, prior, version):
    nodes = parse(body)
    c = candidates(nodes, body)
    ks = assign_keys(c, nodes, identifiers={}, doc_identity="D", folder="D", version=version, prior=prior)
    return {x.number: ks[x.n] for x in c if x.number}, c


def _staged(c, ks):
    return [{"name": x.name, "_part_number": x.number, "_key_identity": ks[x.number]} for x in c if x.number]


def test_unchanged_title_v1_to_v2_keeps_the_bare_key():
    k1, c1 = _run(_A, {}, 1)
    k2, _ = _run(_A, prior_titles(_staged(c1, k1)), 2)
    assert k2 == k1 and k2["2.1"] == "D#2.1"


def test_a_version_suffix_carries_forward():
    k1, c1 = _run(_A, {}, 1)
    k2, c2 = _run(_B, prior_titles(_staged(c1, k1)), 2)
    assert k2["2.1"] == "D#2.1@2" and k2["2.2"] == "D#2.2"
    k2b, _ = _run(_B, prior_titles(_staged(c2, k2)), 2)  # reextract of v2
    assert k2b == k2
    k3, _ = _run(_B, prior_titles(_staged(c2, k2)), 3)  # v3, v2's title
    assert k3 == k2
    k3n, _ = _run(_A.replace("Managers", "Officers"), prior_titles(_staged(c2, k2)), 3)
    assert k3n["2.1"] == "D#2.1@3"


def _structure_obs(ident, kind):
    cls = "POLICY_PROVISION"
    return {"id": observation_id("c1", None, cls, "lending", identity=ident), "name": "Managers approve",
            "canonical_name": "Managers approve", "entity_class": cls, "_domain": "lending", "chunk_id": "c1",
            "_key_identity": ident, "_key_source": "part", "_part_kind": kind,
            "key": key_string(aggregate_key(None, cls, "lending", identity=ident))}


def test_retime_keeps_number_path_and_member_keys():
    for ident, kind in (("doc#2.1", "numbered_section"), ("doc@1#2/row:1", "row"), ("doc#2.1/item:3", "item")):
        obs = _structure_obs(ident, kind)
        (out,), _ = retime_observations([obs], {"_valid_from": "2026-01-01"}, PART_SCHEMA, folder_name="doc")
        assert out["key"] == obs["key"] and out["id"] == obs["id"]
        assert out["_key_identity"] == ident


def test_a_backfilled_part_keeps_its_structure_key():
    # backfill re-derives only filled observations through retime_observations
    obs = {**_structure_obs("doc#2.1", "numbered_section"), "threshold": "50000"}
    (out,), _ = retime_observations([obs], {"_valid_from": "2026-01-01"}, PART_SCHEMA, folder_name="doc")
    assert out["key"] == obs["key"] and out["id"] == obs["id"] and out["_key_identity"] == "doc#2.1"

from _parts import POLICY
from artmind.observations import aggregate_key, key_string, observation_id
from artmind.parts.candidates import candidates
from artmind.parts.keys import member_key
from artmind.parts.members import members
from artmind.structure import parse

LIST_IDENTITY = "lending-policy~abc123def456@1#Lending Policy/2 Approval Limits/2.2/Required documents"


def _setup(body=POLICY):
    nodes = parse(body)
    cands = candidates(nodes, body)
    lst = next(c for c in cands if c.kind == "titled_list")
    list_obs = {
        "id": "L1", "key": key_string(aggregate_key(None, "REQUIRED_DOCUMENTS", "lending", identity=LIST_IDENTITY)),
        "name": lst.name, "entity_class": "REQUIRED_DOCUMENTS", "_domain": "lending", "chunk_id": "doc_c1",
        "doc_id": "doc", "doc_version": 1, "_key_identity": LIST_IDENTITY, "type": "x", "description": "d",
    }
    return nodes, lst, list_obs


def test_three_member_nodes_for_a_titled_list():
    nodes, lst, list_obs = _setup()
    member_obs, rels = members(list_obs, lst, nodes, POLICY, [list_obs], folder="lending-policy~abc123def456", version=1)
    assert [o["name"] for o in member_obs] == ["Proof of identity", "Proof of address", "Credit Committee approval"]
    for k, o in enumerate(member_obs, start=1):
        ident = member_key(LIST_IDENTITY, k)
        assert o["_key_identity"] == ident
        assert o["key"] == key_string(aggregate_key(None, "REQUIRED_DOCUMENTS", "lending", identity=ident))
        assert o["id"] == observation_id("doc_c1", None, "REQUIRED_DOCUMENTS", "lending", identity=ident)
        assert o["entity_class"] == "REQUIRED_DOCUMENTS" and o["_part_kind"] == "item"
        assert o["_member_of"] == LIST_IDENTITY and o["chunk_id"] == "doc_c1" and o["doc_id"] == "doc"
        assert POLICY[o["_span_start"]:o["_span_end"]].lstrip("- ").startswith(o["name"])
        assert "type" not in o and "description" not in o
    assert len(rels) == 3
    for rel, o in zip(rels, member_obs):
        assert rel["rel_type"] == "HAS_MEMBER" and rel["_derivation"] == "stated"
        assert rel["source_observation_id"] == "L1" and rel["target_observation_id"] == o["id"]
        assert rel["chunk_id"] == "doc_c1"


def test_item_naming_a_linked_entity_links_to_it():
    body = POLICY.replace("- Credit Committee approval", "- Credit Committee")
    nodes, lst, list_obs = _setup(body)
    role = {"id": "R1", "key": "credit committee|ROLE|lending", "name": "Credit Committee", "entity_class": "ROLE",
            "_vocabulary_id": "v-00000001", "chunk_id": "doc_c1"}
    elsewhere = {"id": "R2", "name": "Proof of address", "entity_class": "ROLE", "_vocabulary_id": "v-00000002",
                 "chunk_id": "doc_c2"}
    unlinked = {"id": "R3", "name": "Proof of identity", "entity_class": "ROLE", "chunk_id": "doc_c1"}
    member_obs, rels = members(list_obs, lst, nodes, body, [list_obs, role, elsewhere, unlinked],
                               folder="f", version=1)
    assert [o["name"] for o in member_obs] == ["Proof of identity", "Proof of address"]
    assert [o["_key_identity"] for o in member_obs] == [member_key(LIST_IDENTITY, 1), member_key(LIST_IDENTITY, 2)]
    assert [(r["source_observation_id"], r["target_observation_id"]) for r in rels] == [
        ("L1", member_obs[0]["id"]), ("L1", member_obs[1]["id"]), ("L1", "R1")]


def test_alias_match_links():
    body = POLICY.replace("- Credit Committee approval", "- CC")
    nodes, lst, list_obs = _setup(body)
    role = {"id": "R1", "name": "Credit Committee", "aliases": ["CC"], "entity_class": "ROLE",
            "_vocabulary_id": "v-1", "chunk_id": "doc_c1"}
    member_obs, rels = members(list_obs, lst, nodes, body, [role], folder="f", version=1)
    assert len(member_obs) == 2 and rels[-1]["target_observation_id"] == "R1"


def test_classified_titled_item_links_instead_of_a_member_node_and_subitems_fold():
    body = "Steps:\n- **Verify** the customer.\n  - check photo id\n  - check address\n- Sign form\n"
    nodes = parse(body)
    cands = candidates(nodes, body)
    lst = next(c for c in cands if c.kind == "titled_list")
    titled = next(c for c in cands if c.kind == "titled_item")
    list_obs = {"id": "L1", "key": "x|REQUIRED_DOCUMENTS|lending", "name": "Steps", "entity_class": "REQUIRED_DOCUMENTS",
                "_domain": "lending", "chunk_id": "c1", "_key_identity": "lk"}
    classified = {"T1": 1}
    item_obs = {"id": "T1", "name": "Verify", "entity_class": "REQUIRED_DOCUMENTS", "chunk_id": "c1"}
    member_obs, rels = members(list_obs, lst, nodes, body, [], folder="f", version=1,
                               classified={titled.node_id: item_obs})
    assert [o["name"] for o in member_obs] == ["Sign form"]       # sub-items fold into their parent
    assert [r["target_observation_id"] for r in rels] == ["T1", member_obs[0]["id"]]
    assert member_obs[0]["_key_identity"] == "lk/item:2"

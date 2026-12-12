"""Clause citations are staged on parts and projected as edges to the cited part (P5b Task 4).
Invented text only; asserts on the Cypher and parameters sent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _neo4j_recorder import Recorder  # noqa: E402
from _parts import CHANGE_NOTE, MSA, PART_SCHEMA  # noqa: E402
from test_linking_extract_kg import run_extract  # noqa: E402,F401

from artmind import projection  # noqa: E402
from artmind.observations import entity_id  # noqa: E402
from artmind.parts import candidates as part_candidates  # noqa: E402
from artmind.structure import parse  # noqa: E402

SCHEMA = {
    **PART_SCHEMA, "domain": "journal",
    "document_entity": {"classes": ["AGREEMENT"]},
    "entity_types": {**PART_SCHEMA["entity_types"], "AGREEMENT": {"identity": "name", "description": "A contract."}},
}


def _classify_all(text):
    def answer(prompt):
        cands = part_candidates.candidates(parse(text), text)
        return [{"p": f"P{c.n}", "class": "POLICY_PROVISION"} for c in cands if c.kind == "numbered_section"
                and c.number and "." in c.number]
    return answer


def _stage(run_extract, text, name):
    return run_extract(text, schema=SCHEMA, parts=_classify_all(text), name=name)


def _by_number(result):
    return {o["_part_number"]: o for o in result.observations if o.get("_part_number")}


def test_staging_a_change_note_stores_cites_on_the_citing_part(run_extract):
    result = _stage(run_extract, CHANGE_NOTE, "cn-12")
    parts = _by_number(result)
    assert parts["1.1"]["_cites"] == ["AMENDS MSA7#12.3"]
    # "Clause 1.1" in 1.2 is internal (the note has a 1.1): the note's own identity
    assert parts["1.2"]["_cites"] == ["REFERS_TO CN12#1.1"]
    assert result.file_result["parts"]["citations"] == {"found": 2, "stored": 2, "unresolved": 0, "no_source": 0}


def test_cites_are_sorted_deduplicated_strings(run_extract):
    result = _stage(run_extract, MSA, "msa-7")
    parts = _by_number(result)
    assert parts["12.1"]["_cites"] == ["REFERS_TO MSA7#12.3"]
    # "Clause 6.1" / "Schedule 2": not this document's parts and no other document in its opening
    assert "_cites" not in parts["1.2"] and "_cites" not in parts["1.1"]
    counts = result.file_result["parts"]["citations"]
    assert counts["stored"] == 1 and counts["unresolved"] == 2 and counts["found"] == 3
    for obs in result.observations:
        if "_cites" in obs:
            assert obs["_cites"] == sorted(set(obs["_cites"])) and all(isinstance(c, str) for c in obs["_cites"])


def test_a_document_without_citations_adds_no_key_or_count(run_extract):
    result = _stage(run_extract, "# Plain\n\n1. ONE\n1.1 Nothing is cited here.\n", "plain")
    assert not any("_cites" in o for o in result.observations)
    assert "citations" not in result.file_result.get("parts", {})


def test_cites_is_never_an_entity_property():
    obs = {"id": "o", "name": "x", "entity_class": "POLICY_PROVISION", "canonical_name": "x", "_domain": "d",
           "doc_id": "doc", "chunk_id": "c", "key": "cn12#1.1|POLICY_PROVISION|d", "_cites": ["AMENDS msa7#12.3"]}
    assert "_cites" not in projection.merge_observations([obs])["props"]


# ── projection ──────────────────────────────────────────────────────────────


class Graph:
    """A tiny graph behind the recorder: the observations with `_cites` and the entities by key."""

    def __init__(self, cite_rows, entities, *, parts=True, declared=()):
        self.parts = parts                # do the observations read back belong to parts?
        self.declared = list(declared)    # raw ASSERTS_RELATION rows (outgoing): src_key, rel_type, other_key
        self.cite_rows = cite_rows        # [{key, cites, domain, doc_id, chunk_id}]
        self.entities = entities          # {entity key string: _id}
        self.tx = Recorder(self.respond)

    def respond(self, cypher, params):
        if "o._cites IS NOT NULL" in cypher:
            roots = set(params["roots"])
            return [r for r in self.cite_rows if r["domain"].split(".")[0] in roots]
        if "-[r:ASSERTS_RELATION]->(t:Observation)" in cypher:
            return [{**r, "doc_id": "d", "chunk_id": "c", "role": "why", "derivation": "stated"}
                    for r in self.declared]
        if "t.key STARTS WITH p.prefix" in cypher:
            out = []
            for p in params["probes"]:
                for key, eid in self.entities.items():
                    if key.startswith(p["prefix"]) and key.split("|")[2].split(".")[0] == p["root"]:
                        out.append({"prefix": p["prefix"], "root": p["root"], "id": eid})
            return out
        if "UNWIND $keys AS key MATCH (o:Observation" in cypher:
            return [{"key": k, "p": {"id": f"o-{k}", "name": k.split("|")[0], "canonical_name": k.split("|")[0],
                                     "entity_class": k.split("|")[1], "_domain": k.split("|")[2], "key": k,
                                     "doc_id": "d", "chunk_id": "c",
                                     **({"_part_kind": "numbered_section"} if self.parts else {})}}
                    for k in params["keys"]]
        return []

    def rebuild(self, keys):
        return projection.rebuild(self.tx, keys, same_as_groups=[])


def _key(text, cls="POLICY_PROVISION", domain="journal"):
    return (text, cls, domain)


def _cite_row(key, *cites, domain="journal"):
    return {"key": key, "cites": list(cites), "domain": domain, "doc_id": "cn", "chunk_id": "cn_0"}


def _edge_writes(tx):
    return [p["rows"] for c, p in tx.calls if "MERGE (e)-[r:RELATES_TO {rel_type: row.rel_type}]->(t)" in c]


def test_stage_msa_then_the_edge_targets_its_12_3_entity_key(run_extract):
    msa = _stage(run_extract, MSA, "msa-7")
    cap = _by_number(msa)["12.3"]
    assert cap["key"] == "msa7#12.3|POLICY_PROVISION|journal"  # `_key_identity` through normalize_identity
    note = _stage(run_extract, CHANGE_NOTE, "cn-12")
    citing = _by_number(note)["1.1"]
    graph = Graph(
        [_cite_row(citing["key"], *citing["_cites"])],
        {cap["key"]: entity_id(tuple(cap["key"].split("|"))), citing["key"]: entity_id(tuple(citing["key"].split("|")))},
    )
    summary = graph.rebuild({tuple(citing["key"].split("|")), tuple(cap["key"].split("|"))})
    (rows,) = _edge_writes(graph.tx)
    edge = next(r for r in rows if r["rel_type"] == "AMENDS")
    assert edge["src"] == entity_id(tuple(citing["key"].split("|")))
    assert edge["tgt"] == entity_id(tuple(cap["key"].split("|")))
    assert (edge["role"], edge["_derivation"], edge["stated_count"], edge["inferred_count"],
            edge["observation_count"]) == (None, "stated", 1, 0, 1)
    assert edge["chunk_ids"] == ["cn_0"] and edge["doc_ids"] == ["cn"]
    assert summary["citations_unresolved"] == 0
    probe = next(p for c, p in graph.tx.calls if "t.key STARTS WITH p.prefix" in c)
    assert probe["probes"] == [{"prefix": "msa7#12.3|", "root": "journal"}]  # one batched query


def test_without_the_cited_document_the_edge_is_absent_and_counted_then_appears():
    citing = "cn12#1.1|POLICY_PROVISION|journal"
    cited = "msa7#12.3|POLICY_PROVISION|journal"
    graph = Graph([_cite_row(citing, "AMENDS MSA7#12.3")], {citing: entity_id(tuple(citing.split("|")))})
    summary = graph.rebuild({tuple(citing.split("|"))})
    assert _edge_writes(graph.tx) == [] or _edge_writes(graph.tx) == [[]]
    assert summary["citations_unresolved"] == 1
    # the cited document is committed later; its rebuild resolves the citation from the other end
    graph.entities[cited] = entity_id(tuple(cited.split("|")))
    graph.tx.calls.clear()
    summary = graph.rebuild({tuple(cited.split("|"))})
    rows = [r for batch in _edge_writes(graph.tx) for r in batch]
    assert [(r["src"], r["tgt"], r["rel_type"]) for r in rows] == [
        (entity_id(tuple(citing.split("|"))), entity_id(tuple(cited.split("|"))), "AMENDS")]
    assert summary["citations_unresolved"] == 0


def test_rerunning_the_rebuild_writes_the_same_edge_again_not_a_new_one():
    citing = "cn12#1.1|POLICY_PROVISION|journal"
    cited = "msa7#12.3|POLICY_PROVISION|journal"
    graph = Graph([_cite_row(citing, "AMENDS MSA7#12.3")],
                  {citing: entity_id(tuple(citing.split("|"))), cited: entity_id(tuple(cited.split("|")))})
    keys = {tuple(citing.split("|")), tuple(cited.split("|"))}
    graph.rebuild(keys)
    first = [r for b in _edge_writes(graph.tx) for r in b]
    graph.tx.calls.clear()
    graph.rebuild(keys)
    second = [r for b in _edge_writes(graph.tx) for r in b]
    assert first == second and len(first) == 1
    # the edge is MERGEd on (src, rel_type, tgt), so a repeat is the same relationship
    assert any("MERGE (e)-[r:RELATES_TO {rel_type: row.rel_type}]->(t)" in c for c, _ in graph.tx.calls)


def test_a_citation_removed_in_a_new_version_leaves_no_edge():
    citing = "cn12#1.1|POLICY_PROVISION|journal"
    cited = "msa7#12.3|POLICY_PROVISION|journal"
    graph = Graph([], {citing: entity_id(tuple(citing.split("|"))), cited: entity_id(tuple(cited.split("|")))})
    graph.rebuild({tuple(citing.split("|")), tuple(cited.split("|"))})
    assert [r for b in _edge_writes(graph.tx) for r in b] == []
    # every RELATES_TO touching a rebuilt entity was deleted first, so the stale edge is gone
    deletes = [c for c, _ in graph.tx.calls if "RELATES_TO]->(:Entity) DELETE r" in c or "(:Entity)-[r:RELATES_TO]->" in c]
    assert deletes


def test_a_citation_into_another_family_member_resolves_and_another_family_does_not():
    citing = "cn12#1.1|POLICY_PROVISION|contracts.change"
    cited = "msa7#12.3|POLICY_PROVISION|contracts.msa"
    other = "msa7#12.3|POLICY_PROVISION|banking"
    graph = Graph([_cite_row(citing, "AMENDS MSA7#12.3", domain="contracts.change")],
                  {cited: "E-cited", other: "E-other", citing: entity_id(tuple(citing.split("|")))})
    graph.rebuild({tuple(citing.split("|"))})
    probe = next(p for c, p in graph.tx.calls if "t.key STARTS WITH p.prefix" in c)
    assert probe["probes"] == [{"prefix": "msa7#12.3|", "root": "contracts"}]
    rows = [r for b in _edge_writes(graph.tx) for r in b]
    assert [r["tgt"] for r in rows] == ["E-cited"]


def test_summary_carries_citations_unresolved_through_the_batches():
    graph = Graph([], {})
    assert graph.rebuild({_key("x#1")})["citations_unresolved"] == 0


def test_a_rebuild_with_no_part_observations_sends_no_citation_query():
    graph = Graph([], {}, parts=False)
    summary = graph.rebuild({_key("x#1", "PERSON")})
    assert not [c for c, _ in graph.tx.calls if "_cites" in c or "t.key STARTS WITH" in c]
    assert summary["citations_unresolved"] == 0


def test_the_citing_read_is_selected_by_the_indexed_domain_before_cites():
    citing = "cn12#1.1|POLICY_PROVISION|contracts.change"
    graph = Graph([_cite_row(citing, "AMENDS MSA7#12.3", domain="contracts.change")],
                  {citing: entity_id(tuple(citing.split("|")))})
    graph.rebuild({tuple(citing.split("|"))})
    cypher = next(c for c, _ in graph.tx.calls if "o._cites IS NOT NULL" in c)
    assert "o._domain = root OR o._domain STARTS WITH root + '.'" in cypher
    assert cypher.index("o._domain") < cypher.index("o._cites") and "split(" not in cypher


def test_a_citation_does_not_overwrite_a_declared_edge_of_the_same_pair_and_type():
    citing = "cn12#1.1|POLICY_PROVISION|journal"
    cited = "msa7#12.3|POLICY_PROVISION|journal"
    graph = Graph([_cite_row(citing, "AMENDS MSA7#12.3")],
                  {citing: entity_id(tuple(citing.split("|"))), cited: entity_id(tuple(cited.split("|")))},
                  declared=[{"src_key": citing, "rel_type": "AMENDS", "other_key": cited}])
    graph.rebuild({tuple(citing.split("|")), tuple(cited.split("|"))})
    rows = [r for b in _edge_writes(graph.tx) for r in b if r["rel_type"] == "AMENDS"]
    assert len(rows) == 1 and rows[0]["role"] == "why"  # the declared edge's, once


def test_a_two_code_file_name_does_not_make_the_cited_document_own(run_extract):
    result = _stage(run_extract, CHANGE_NOTE, "cn-12 to msa-7")
    assert _by_number(result)["1.1"]["_cites"] == ["AMENDS MSA7#12.3"]
    assert _by_number(result)["1.2"]["_cites"][0].startswith("REFERS_TO ")  # still internal


def test_retime_keeps_cites_on_a_part(run_extract):
    from artmind.retime import retime_observations
    result = _stage(run_extract, CHANGE_NOTE, "cn-12")
    part = _by_number(result)["1.1"]
    (after,), _ = retime_observations([part], {"id": "doc", "_valid_from": "2025-01-01", "version": 1}, SCHEMA)
    assert after["_cites"] == ["AMENDS MSA7#12.3"] and after["key"] == part["key"]


def test_vocabulary_rekey_keeps_cites():
    from artmind.vocabulary.model import Entry, Vocabulary
    from artmind.vocabulary.rekey import plan_folder
    part = {"id": "o1", "name": "Clause", "canonical_name": "Clause", "entity_class": "POLICY_PROVISION",
            "_domain": "journal", "chunk_id": "c1", "doc_id": "d", "key": "cn12#1.1|POLICY_PROVISION|journal",
            "_key_identity": "cn12#1.1", "_key_source": "part", "_vocabulary_id": "v-1",
            "_cites": ["AMENDS MSA7#12.3"]}
    vocab = Vocabulary("journal", [Entry("v-1", "Renamed", "POLICY_PROVISION", "accepted")])
    plan = plan_folder([part], [], vocab, scope="d-0123456789")
    (new,) = plan.observations
    assert new["canonical_name"] == "Renamed" and new["_cites"] == ["AMENDS MSA7#12.3"]

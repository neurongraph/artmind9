"""`artmind query part` returns the part (identity, class, type, citations, versions) and trims each
passage to the part's span (plan P5b task 5). Read queries are mocked; the Cypher and params are asserted."""
import pytest

from artmind import graph_query as gq
from artmind import structure

from _parts import MSA, PART_SCHEMA

DOC = {"id": "doc1", "name": "msa.md", "title": "MSA", "path": "contracts/msa.md", "_domain": "lending",
       "status": "current"}
SPLIT = MSA.index("12. LIABILITY")                    # chunk 1 = clauses 1.x, chunk 2 = clause 12
CHUNKS = {"doc1_001": (0, SPLIT), "doc1_002": (SPLIT, len(MSA))}


def _span(number):
    node = next(n for n in structure.parse(MSA) if n.number == number)
    return node.start, node.end


def _passage(chunk_id, seq, text, numbers):
    return {"id": f"{chunk_id}_p{seq:02d}", "chunk_id": chunk_id, "seq": seq, "char_start": 0,
            "char_end": len(text), "section_path": "", "section_number": numbers[0], "section_numbers": numbers,
            "text": text}


def _row(p, total=1):
    lo, hi = CHUNKS[p["chunk_id"]]
    return {"passage": p, "total": total, "chunk_start": lo, "chunk_end": hi, "chunk_len": hi - lo}


P_DEFS = _passage("doc1_001", 1, MSA[:SPLIT], ["1", "1.1", "1.2"])
P_LIAB = _passage("doc1_002", 1, MSA[SPLIT:], ["12", "12.1", "12.3"])


def _obs(number):
    lo, hi = _span(number)
    return {"id": f"o{number}", "key": f"MSA7#{number}", "name": f"Clause {number}", "entity_class": "POLICY_PROVISION",
            "type": "approval_threshold", "_part_number": number, "_part_path": f"12. LIABILITY > {number}",
            "_part_kind": "numbered_section", "_span_start": lo, "_span_end": hi, "amount": 1000000}


@pytest.fixture
def calls(monkeypatch):
    class Sent(list):
        state: dict

    sent = Sent()
    state = {"obs": {}, "relations": [], "versions": [], "passages": [P_LIAB], "offsets": True, "no_entity": False}

    def fake(cypher, params):
        sent.append((cypher, params))
        if "RETURN d.id AS id" in cypher:
            return [DOC]
        if "AS observation" in cypher:
            o = state["obs"].get(params.get("number"))
            if not o:
                return []
            return [{"observation": o, "entity": None if state.get("no_entity") else {"_id": "e1", "key": o["key"], "currency": "GBP", "amount": 5},
                     "entity_id": None if state.get("no_entity") else "e1"}]
        if "RELATES_TO" in cypher:
            return state["relations"]
        if "MATCH (h:ObservationHistory" in cypher:
            return state["versions"]
        if "DocPassage" in cypher and "$splitKey" not in cypher:
            rows = [_row(p, len(state["passages"])) for p in state["passages"]]
            if not state["offsets"]:
                rows = [{**r, "chunk_start": None, "chunk_len": None} for r in rows]
            return rows
        return []

    monkeypatch.setattr(gq, "_run_read_query", fake)
    monkeypatch.setattr(gq, "_part_class_decl", lambda domain, cls: PART_SCHEMA["entity_types"]["POLICY_PROVISION"])
    sent.state = state
    return sent


def test_part_lookup_reads_the_documents_current_observation(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    cypher, params = [c for c in calls if "AS observation" in c[0]][-1]
    assert params == {"docId": "doc1", "number": "12.3"}
    assert "MATCH (o:Observation {doc_id: $docId})" in cypher and "o._part_number = $number" in cypher
    assert "(e:Entity)-[:AGGREGATES]->(o)" in cypher
    part = out["part"]
    assert part["key"] == "MSA7#12.3" and part["class"] == "POLICY_PROVISION" and part["type"] == "approval_threshold"
    assert part["family"] == "authority"
    assert part["properties"] == {"amount": 1000000, "currency": "GBP"}      # measure + closed-value only
    assert "span" not in part


def test_path_lookup_takes_the_shallowest_match(calls):
    gq.part_passages(["lending"], "msa.md", path="liability")
    cypher, params = [c for c in calls if "AS observation" in c[0]][-1]
    assert params == {"docId": "doc1", "path": "liability"}
    assert "toLower(o._part_path) CONTAINS toLower($path)" in cypher
    assert "size(coalesce(o._part_path, ''))" in cypher


def test_rows_are_trimmed_to_the_parts_span(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    text = "".join(r["text"] for r in out["rows"])
    assert text.startswith("12.3 Cap on Liability.") and "12.1" not in text and "12. LIABILITY" not in text
    assert text.strip().endswith("£1,000,000.")
    assert out["rows_total"] == 1


def test_a_parent_number_keeps_its_sub_clauses(calls):
    calls.state["obs"]["12"] = _obs("12")
    out = gq.part_passages(["lending"], "msa.md", number="12")
    text = "".join(r["text"] for r in out["rows"])
    assert "12.1 Each party" in text and "12.3 Cap on Liability." in text
    assert "DEFINITIONS" not in text


def test_passages_wholly_outside_the_span_are_dropped(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    calls.state["passages"] = [P_DEFS, P_LIAB]
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    assert [r["chunk_id"] for r in out["rows"]] == ["doc1_002"]
    assert out["rows_total"] == 1 and out["truncated"] is False


def test_offsets_are_chunk_relative_so_the_chunks_start_is_added(calls):
    """A passage in the second chunk starts at 0 of that chunk; the part's span is a body offset."""
    calls.state["obs"]["12.3"] = _obs("12.3")
    assert _span("12.3")[0] > SPLIT and P_LIAB["char_start"] == 0
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    assert out["rows"] and out["rows"][0]["text"].startswith("12.3")


def test_a_passage_without_chunk_offsets_is_kept_whole_with_a_warning(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    calls.state["offsets"] = False
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    assert out["rows"][0]["text"] == MSA[SPLIT:]
    assert any("could not be placed" in w for w in out["warnings"])


def test_citations_members_and_versions(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    calls.state["relations"] = [
        {"outgoing": False, "rel_type": "AMENDS", "name": "Clause 1.1", "key": "CN12#1.1", "number": "1.1",
         "documents": ["cn-12.md"]},
        {"outgoing": True, "rel_type": "REFERS_TO", "name": "Clause 6.1", "key": "MSA7#6.1", "number": "6.1",
         "documents": ["msa.md"]},
        {"outgoing": True, "rel_type": "HAS_MEMBER", "name": "Proof of identity", "key": None, "number": None,
         "documents": []},
    ]
    calls.state["versions"] = [{"doc_id": "doc0", "doc_version": 1, "_retired_at": "2026-01-01T00:00:00+00:00",
                                "title": "Clause 12.3"}]
    part = gq.part_passages(["lending"], "msa.md", number="12.3")["part"]
    assert part["cited_by"] == [{"rel_type": "AMENDS", "name": "Clause 1.1", "number": "1.1", "key": "CN12#1.1",
                                 "documents": ["cn-12.md"]}]
    assert [c["rel_type"] for c in part["cites"]] == ["REFERS_TO"]
    assert part["members"] == ["Proof of identity"]
    assert part["versions"] == [{"doc_id": "doc0", "doc_version": 1, "_retired_at": "2026-01-01T00:00:00+00:00",
                                 "title": "Clause 12.3"}]
    rel_cypher, rel_params = [c for c in calls if "RELATES_TO" in c[0]][-1]
    assert rel_params == {"entityId": "e1", "relTypes": ["HAS_MEMBER", "AMENDS", "REFERS_TO"],
                          "domains": ["lending"]}
    # The aggregating RETURN may sort only by what it projects (Neo4j refused `ORDER BY t._span_start`
    # after `collect(...)`, found on a real graph 2026-12-13).
    ret = rel_cypher[rel_cypher.index("RETURN"):]
    assert "t._span_start AS span_start" in ret and "ORDER BY coalesce(span_start, 0), name" in ret
    ver_cypher, ver_params = [c for c in calls if "MATCH (h:ObservationHistory" in c[0]][-1]
    assert ver_params["key"] == "MSA7#12.3" and ver_params["domains"] == ["lending"]


def test_a_domain_without_parts_returns_todays_payload(calls):
    out = gq.part_passages(["lending"], "msa.md", number="12")
    assert "part" not in out
    assert "".join(r["text"] for r in out["rows"]) == MSA[SPLIT:]       # untrimmed, as before
    assert not any("RELATES_TO" in c for c, _ in calls)


def test_values_come_from_this_documents_observation_not_a_shared_entity(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")          # observation amount 1000000, entity amount 5
    part = gq.part_passages(["lending"], "msa.md", number="12.3")["part"]
    assert part["properties"]["amount"] == 1000000 and part["properties"]["currency"] == "GBP"


def test_relations_and_versions_are_scoped_to_the_domains(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    gq.part_passages(["lending"], "msa.md", number="12.3")
    cypher, params = [c for c in calls if "RELATES_TO" in c[0]][-1]
    assert params["domains"] == ["lending"]
    assert gq.domain_predicate("t") in cypher and gq.domain_predicate("d") in cypher


def test_a_negative_chunk_offset_counts_as_missing(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    orig = gq._run_read_query

    def unanchored(cypher, params):
        rows = orig(cypher, params)
        return [{**r, "chunk_start": -1, "chunk_end": -1} if "passage" in r else r for r in rows]

    calls.state["unanchored"] = unanchored
    gq._run_read_query = unanchored
    try:
        out = gq.part_passages(["lending"], "msa.md", number="12.3")
    finally:
        gq._run_read_query = orig
    assert out["rows"][0]["text"] == MSA[SPLIT:]
    assert any("could not be placed" in w for w in out["warnings"])


def test_a_part_without_an_entity_warns_that_relations_are_not_shown(calls):
    calls.state["obs"]["12.3"] = _obs("12.3")
    calls.state["no_entity"] = True
    out = gq.part_passages(["lending"], "msa.md", number="12.3")
    assert out["part"]["members"] == [] and any("relations are not shown" in w for w in out["warnings"])

"""`artmind query part` (spec 2026-12-10 §9.3): a clause's passages by document and number or path."""
import json

import pytest
from click.testing import CliRunner

from artmind import graph_query as gq
from artmind import passages
from artmind.cli import cli

DOC = {"id": "doc1", "name": "msa.md", "title": "Master Services Agreement", "path": "contracts/msa.md",
       "_domain": "contracts", "status": "current"}
P1 = {"id": "doc1_001_p01", "chunk_id": "doc1_001", "seq": 1, "char_start": 0, "char_end": 10,
      "section_path": "12 Liability", "section_number": "12", "section_numbers": ["12", "12.1"],
      "text": "0123456789"}
P2 = {"id": "doc1_001_p02", "chunk_id": "doc1_001", "seq": 2, "char_start": 6, "char_end": 16,
      "section_path": "12 Liability", "section_number": "12.3", "section_numbers": ["12.3"],
      "text": "6789abcdef"}


@pytest.fixture
def calls(monkeypatch):
    class Sent(list):
        state: dict

    sent = Sent()
    state = {"passages": [P1], "docs": [DOC], "status_row": None, "successor": [], "like": []}

    def fake(cypher, params):
        sent.append((cypher, params))
        if "RETURN d.id AS id" in cypher:              # document lookup
            if params.get("documentName") in ("msa.md", "doc1", "dup", "doc2", "a1"):
                return state["docs"]
            return []
        if "RETURN n.id AS id" in cypher:              # successor lookup
            return state["successor"]
        if "$splitKey" in cypher:                      # why is a section empty
            return [state["status_row"]] if state["status_row"] else []
        if "DocPassage" in cypher:
            return [{"passage": p, "total": len(state["passages"])} for p in state["passages"]]
        if "CONTAINS toLower($fragment)" in cypher:    # closest-name lookups
            return state["like"]
        return []

    monkeypatch.setattr(gq, "_run_read_query", fake)
    sent.state = state
    return sent


def test_by_number_includes_sub_clauses(calls):
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    cypher, params = calls[-1]
    assert params["number"] == "12" and params["docId"] == "doc1"
    assert "any(n IN coalesce(p.section_numbers, []) WHERE n = $number OR n STARTS WITH $number + '.')" in cypher
    assert "ORDER BY coalesce(toInteger(last(split(p.chunk_id, '_'))), 0), p.chunk_id, p.seq" in cypher
    assert out["document"]["id"] == "doc1"
    assert [r["id"] for r in out["rows"]] == ["doc1_001_p01"]
    assert "text" not in out
    assert out["rows"][0]["char_start"] == 0 and out["rows"][0]["char_end"] == 10
    assert out["rows"][0]["text"] == "0123456789"
    assert out["truncated"] is False and out["rows_total"] == 1


def test_trailing_dot_and_blanks_are_stripped(calls):
    gq.part_passages(["contracts"], "msa.md", number=" 12. ")
    assert calls[-1][1]["number"] == "12"
    with pytest.raises(ValueError, match="exactly one"):
        gq.part_passages(["contracts"], "msa.md", number="  ")
    gq.part_passages(["contracts"], "msa.md", number="", path=" liability ")
    assert calls[-1][1]["path"] == "liability"


def test_by_path_fragment_matches_the_passages_section_paths(calls):
    gq.part_passages(["contracts"], "msa.md", path="12 liability")
    cypher, params = calls[-1]
    assert params["path"] == "12 liability"
    assert "any(x IN coalesce(p.section_paths, []) WHERE toLower(x) CONTAINS toLower($path))" in cypher


def test_overlapping_passages_are_joined_without_repeating_text(calls):
    calls.state["passages"] = [P1, P2]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert [r["text"] for r in out["rows"]] == ["0123456789", "abcdef"]
    assert [r["id"] for r in out["rows"]] == ["doc1_001_p01", "doc1_001_p02"]


def test_reattached_table_header_is_trimmed_with_the_overlap(calls):
    chunk = "".join(chr(97 + i % 26) for i in range(150))
    p1 = {**P1, "char_start": 0, "char_end": 100, "text": chunk[0:100]}
    p2 = {**P2, "char_start": 80, "char_end": 150, "text": "|h|\n|-|\n" + chunk[80:150]}
    calls.state["passages"] = [p1, p2]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert "".join(r["text"] for r in out["rows"]) == chunk[0:150]


def test_a_gap_between_passages_of_a_chunk_keeps_a_section_break(calls):
    p1 = {**P1, "char_start": 0, "char_end": 10, "text": "0123456789"}
    p2 = {**P2, "char_start": 14, "char_end": 20, "text": "abcdef"}
    calls.state["passages"] = [p1, p2]
    rows = gq.part_passages(["contracts"], "msa.md", number="12")["rows"]
    assert [r["text"] for r in rows] == ["0123456789", "\n\nabcdef"]


def test_reattached_header_is_kept_on_the_first_passage_of_a_chunk(calls):
    p1 = {**P1, "char_start": 10, "char_end": 16, "text": "|h|\n|-|\nabcdef"}
    p2 = {**P2, "chunk_id": "doc1_002", "char_start": 0, "char_end": 4, "text": "wxyz"}
    calls.state["passages"] = [p1, p2]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert [r["text"] for r in out["rows"]] == ["|h|\n|-|\nabcdef", "wxyz"]


def test_reattached_header_is_dropped_after_an_earlier_passage_of_the_chunk(calls):
    p1 = {**P1, "char_start": 0, "char_end": 10, "text": "0123456789"}
    p2 = {**P2, "char_start": 10, "char_end": 16, "text": "|h|\n|-|\nabcdef"}
    calls.state["passages"] = [p1, p2]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert out["rows"][1]["text"] == "abcdef"


def test_a_part_payload_cut_by_the_output_budget_keeps_row_text(calls, tmp_path):
    import json as _json

    from artmind import result_store

    ps = [{**P1, "id": f"doc1_001_p{i:02d}", "seq": i, "char_start": i * 100, "char_end": i * 100 + 100,
           "text": "x" * 100} for i in range(1, 11)]
    calls.state["passages"] = ps
    payload = gq.part_passages(["contracts"], "msa.md", number="12")
    out, n, shown, handle = result_store.fit(payload, 2500, lambda v: _json.dumps(v), "rows", tmp_path)
    assert handle and 0 < len(out["rows"]) < 10
    assert all(r["text"] == "x" * 100 for r in out["rows"])
    assert out["next"] == f"artmind query page {handle} --from {len(out['rows'])}"
    assert result_store.load(tmp_path, handle)["rows"][-1]["text"] == "x" * 100


def test_sections_present_are_sorted(calls):
    calls.state["passages"] = []
    calls.state["status_row"] = {"total": 4, "current": 4, "sections": ["2", "12", "1"]}
    out = gq.part_passages(["contracts"], "msa.md", number="9")
    assert any("sections present: 1, 2, 12" in w for w in out["warnings"])


def test_passages_of_different_chunks_are_not_trimmed(calls):
    other = {**P2, "chunk_id": "doc1_002", "id": "doc1_002_p01"}
    calls.state["passages"] = [P1, other]
    rows = gq.part_passages(["contracts"], "msa.md", number="12")["rows"]
    assert [r["text"] for r in rows] == ["0123456789", "6789abcdef"]


def test_needs_exactly_one_of_number_or_path(calls):
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md")
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md", number="1", path="x")


def test_unknown_document_names_closest_and_a_next(calls):
    calls.state["like"] = [{"name": "nope_policy.md"}]
    out = gq.part_passages(["contracts"], "nope.md", number="1")
    assert out["rows"] == [] and out["document"] is None
    assert any("no document" in w for w in out["warnings"])
    assert out["closest"] == ["nope_policy.md"]
    assert out["next"] == "artmind query part --domain contracts --document nope_policy.md --number 1 --compact"
    like = [(c, p) for c, p in calls if "$fragment" in c]
    assert like and like[-1][1]["fragment"] == "nope"
    assert not any("DocPassage" in c for c, _ in calls)


def test_ambiguous_document_lists_candidates_with_a_next(calls):
    calls.state["docs"] = [{**DOC, "id": "a1", "path": "contracts/x/msa.md"},
                           {**DOC, "id": "b2", "path": "contracts/y/msa.md"}]
    out = gq.part_passages(["contracts"], "dup", path="liability")
    assert out["document"] is None and out["rows"] == []
    assert [c["id"] for c in out["candidates"]] == ["a1", "b2"]
    assert set(out["candidates"][0]) == {"id", "name", "path", "_domain"}
    assert out["next"] == "artmind query part --domain contracts --document a1 --path liability --compact"
    assert any("more than one" in w for w in out["warnings"])
    assert "LIMIT 11" in calls[0][0]


def test_superseded_document_warns_and_names_the_successor(calls):
    calls.state["docs"] = [{**DOC, "status": "superseded"}]
    calls.state["successor"] = [{"id": "doc2", "name": "msa_v2.md"}]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert out["document"]["status"] == "superseded" and out["document"]["path"] == "contracts/msa.md"
    assert any("superseded" in w for w in out["warnings"])
    assert out["next"] == "artmind query part --domain contracts --document doc2 --number 12 --compact"
    assert "EXISTS { MATCH (n)-[:SUPERSEDES]->(d) WHERE (n:Document OR n:DocumentHistory) }" in calls[0][0]


def test_a_document_superseded_at_document_scope_still_returns_its_passages(calls):
    calls.state["docs"] = [{**DOC, "status": "superseded", "retired": True}]
    calls.state["successor"] = [{"id": "doc2", "name": "msa_v2.md"}]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert out["document"]["status"] == "superseded" and out["document"]["retired"] is True
    assert [r["id"] for r in out["rows"]] == ["doc1_001_p01"]
    lookup = calls[0][0]
    assert "d:Document OR d:DocumentHistory" in lookup and "d:DocumentHistory" in lookup
    cypher, params = [c for c in calls if "DocPassage" in c[0] and "$splitKey" not in c[0]][-1]
    assert "DocPassageHistory" in cypher and params["docId"] == "doc1"
    assert "(p._retired_by = 'retire' OR p._retired_by STARTS WITH 'supersede:')" in cypher
    assert out["next"] == "artmind query part --domain contracts --document doc2 --number 12 --compact"
    assert out["next"] != "artmind query part --domain contracts --document msa.md --number 12 --compact"


def test_a_live_document_is_preferred_over_its_history_twin(calls):
    calls.state["docs"] = [{**DOC, "retired": False}, {**DOC, "id": "old", "status": "superseded", "retired": True}]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert out["document"]["id"] == "doc1" and "candidates" not in out
    cypher, _ = [c for c in calls if "DocPassage" in c[0]][-1]
    assert "DocPassageHistory" not in cypher


def test_a_retired_document_with_no_successor_says_retired(calls):
    calls.state["docs"] = [{**DOC, "status": "retired", "retired": True}]
    out = gq.part_passages(["contracts"], "msa.md", number="12")
    assert any("retired" in w for w in out["warnings"]) and "next" not in out


def test_closest_never_names_the_requested_document(calls):
    calls.state["like"] = [{"name": "nope.md"}, {"name": "nope_v2.md"}]
    out = gq.part_passages(["contracts"], "nope.md", number="1")
    assert out["closest"] == ["nope_v2.md"]
    assert out["next"] == "artmind query part --domain contracts --document nope_v2.md --number 1 --compact"
    calls.state["like"] = [{"name": "NOPE.md"}]
    out = gq.part_passages(["contracts"], "nope.md", number="1")
    assert out["closest"] == [] and "next" not in out


def test_a_supersession_chain_steps_through_retired_middle_links(monkeypatch):
    """A <- B <- C: C replaced B, B replaced A; A and B are retired (history), C is live."""
    replaced_by = {"A": "B", "B": "C"}
    names = {"A": "a.md", "B": "b.md", "C": "c.md"}
    asked = []

    def fake(cypher, params):
        asked.append(cypher)
        if "RETURN d.id AS id" in cypher:
            i = {"a.md": "A", "b.md": "B", "c.md": "C"}.get(params["documentName"], params["documentName"])
            # The status the query computes: a SUPERSEDES edge from a live OR retired document counts.
            assert "(n:Document OR n:DocumentHistory)" in cypher.split("EXISTS")[1].split("}")[0]
            status = "superseded" if i in replaced_by else "current"
            return [{"id": i, "name": names[i], "title": None, "path": names[i], "_domain": "c",
                     "retired": i != "C", "status": status}]
        if "RETURN n.id AS id" in cypher:
            assert "(n:Document OR n:DocumentHistory)" in cypher
            nxt = replaced_by.get(params["docId"])
            return [{"id": nxt, "name": names[nxt]}] if nxt else []
        if "DocPassage" in cypher:
            return [{"passage": P1, "total": 1}]
        return []

    monkeypatch.setattr(gq, "_run_read_query", fake)
    a = gq.part_passages(["c"], "a.md", number="1")
    assert a["document"]["status"] == "superseded" and a["next"].endswith("--document B --number 1 --compact")
    b = gq.part_passages(["c"], "B", number="1")
    assert b["document"]["status"] == "superseded" and b["next"].endswith("--document C --number 1 --compact")
    c = gq.part_passages(["c"], "C", number="1")
    assert c["document"]["status"] == "current" and "next" not in c


def test_empty_retired_document_does_not_advise_re_embedding(calls):
    calls.state["docs"] = [{**DOC, "status": "retired", "retired": True}]
    calls.state["passages"] = []
    calls.state["status_row"] = {"total": 4, "current": 0, "sections": ["1"]}
    out = gq.part_passages(["contracts"], "msa.md", number="9")
    assert not any("embed-passages" in w for w in out["warnings"])
    assert any("keep the cut they had when it was retired" in w for w in out["warnings"])
    assert any("no section 9" in w and "sections present: 1" in w for w in out["warnings"])


def test_empty_result_on_stale_passages_says_to_re_embed(calls):
    calls.state["passages"] = []
    calls.state["status_row"] = {"total": 4, "current": 0, "sections": []}
    out = gq.part_passages(["contracts"], "msa.md", number="9")
    cypher, params = [c for c in calls if "$splitKey" in c[0]][-1]
    assert params["splitKey"] == passages.split_key() and params["docId"] == "doc1"
    assert out["passages_current"] is False
    assert any("predate structure-aware splitting" in w and "ingest embed-passages" in w
               for w in out["warnings"])


def test_empty_result_on_current_passages_lists_the_sections_present(calls):
    calls.state["passages"] = []
    calls.state["status_row"] = {"total": 4, "current": 4, "sections": ["1", "2", "12"]}
    out = gq.part_passages(["contracts"], "msa.md", number="9")
    assert out["passages_current"] is True
    assert any("no section 9" in w and "1, 2, 12" in w for w in out["warnings"])
    assert not any("embed-passages" in w for w in out["warnings"])


def test_cli(calls):
    result = CliRunner().invoke(cli, ["query", "part", "--domain", "contracts", "--document", "msa.md",
                                      "--number", "12", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output.strip().splitlines()[-1])
    assert payload["command"] == "query part"
    assert payload["rows"][0]["section_number"] == "12"


def test_cli_surfaces_the_payload_next(calls):
    calls.state["like"] = [{"name": "nope_policy.md"}]
    result = CliRunner().invoke(cli, ["query", "part", "--domain", "contracts", "--document", "nope.md",
                                      "--number", "1", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output.strip().splitlines()[-1])
    assert payload["next"].startswith("artmind query part") and payload["warnings"]


def test_part_is_a_listing_command():
    from artmind.cli_conventions import LIST_KEY
    assert LIST_KEY["query part"] == "rows"

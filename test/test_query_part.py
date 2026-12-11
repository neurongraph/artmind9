"""`artmind query part` (spec 2026-12-10 §9.3): a clause's passages by document and number or path."""
import json

import pytest
from click.testing import CliRunner

from artmind import graph_query as gq
from artmind.cli import cli

DOC = {"id": "doc1", "name": "msa.md", "title": "Master Services Agreement", "_domain": "contracts"}
P1 = {"id": "doc1_001_p01", "chunk_id": "doc1_001", "seq": 1, "section_path": "12 Liability",
      "section_number": "12", "section_numbers": ["12", "12.1"], "text": "## 12 Liability\n\n12.1 ..."}


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def fake(cypher, params):
        sent.append((cypher, params))
        if "RETURN d.id AS id" in cypher:              # document lookup
            return [DOC] if params.get("documentName") == "msa.md" else []
        if "DocPassage" in cypher:
            return [{"passage": P1}]
        return []                                      # closest-name lookups

    monkeypatch.setattr(gq, "_run_read_query", fake)
    return sent


def test_by_number(calls):
    out = gq.part_passages(["contracts"], "msa.md", number="12.1")
    cypher, params = calls[-1]
    assert params["number"] == "12.1" and params["docId"] == "doc1"
    assert "$number IN p.section_numbers" in cypher
    assert "ORDER BY p.chunk_id, p.seq" in cypher
    assert out["document"]["id"] == "doc1"
    assert [r["id"] for r in out["rows"]] == ["doc1_001_p01"]
    assert out["text"] == P1["text"]


def test_by_path_fragment(calls):
    gq.part_passages(["contracts"], "msa.md", path="12 liability")
    cypher, params = calls[-1]
    assert params["path"] == "12 liability"
    assert "toLower(p.section_path) CONTAINS toLower($path)" in cypher


def test_needs_exactly_one_of_number_or_path(calls):
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md")
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md", number="1", path="x")


def test_unknown_document_returns_no_rows_and_a_warning(calls):
    out = gq.part_passages(["contracts"], "nope.md", number="1")
    assert out["rows"] == [] and out["document"] is None
    assert any("no document" in w for w in out["warnings"])
    assert not any("DocPassage" in c for c, _ in calls)


def test_cli(calls):
    result = CliRunner().invoke(cli, ["query", "part", "--domain", "contracts", "--document", "msa.md",
                                      "--number", "12.1", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output.strip().splitlines()[-1])
    assert payload["command"] == "query part"
    assert payload["rows"][0]["section_number"] == "12"

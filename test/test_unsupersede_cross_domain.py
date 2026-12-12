"""`ingest unsupersede` across domains and by record id (study bug F1)."""
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from _dry_run import WritableRecorder, assert_no_write_cypher
from artmind import curation_records, supersession_records
from artmind.cli import cli

NEWER = {"id": "new-1", "name": "interest_rate_schedule_2026_03.md", "domain": "banking.reference"}
OLDER = {"id": "old-1", "name": "product_pricing_guide_2026.md", "domain": "banking.products"}


def _respond(cypher, params):
    cy = " ".join(cypher.split())
    if "d._domain IN $domains AND d.name IN [$n,$o]" in cy:
        return [{"name": d["name"], "id": d["id"], "domain": d["domain"]} for d in (NEWER, OLDER)
                if d["domain"] in params["domains"]]
    if "NOT (a.id" in cy:
        return [{"n": 0}]
    if "RETURN count(s) AS n" in cy:
        return [{"n": 1}]
    if "d:DocumentHistory AS retired" in cy:
        return [{"id": NEWER["id"], "name": NEWER["name"], "retired": False, "domain": NEWER["domain"]},
                {"id": OLDER["id"], "name": OLDER["name"], "retired": True, "domain": OLDER["domain"]}]
    if "RETURN DISTINCT o.key AS key" in cy:
        return []
    if "count(o) AS n" in cy or "count(x) AS n" in cy:
        return [{"n": 0}]
    return []


@pytest.fixture()
def world(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "CURATION_DIR", tmp_path / "curation")
    monkeypatch.setattr(paths, "TOPICS_DIR", tmp_path / "_Topics")
    rid = supersession_records.record_id(NEWER["id"], OLDER["id"], "document")
    curation_records.write_record(supersession_records.NAME, {
        "id": rid, "newer_doc_id": NEWER["id"], "older_doc_id": OLDER["id"], "scope": "document"})
    recorder = WritableRecorder(_respond)
    restored = []
    with patch("artmind.graph_query.read_session", return_value=recorder), \
         patch("artmind.graph_query.neo4j_session", return_value=recorder), \
         patch("artmind.temporal.neo4j_session", return_value=recorder), \
         patch("artmind.lifecycle.restore_document", side_effect=lambda *a, **k: restored.append(a)):
        yield recorder, restored, rid


def _run(*args):
    return CliRunner().invoke(cli, ["ingest", "unsupersede", *args, "--compact"])


def test_documents_in_two_domains_resolve_with_a_comma_split_domain(world):
    recorder, restored, _ = world
    result = _run("--domain", "banking.products,banking.reference", "--newer", NEWER["name"], "--older", OLDER["name"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert (payload["newer"], payload["older"], payload["removed"]) == ("new-1", "old-1", True)
    (lookup,) = [p for c, p in recorder.calls if "d._domain IN $domains" in c]
    assert lookup["domains"] == ["banking.products", "banking.reference"]
    assert restored == [("old-1", "banking.products")], "restored with the older document's own domain"


def test_one_domain_alone_does_not_find_the_other_document(world):
    result = _run("--domain", "banking.products", "--newer", NEWER["name"], "--older", OLDER["name"])
    assert result.exit_code == 1 and "Could not resolve" in result.output


def test_id_resolves_from_the_record_file_whatever_the_domains(world):
    recorder, restored, rid = world
    result = _run("--id", rid)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert (payload["newer"], payload["older"]) == ("new-1", "old-1")
    assert not [1 for c, _ in recorder.calls if "d._domain IN $domains" in c], "no name lookup by id"
    assert restored == [("old-1", "banking.products")]


def test_id_dry_run_sends_no_write_cypher(world):
    recorder, restored, rid = world
    result = _run("--id", rid, "--dryRun")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["dry_run"] is True
    assert_no_write_cypher(recorder)
    assert restored == []


def test_id_is_exclusive_with_names_and_must_exist(world):
    _, _, rid = world
    both = _run("--id", rid, "--newer", "x")
    assert both.exit_code == 2
    missing = _run("--id", "deadbeef")
    assert missing.exit_code == 1 and "No supersession record" in missing.output


def test_id_without_a_record_file_falls_back_to_the_graph_edge(world, tmp_path):
    recorder, restored, rid = world
    (tmp_path / "curation" / "supersessions" / f"{rid}.json").unlink()
    base = recorder._respond

    def respond(cy, p):
        if "SUPERSEDES {record_id: $id}" in " ".join(cy.split()):
            return [{"newer": "new-1", "older": "old-1", "scope": "document"}]
        return base(cy, p)
    recorder._respond = respond
    result = _run("--id", rid)
    assert result.exit_code == 0, result.output
    edge_query = [p for c, p in recorder.calls if "SUPERSEDES {record_id: $id}" in c]
    assert edge_query == [{"id": rid}] and json.loads(result.stdout)["older"] == "old-1"


def test_unsafe_id_is_a_clean_error_and_id_with_domain_is_a_usage_error(world):
    bad = _run("--id", "../../etc/passwd")
    assert bad.exit_code == 1 and "Traceback" not in bad.output
    mixed = _run("--id", "abc", "--domain", "banking.products")
    assert mixed.exit_code == 2

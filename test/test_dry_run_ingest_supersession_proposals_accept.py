"""`ingest supersession-proposals accept --dryRun`: reads only, writes no record, edge or retirement."""
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from _dry_run import WritableRecorder, assert_effect_shape, assert_no_write_cypher
from artmind import supersession_proposals as sp
from artmind.cli import cli

A = {"id": "old-1", "name": "policy_aml.md", "domain": "banking.risk", "_valid_from": "2026-01-01", "meta": {}}
B = {"id": "new-1", "name": "policy_customer_identification_v2.md", "domain": "banking.risk",
     "_valid_from": "2026-03-01", "meta": {}}


def _respond(cypher, params):
    cy = " ".join(cypher.split())
    if "d.id IN $ids RETURN DISTINCT d.id AS id" in cy:
        return [{"id": "new-1"}, {"id": "old-1"}]
    if "d._valid_precision AS precision" in cy:
        return [{"valid_from": "2026-03-01", "precision": "day"}]
    if "d.id IN $ids RETURN d.id AS id, d.name AS name" in cy:
        return [{"id": "new-1", "name": B["name"]}, {"id": "old-1", "name": A["name"]}]
    if "RETURN DISTINCT o.key AS key" in cy:
        return [{"key": "acme|ORGANISATION|banking.risk"}]
    if "count(o) AS n" in cy:
        return [{"n": 4}]
    if "RETURN count(s) AS n" in cy:
        return [{"n": 0}]
    return []


def test_dry_run_sends_no_write_cypher_and_leaves_the_proposal_open(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "CURATION_DIR", tmp_path / "curation")
    monkeypatch.setattr(paths, "TOPICS_DIR", tmp_path / "_Topics")
    (tmp_path / "_Topics").mkdir()
    pid = sp.propose(A, B, {"aspect": "KYC"}, [], [], "m")["proposed"]
    recorder = WritableRecorder(_respond)
    with patch("artmind.graph_query.read_session", return_value=recorder), \
         patch("artmind.graph_query.neo4j_session", return_value=recorder), \
         patch("artmind.temporal.neo4j_session", return_value=recorder):
        result = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "accept", pid, "--dryRun", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)

    assert_no_write_cypher(recorder)
    assert payload["dry_run"] is True and payload["newer"] == "new-1" and payload["older"] == "old-1"
    assert_effect_shape(payload["effect"])
    assert payload["effect"]["changes"][0]["kind"] == "document_supersede"
    assert sp.curation_records.read_record(sp.NAME, pid)["status"] == "open"
    assert not (tmp_path / "curation" / "supersessions").exists()

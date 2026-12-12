"""Supersession proposals: the adjudicator proposes, a person applies (study bug F2)."""
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from artmind import curation_records, supersession_proposals as sp
from artmind.cli import cli

A = {"id": "doc-a", "name": "policy_aml.md", "domain": "banking.risk", "_valid_from": "2026-01-01", "meta": {}}
B = {"id": "doc-b", "name": "policy_customer_identification_v2.md", "domain": "banking.risk",
     "_valid_from": "2026-03-01", "meta": {}}
VERDICT = {"verdict": "superseded", "aspect": "KYC", "claim_a": "x", "claim_b": "y", "severity": "low"}


@pytest.fixture()
def curation(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "CURATION_DIR", tmp_path / "curation")
    return tmp_path / "curation" / "supersession_proposals"


@pytest.fixture(autouse=True)
def _docs_exist(monkeypatch):
    """accept checks both documents exist; a recorder answering with their ids."""
    from _dry_run import WritableRecorder

    recorder = WritableRecorder(lambda c, p: [{"id": i} for i in p.get("ids", [])])
    with patch("artmind.graph_query.read_session", return_value=recorder):
        yield recorder


def test_propose_writes_one_record_and_redetection_rewrites_nothing(curation):
    first = sp.propose(A, B, VERDICT, [{"text": "e"}], [], "m")
    (path,) = list(curation.glob("*.json"))
    before = path.read_bytes()
    second = sp.propose(A, B, VERDICT, [], [], "other-model")

    assert first["new"] is True and second["new"] is False and first["proposed"] == second["proposed"]
    assert path.read_bytes() == before
    record = json.loads(before)
    assert (record["newer_doc_id"], record["older_doc_id"], record["status"]) == ("doc-b", "doc-a", "open")


def test_a_rejected_proposal_is_never_reopened(curation):
    pid = sp.propose(A, B, VERDICT, [], [], "m")["proposed"]
    sp.reject(pid)
    again = sp.propose(A, B, VERDICT, [], [], "m")
    assert again["status"] == "rejected"
    assert curation_records.read_record(sp.NAME, pid)["status"] == "rejected"


def test_undecided_direction_is_proposed_with_both_names(curation):
    same = {**B, "_valid_from": "2026-01-01"}
    out = sp.propose(A, same, VERDICT, [], [], "m")
    record = curation_records.read_record(sp.NAME, out["proposed"])
    assert record["newer_doc_id"] is None and record["direction_by"] is None
    assert {d["name"] for d in record["documents"]} == {A["name"], B["name"]}


def test_accept_applies_through_apply_supersession_and_marks_accepted(curation):
    pid = sp.propose(A, B, VERDICT, [], [], "m")["proposed"]
    with patch("artmind.temporal.supersession_effect", return_value={"summary": "s"}), \
         patch("artmind.temporal.apply_supersession", return_value={"newer": "doc-b", "older": "doc-a"}) as apply:
        result = sp.accept(pid)
    apply.assert_called_once_with("doc-b", "doc-a", "document", None, detected_by="adjudicator-reviewed")
    assert result["proposal"] == pid
    assert curation_records.read_record(sp.NAME, pid)["status"] == "accepted"


def test_accept_undecided_needs_newer(curation):
    same = {**B, "_valid_from": "2026-01-01"}
    pid = sp.propose(A, same, VERDICT, [], [], "m")["proposed"]
    with patch("artmind.temporal.supersession_effect", return_value={}), \
         patch("artmind.temporal.apply_supersession") as apply:
        result = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "accept", pid])
        assert result.exit_code == 1 and "--newer" in result.output
        apply.assert_not_called()
        apply.return_value = {}
        ok = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "accept", pid, "--newer", B["name"]])
    assert ok.exit_code == 0, ok.output
    apply.assert_called_once_with("doc-b", "doc-a", "document", None, detected_by="adjudicator-reviewed")


def test_list_filters_by_status_and_domain(curation):
    pid = sp.propose(A, B, VERDICT, [], [], "m")["proposed"]
    out = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "list", "--domain", "banking.risk", "--compact"])
    assert out.exit_code == 0, out.output
    assert [r["id"] for r in json.loads(out.stdout)["proposals"]] == [pid]
    none = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "list", "--status", "rejected", "--compact"])
    assert json.loads(none.stdout)["proposals"] == []


def test_list_applied_reads_records_by_detected_by(curation):
    from _dry_run import WritableRecorder

    def respond(cypher, params):
        assert "s.detected_by = 'adjudicator'" in " ".join(cypher.split())
        return [{"newer_id": "n1", "newer": "interest_rate_schedule_2026_03.md", "older_id": "o1",
                 "older": "product_pricing_guide_2026.md", "scope": "document", "effective": "2026-03-01",
                 "newer_domain": "banking.reference", "older_domain": "banking.products", "older_retired": True}]

    recorder = WritableRecorder(respond)
    with patch("artmind.graph_query.read_session", return_value=recorder):
        out = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "list", "--applied", "--compact"])
    assert out.exit_code == 0, out.output
    (row,) = json.loads(out.stdout)["applied"]
    assert row["undo"].startswith("artmind ingest unsupersede --id ") and row["older_retired"] is True


def test_the_id_ignores_direction_so_a_decided_pair_never_reopens_a_rejected_one(curation):
    same = {**B, "_valid_from": "2026-01-01"}
    pid = sp.propose(A, same, VERDICT, [], [], "m")["proposed"]       # undecided
    sp.reject(pid)
    later = sp.propose(A, B, VERDICT, [], [], "m")                    # now decided
    flipped = sp.propose(B, A, VERDICT, [], [], "m")
    assert later["proposed"] == pid == flipped["proposed"] == sp.proposal_id("doc-b", "doc-a")
    assert later["status"] == "rejected" and later["new"] is False


def test_evidence_keeps_ids_not_text(curation):
    out = sp.propose(A, B, VERDICT, [{"id": "c1", "doc_id": "doc-a", "text": "SECRET"}], [], "m")
    record = curation_records.read_record(sp.NAME, out["proposed"])
    assert record["evidence"] == [{"side": "a", "chunk_id": "c1", "doc_id": "doc-a"}]
    assert "SECRET" not in json.dumps(record)


def test_propose_skips_a_pair_a_supersedes_edge_already_links(curation):
    from _dry_run import WritableRecorder

    rec = WritableRecorder(lambda c, p: [{"n": 1}])
    assert "SUPERSEDES" in sp._LINKED
    out = sp.propose(A, B, VERDICT, [], [], "m", session=rec)
    assert out == {"proposed": None, "status": "already_superseded", "new": False}
    assert rec.calls[0][1] == {"a": "doc-a", "b": "doc-b"}
    assert not list(curation.glob("*.json")) if curation.exists() else True


def test_accept_names_a_document_that_is_gone(curation):
    from _dry_run import WritableRecorder

    pid = sp.propose(A, B, VERDICT, [], [], "m")["proposed"]
    rec = WritableRecorder(lambda c, p: [{"id": "doc-b"}])
    with patch("artmind.graph_query.read_session", return_value=rec), \
         patch("artmind.temporal.apply_supersession") as apply:
        for extra in ([], ["--dryRun"]):
            result = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "accept", pid, *extra])
            assert result.exit_code == 1 and "policy_aml.md" in result.output
        apply.assert_not_called()


def test_accept_keeps_an_existing_records_detected_by_and_lists_the_proposal_file(curation, tmp_path):
    pid = sp.propose(A, B, VERDICT, [], [], "m")["proposed"]
    curation_records.write_record("supersessions", {
        "id": __import__("artmind.supersession_records", fromlist=["x"]).record_id("doc-b", "doc-a", "document"),
        "detected_by": "manual"})
    with patch("artmind.temporal.supersession_effect", return_value={"summary": "s", "records": ["r1"]}), \
         patch("artmind.temporal.apply_supersession", return_value={}) as apply:
        result = sp.accept(pid)
    assert apply.call_args.kwargs["detected_by"] == "manual"
    assert len(result["effect"]["records"]) == 2 and pid in result["effect"]["records"][1]


def test_list_filters_by_domain_prefix_without_the_graph(curation):
    sp.propose(A, B, VERDICT, [], [], "m")
    assert len(sp.list_proposals("open", ["banking"])) == 1
    assert sp.list_proposals("open", ["bank"]) == []
    assert sp.list_proposals("open", ["banking.products"]) == []


def test_list_applied_returns_the_edges_record_id_and_domains(curation):
    from _dry_run import WritableRecorder

    rec = WritableRecorder(lambda c, p: [{
        "newer_id": "n1", "newer": "a.md", "older_id": "o1", "older": "b.md", "scope": "document",
        "effective": None, "record_id": "edge-rec", "newer_domain": "x.one", "older_domain": "x.two", "older_retired": False}])
    with patch("artmind.graph_query.read_session", return_value=rec):
        (row,) = sp.list_applied()
    assert row["record_id"] == "edge-rec" and row["domains"] == ["x.one", "x.two"]
    assert row["undo"] == "artmind ingest unsupersede --id edge-rec"

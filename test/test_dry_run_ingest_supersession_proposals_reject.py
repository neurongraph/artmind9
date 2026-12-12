"""`ingest supersession-proposals reject --dryRun`: writes nothing."""
import json

from click.testing import CliRunner

from _dry_run import assert_effect_shape
from artmind import supersession_proposals as sp
from artmind.cli import cli

A = {"id": "old-1", "name": "policy_aml.md", "domain": "banking.risk", "_valid_from": "2026-01-01", "meta": {}}
B = {"id": "new-1", "name": "policy_customer_identification_v2.md", "domain": "banking.risk",
     "_valid_from": "2026-03-01", "meta": {}}


def test_dry_run_leaves_the_file_byte_identical(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "CURATION_DIR", tmp_path / "curation")
    pid = sp.propose(A, B, {"aspect": "KYC"}, [], [], "m")["proposed"]
    path = tmp_path / "curation" / "supersession_proposals" / f"{pid}.json"
    before = path.read_bytes()

    result = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "reject", pid, "--dryRun", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)

    assert payload["dry_run"] is True and path.read_bytes() == before
    assert_effect_shape(payload["effect"])
    assert payload["effect"]["changes"][0]["kind"] == "proposal_reject"
    real = CliRunner().invoke(cli, ["ingest", "supersession-proposals", "reject", pid, "--compact"])
    assert real.exit_code == 0 and json.loads(path.read_bytes())["status"] == "rejected"

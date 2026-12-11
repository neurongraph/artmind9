"""`vocabulary rekey --dryRun`: reports the pending rewrite, writes and commits nothing."""
import json
from unittest.mock import MagicMock

from artmind import ingest
from artmind.vocabulary import rekey

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401
from test_vocabulary_cli_rekey import MARA, _obs, linking  # noqa: F401


def test_dry_run_reports_a_pending_rewrite_and_changes_nothing(voc_home, linking):
    folder, commit, rebuild = linking
    seed(voc_home, dict(MARA, name="Mara J. Quill"))  # staging still holds the old canonical name
    staged = (folder / "observations.json").read_text()
    dry = run("rekey", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and dry["command"] == "vocabulary rekey"
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"][0]["kind"] == "staged_observation" and dry["effect"]["changes"][0]["count"] == 1
    assert dry["effect"]["records"] == [str(folder)]
    assert (folder / "observations.json").read_text() == staged
    commit.assert_not_called()
    rebuild.assert_not_called()
    real = run("rekey", "--domain", "journal")
    assert real["effect"] == dry["effect"]
    commit.assert_called_once_with(folder, "journal", defer_rebuild=True)
    assert json.loads((folder / "observations.json").read_text())[0]["canonical_name"] == "Mara J. Quill"


def test_dry_run_does_not_touch_the_failure_record(voc_home, linking, monkeypatch):
    folder, commit, rebuild = linking
    commit.return_value = False
    seed(voc_home, MARA)
    run("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill")
    assert rekey.failed_folders("journal") == ["note~aaa"]
    commit.reset_mock()
    run("rekey", "--domain", "journal", "--dryRun")
    commit.assert_not_called()
    assert rekey.failed_folders("journal") == ["note~aaa"]
    assert ingest.LOGS_DIR == voc_home / "logs"

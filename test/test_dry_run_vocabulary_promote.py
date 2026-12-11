"""`vocabulary promote --dryRun`: names the promotions, writes and commits nothing."""
from artmind.vocabulary import model

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, voc_home  # noqa: F401
from test_vocabulary_promote import _obs_of, _scoped, _stage, linking  # noqa: F401


def test_dry_run_writes_nothing_and_the_real_run_has_the_same_effect(voc_home, linking):
    commit, rebuild = linking
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    staged = (a / "observations.json").read_text()
    dry = run("promote", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and dry["command"] == "vocabulary promote"
    assert_effect_shape(dry["effect"])
    kinds = {c["kind"]: c["count"] for c in dry["effect"]["changes"]}
    assert kinds == {"vocabulary_entry": 1, "staged_observation": 2}
    assert not model.vocabulary_file("journal").exists()
    assert (a / "observations.json").read_text() == staged
    commit.assert_not_called()
    rebuild.assert_not_called()
    real = run("promote", "--domain", "journal")
    assert real["effect"] == dry["effect"]
    assert model.vocabulary_file("journal").exists() and _obs_of(a)[0].get("_vocabulary_id")

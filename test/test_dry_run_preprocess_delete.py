"""`preprocess delete --dryRun`: names the folder, deletes nothing."""
from _dry_run import assert_effect_shape
from _preprocess_cli import draft, pp_home, run  # noqa: F401


def test_dry_run_deletes_nothing_and_matches_the_real_effect(pp_home):
    run("save", "--path", str(draft(pp_home)))
    target = pp_home / "preprocess" / "voice-note"
    dry = run("delete", "voice-note", "--dryRun")
    assert dry["dry_run"] is True and target.is_dir()
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "preprocess_delete", "count": 1, "sample": ["voice-note"]}]
    real = run("delete", "voice-note")
    assert not target.exists() and real["effect"] == dry["effect"]

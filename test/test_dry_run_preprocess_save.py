"""`preprocess save --dryRun`: checks everything, writes nothing; the real run's effect matches."""
from _dry_run import assert_effect_shape
from _preprocess_cli import draft, pp_home, run  # noqa: F401


def test_dry_run_writes_nothing_and_matches_the_real_effect(pp_home):
    d = draft(pp_home)
    dry = run("save", "--path", str(d), "--dryRun")
    assert dry["dry_run"] is True and not (pp_home / "preprocess" / "voice-note").exists()
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "preprocess_save", "count": 1, "sample": ["voice-note"]}]
    assert dry["effect"]["undo"] == "artmind preprocess delete voice-note"
    real = run("save", "--path", str(d))
    assert (pp_home / "preprocess" / "voice-note" / "preprocess.yaml").is_file()
    assert real["effect"] == dry["effect"]


def test_dry_run_applies_the_version_guard(pp_home):
    run("save", "--path", str(draft(pp_home)))
    r = run("save", "--path", str(draft(pp_home, prompt="Changed.\n{text}")), "--dryRun", code=1)
    assert "bump `version`" in r.output

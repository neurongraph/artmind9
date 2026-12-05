"""`preprocess names reject --dryRun`: reports the file, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _preprocess_cli import pp_home, run  # noqa: F401


def test_dry_run_writes_nothing_and_matches_the_real_effect(pp_home):
    f = pp_home / "plan" / "journal.yaml"
    dry = run("names", "reject", "Teodor", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and not f.exists()
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "name_rejection", "count": 1, "sample": ["Teodor"]}]
    real = run("names", "reject", "Teodor", "--domain", "journal")
    assert yaml.safe_load(f.read_text()) == {"name_rejections": ["Teodor"]}
    assert real["effect"] == dry["effect"]

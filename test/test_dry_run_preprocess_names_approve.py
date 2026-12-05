"""`preprocess names approve --dryRun`: reports the file and correction, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _preprocess_cli import pp_home, run  # noqa: F401


def test_dry_run_writes_nothing_and_matches_the_real_effect(pp_home):
    f = pp_home / "plan" / "journal.yaml"
    args = ("names", "approve", "Jonn", "--as", "John", "--class", "person", "--domain", "journal")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and not f.exists()
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "name_correction", "count": 1, "sample": ["Jonn -> John"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    assert dry["next"] == "artmind ingest preprocess --domain journal --dryRun"
    real = run(*args)
    assert yaml.safe_load(f.read_text()) == {"name_corrections": {"PERSON": {"Jonn": "John"}}}
    assert real["effect"] == dry["effect"]


def test_conflict_is_refused_before_writing(pp_home):
    run("names", "approve", "Jonn", "--as", "John", "--class", "PERSON", "--domain", "journal")
    r = run("names", "approve", "John", "--as", "Jon", "--class", "PERSON", "--domain", "journal", "--dryRun", code=1)
    assert "both a heard spelling" in r.output

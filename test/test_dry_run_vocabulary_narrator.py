"""`vocabulary narrator --dryRun`: reports the decision, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Alex Doe", "class": "PERSON", "status": "pending", "documents": 3,
        "source": "proposal", "aliases": ["Alex"]}


def test_dry_run_writes_nothing_and_matches_the_real_effect(voc_home):
    f = seed(voc_home, MARA)
    before = f.read_text()
    args = ("narrator", "--domain", "journal", "--name", "Alex", "--entityClass", "PERSON")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vocabulary_entry", "count": 1,
                                         "sample": ["v-a Alex Doe -> accepted (narrator)"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    real = run(*args)
    entry = yaml.safe_load(f.read_text())["entries"][0]
    assert entry["narrator"] is True and entry["status"] == "accepted"
    assert real["effect"] == dry["effect"]


def test_dry_run_creates_nothing_for_a_new_name(voc_home):
    dry = run("narrator", "--domain", "journal", "--name", "Sam Roe", "--alias", "Sam", "--entityClass", "PERSON",
              "--dryRun")
    assert not (voc_home / "vocabulary" / "journal.yaml").exists()
    assert "created, accepted (narrator)" in dry["effect"]["changes"][0]["sample"][0]

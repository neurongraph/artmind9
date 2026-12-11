"""`vocabulary split --dryRun`: reports the decision, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3,
        "source": "proposal", "aliases": ["MQ"]}


def test_dry_run_writes_nothing_and_matches_the_real_effect(voc_home):
    f = seed(voc_home, MARA)
    before = f.read_text()
    args = ("split", "v-a", "--domain", "journal", "--alias", "MQ", "--name", "Max Quill")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    change = dry["effect"]["changes"][0]
    assert change["kind"] == "vocabulary_entry" and change["count"] == 1
    assert change["sample"][0].startswith("MQ split from v-a Mara Quill as v-")
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    real = run(*args)
    assert yaml.safe_load(f.read_text())["entries"][1]["name"] == "Max Quill"
    assert real["effect"] == dry["effect"]

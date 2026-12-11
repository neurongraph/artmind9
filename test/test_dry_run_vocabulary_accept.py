"""`vocabulary accept --dryRun`: reports the decision, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3,
        "source": "proposal", "proposed_aliases": ["Mum"]}


def test_dry_run_writes_nothing_and_matches_the_real_effect(voc_home):
    f = seed(voc_home, MARA)
    before = f.read_text()
    args = ("accept", "v-a", "--domain", "journal", "--alias", "Mum")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vocabulary_entry", "count": 1,
                                         "sample": ["v-a Mara Quill -> accepted (+ aliases: Mum)"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    real = run(*args)
    assert yaml.safe_load(f.read_text())["entries"][0]["aliases"] == ["Mum"]
    assert real["effect"] == dry["effect"]

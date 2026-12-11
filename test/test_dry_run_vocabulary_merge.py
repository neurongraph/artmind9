"""`vocabulary merge --dryRun`: reports the decision, writes nothing."""
import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3,
        "source": "proposal"}
OTHER = {"id": "v-b", "name": "M. Quill", "class": "PERSON"}


def test_dry_run_writes_nothing_and_matches_the_real_effect(voc_home):
    f = seed(voc_home, MARA, OTHER)
    before = f.read_text()
    args = ("merge", "v-a", "v-b", "--domain", "journal")
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vocabulary_entry", "count": 1,
                                         "sample": ["v-b M. Quill merged into v-a Mara Quill"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    real = run(*args)
    assert len(yaml.safe_load(f.read_text())["entries"]) == 1
    assert real["effect"] == dry["effect"]

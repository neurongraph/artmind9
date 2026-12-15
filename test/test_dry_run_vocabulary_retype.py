"""`vocabulary retype --dryRun`: reports the decision, writes nothing (see also test_vocabulary_type.py)."""
from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

A = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "accepted", "documents": 3, "source": "proposal"}


def test_dry_run_reports_and_writes_nothing(voc_home):
    f = seed(voc_home, A)
    before = f.read_text()
    dry = run("retype", "v-a", "--domain", "journal", "--type", "friend", "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"][0]["sample"] == ["v-a Mara Quill type none -> friend"]
    assert dry["effect"]["records"] == [str(f)]

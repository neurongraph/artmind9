"""`vocabulary batch --dryRun`: reports every decision, writes nothing (see also test_vocabulary_batch.py)."""
import json

import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

A = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3, "source": "proposal"}
B = {"id": "v-b", "name": "Northwind Mills", "class": "ORGANIZATION", "status": "pending", "documents": 2, "source": "proposal"}


def test_dry_run_lists_each_decision_and_writes_nothing(voc_home):
    f = seed(voc_home, A, B)
    before = f.read_text()
    ops = json.dumps([{"action": "accept", "id": "v-a"}, {"action": "reject", "id": "v-b"}])
    dry = run("batch", "--domain", "journal", "--ops", ops, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vocabulary_entry", "count": 2, "sample": [
        "v-a Mara Quill -> accepted", "v-b Northwind Mills -> rejected"]}]
    assert dry["effect"]["records"] == [str(f)] and dry["effect"]["reversible"] is True
    run("batch", "--domain", "journal", "--ops", ops)
    assert [e["status"] for e in yaml.safe_load(f.read_text())["entries"]] == ["accepted", "rejected"]

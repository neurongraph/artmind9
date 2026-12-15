"""`vocabulary batch`: many review decisions as one change. Synthetic names only."""
import json

import yaml

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

A = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "documents": 3, "source": "proposal"}
B = {"id": "v-b", "name": "Northwind Mills", "class": "ORGANIZATION", "status": "pending", "documents": 2, "source": "proposal"}
C = {"id": "v-c", "name": "Mara", "class": "PERSON", "status": "pending", "documents": 1, "source": "proposal"}


def entries(f):
    return {e["id"]: e for e in yaml.safe_load(f.read_text())["entries"]}


def test_dry_run_writes_nothing_and_the_real_run_matches_it(voc_home):
    f = seed(voc_home, A, B, C)
    before = f.read_text()
    ops = json.dumps([{"action": "accept", "id": "v-a"}, {"action": "reject", "id": "v-b"},
                      {"action": "merge", "id": "v-a", "drop_id": "v-c"}])
    args = ("batch", "--domain", "journal", "--ops", ops)
    dry = run(*args, "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    assert dry["requested"] == 3 and dry["refused"] == []
    assert dry["effect"]["changes"][0]["count"] == 3
    real = run(*args)
    e = entries(f)
    assert e["v-a"]["status"] == "accepted" and e["v-b"]["status"] == "rejected" and "v-c" not in e
    assert real["effect"] == dry["effect"]


def test_a_refused_decision_is_skipped_and_listed(voc_home):
    f = seed(voc_home, A, B)
    ops = json.dumps([{"action": "accept", "id": "v-nope"}, {"action": "accept", "id": "v-b"}])
    out = run("batch", "--domain", "journal", "--ops", ops)
    assert [r["id"] for r in out["refused"]] == ["v-nope"] and "refused" in out["warnings"][0]
    assert entries(f)["v-b"]["status"] == "accepted" and entries(f)["v-a"]["status"] == "pending"


def test_decisions_apply_in_order(voc_home):
    f = seed(voc_home, A, B)
    ops = json.dumps([{"action": "rename", "id": "v-a", "name": "Mara Q"}, {"action": "accept", "id": "v-a"}])
    run("batch", "--domain", "journal", "--ops", ops)
    assert entries(f)["v-a"]["name"] == "Mara Q" and entries(f)["v-a"]["status"] == "accepted"


def test_ops_from_a_file(voc_home, tmp_path):
    f = seed(voc_home, A)
    p = tmp_path / "ops.json"
    p.write_text(json.dumps([{"action": "reject", "id": "v-a"}]))
    run("batch", "--domain", "journal", "--ops", f"@{p}")
    assert entries(f)["v-a"]["status"] == "rejected"


def test_merge_target_may_be_named_and_may_be_accepted(voc_home):
    k = {**C, "status": "accepted"}
    f = seed(voc_home, A, k)
    ops = json.dumps([{"action": "merge", "id": "mara", "drop_id": "v-a"}])
    run("batch", "--domain", "journal", "--ops", ops)
    assert "v-a" not in entries(f) and "Mara Quill" in entries(f)["v-c"]["aliases"]


def test_an_ambiguous_merge_name_is_refused(voc_home):
    f = seed(voc_home, A, C, {**C, "id": "v-d", "class": "ORGANIZATION"})
    ops = json.dumps([{"action": "merge", "id": "Mara", "drop_id": "v-a"}])
    run("batch", "--domain", "journal", "--ops", ops, code=1)
    assert "v-a" in entries(f)


def test_a_single_decision_summary_is_text_not_a_list(voc_home):
    seed(voc_home, A)
    out = run("batch", "--domain", "journal", "--ops", json.dumps([{"action": "accept", "id": "v-a"}]), "--dryRun")
    assert out["effect"]["summary"].startswith("v-a Mara Quill -> accepted in ")


def test_reclass_moves_an_entry_and_keeps_its_id_and_status(voc_home):
    f = seed(voc_home, {**B, "status": "accepted", "aliases": ["NW"]})
    run("batch", "--domain", "journal", "--ops", json.dumps([{"action": "reclass", "id": "v-b", "class": "PROJECT"}]))
    e = entries(f)["v-b"]
    assert e["class"] == "PROJECT" and e["status"] == "accepted" and e["aliases"] == ["NW"] and e["documents"] == 2


def test_reclass_refuses_a_same_class_a_bad_name_and_a_taken_name(voc_home):
    f = seed(voc_home, B, {**B, "id": "v-x", "class": "PROJECT"})
    before = f.read_text()
    for op in ({"action": "reclass", "id": "v-b", "class": "ORGANIZATION"},
               {"action": "reclass", "id": "v-b", "class": "project"},
               {"action": "reclass", "id": "v-b", "class": "PROJECT"}):
        run("batch", "--domain", "journal", "--ops", json.dumps([op]), code=1)
    assert f.read_text() == before

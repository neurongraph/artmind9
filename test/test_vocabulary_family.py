"""Dotted children share their family root's vocabulary file (plan P4b review fix A)."""
import json

import pytest

from artmind.vocabulary import model, rekey

from _vocabulary_cli import run, seed, voc_home  # noqa: F401
from test_vocabulary_promote import _obs_of, _scoped, _stage, linking  # noqa: F401
from test_vocabulary_cli_rekey import MARA, _obs

CHILD = "journal.work"


@pytest.fixture
def family(voc_home, linking):
    """A linking root `journal` and linking child `journal.work` with no vocabulary file of its own."""
    schemas = voc_home / "schemas"
    (schemas / f"{CHILD}_schema.yaml").write_text((schemas / "journal_schema.yaml").read_text())
    return linking


def _stage_child(root, folder, *observations):
    d = root / "kg" / CHILD / folder
    d.mkdir(parents=True)
    (d / "document.json").write_text(json.dumps({"id": folder, "name": folder}))
    (d / "observations.json").write_text(json.dumps(list(observations)))
    (d / "relationships.json").write_text("[]")
    return d


def test_list_and_show_on_a_child_read_the_roots_file(voc_home, family):
    seed(voc_home, MARA)
    assert [r["id"] for r in run("list", "--domain", CHILD)["rows"]] == ["v-a"]
    assert run("show", "v-a", "--domain", CHILD)["entry"]["name"] == "Mara Quill"


def test_a_decision_on_a_child_writes_the_roots_file_and_names_it_in_next(voc_home, family):
    root_file = seed(voc_home, MARA)
    out = run("rename", "v-a", "--domain", CHILD, "--name", "Mara J. Quill")
    assert not model.vocabulary_file(CHILD).exists()
    assert model.load("journal").get("v-a").name == "Mara J. Quill"
    assert str(root_file) == out["path"]
    assert "--domain journal " in out["next"] or out["next"].endswith("--domain journal --status pending")


def test_a_decision_on_the_root_rekeys_the_childs_staging_and_rebuilds_each_domain(voc_home, family):
    commit, rebuild = family
    seed(voc_home, MARA)
    root_folder = _stage(voc_home, "note~aaa", _obs("Mara", "Mara Quill", "v-a"))
    child_obs = _obs("Mara", "Mara Quill", "v-a") | {"_domain": CHILD}
    child_folder = _stage_child(voc_home, "note~ccc", child_obs)
    run("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill")
    assert _obs_of(root_folder)[0]["canonical_name"] == "Mara J. Quill"
    assert _obs_of(child_folder)[0]["canonical_name"] == "Mara J. Quill"
    assert sorted(c.args[1] for c in commit.call_args_list) == ["journal", CHILD]
    assert sorted(c.args[0] for c in rebuild.call_args_list) == ["journal", CHILD]


def test_a_child_with_its_own_file_is_left_alone_by_the_roots_decision(voc_home, family):
    commit, _ = family
    seed(voc_home, MARA)
    (voc_home / "vocabulary" / f"{CHILD}.yaml").write_text(
        "format: 1\ndomain: journal.work\nentries: []\n")
    child_folder = _stage_child(voc_home, "note~ccc", _obs("Mara", "Mara Quill", "v-a") | {"_domain": CHILD})
    before = (child_folder / "observations.json").read_text()
    run("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill")
    assert (child_folder / "observations.json").read_text() == before
    assert CHILD not in [c.args[1] for c in commit.call_args_list]


def test_the_dry_run_names_the_childs_folder(voc_home, family):
    seed(voc_home, MARA)
    child_folder = _stage_child(voc_home, "note~ccc", _obs("Mara", "Mara Quill", "v-a") | {"_domain": CHILD})
    dry = run("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill", "--dryRun")
    assert str(child_folder) in dry["effect"]["records"]


def test_rekey_on_the_root_covers_the_child(voc_home, family):
    commit, _ = family
    seed(voc_home, dict(MARA, name="Mara J. Quill"))  # staging holds the old name
    _stage_child(voc_home, "note~ccc", _obs("Mara", "Mara Quill", "v-a") | {"_domain": CHILD})
    out = run("rekey", "--domain", "journal")
    assert out["effect"]["changes"][0]["count"] == 1
    assert [c.args[1] for c in commit.call_args_list] == [CHILD]


def test_promote_on_the_root_also_rekeys_a_childs_known_names(voc_home, family):
    commit, _ = family
    seed(voc_home, dict(MARA, name="Mara J. Quill"))  # the child's staging still holds the old name
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    child_stale = _stage_child(voc_home, "note~ccc", _obs("Mara", "Mara Quill", "v-a") | {"_domain": CHILD})
    child_scoped = _stage_child(voc_home, "note~ddd", _scoped("note~ddd", "Raj") | {"_domain": CHILD})
    run("promote", "--domain", "journal")
    assert [e.name for e in model.load("journal").entries] == ["Mara J. Quill", "Raj"]
    assert _obs_of(child_stale)[0]["canonical_name"] == "Mara J. Quill"
    # a promotion is counted per domain: the child's one scoped "Raj" is not promoted by the root's
    assert _obs_of(child_scoped)[0].get("_scope") == "document"

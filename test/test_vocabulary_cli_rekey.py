"""Review decisions rekey staged observations on a linking domain (plan P4b task 5). Invented names only."""
import json
from unittest.mock import MagicMock

import pytest
import yaml

from artmind import ingest
from artmind.observations import aggregate_key, key_string, observation_id
from artmind.vocabulary import model, rekey, review
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "accepted", "documents": 3,
        "source": "proposal"}


def _obs(name, canonical, vid):
    return {"id": observation_id("c1", canonical, "PERSON", "journal"), "name": name,
            "canonical_name": canonical, "entity_class": "PERSON", "_domain": "journal",
            "chunk_id": "c1", "doc_id": "doc1", "_vocabulary_id": vid,
            "key": key_string(aggregate_key(canonical, "PERSON", "journal"))}


@pytest.fixture
def linking(voc_home, monkeypatch):
    schema = voc_home / "schemas" / "journal_schema.yaml"
    schema.write_text("extraction: linking\n" + schema.read_text())
    monkeypatch.setattr(ingest, "KG_DIR", voc_home / "kg")
    monkeypatch.setattr(ingest, "LOGS_DIR", voc_home / "logs")
    monkeypatch.setattr(rekey, "_refuse_while_worker_runs", lambda: None)
    folder = voc_home / "kg" / "journal" / "note~aaa"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text(json.dumps({"id": "d1", "name": "note"}))
    (folder / "observations.json").write_text(json.dumps([_obs("Mara", "Mara Quill", "v-a")]))
    (folder / "relationships.json").write_text("[]")
    commit, rebuild = MagicMock(return_value=True), MagicMock(return_value={"ok": 1})
    monkeypatch.setattr(ingest, "commit_to_graph", commit)
    monkeypatch.setattr(ingest, "rebuild_projection", rebuild)
    return folder, commit, rebuild


RENAME = ("rename", "v-a", "--domain", "journal", "--name", "Mara J. Quill")


def test_dry_run_counts_observations_and_writes_nothing(voc_home, linking):
    folder, commit, rebuild = linking
    f = seed(voc_home, MARA)
    before, staged = f.read_text(), (folder / "observations.json").read_text()
    dry = run(*RENAME, "--dryRun")
    assert f.read_text() == before and (folder / "observations.json").read_text() == staged
    commit.assert_not_called()
    rebuild.assert_not_called()
    assert_effect_shape(dry["effect"])
    kinds = {c["kind"]: c for c in dry["effect"]["changes"]}
    assert kinds["staged_observation"]["count"] == 1 and kinds["staged_observation"]["sample"]
    assert str(folder) in dry["effect"]["records"] and str(f) in dry["effect"]["records"]
    assert "1 observations" in dry["effect"]["summary"] and "1 documents" in dry["effect"]["summary"]


def test_real_run_commits_the_changed_folder_and_rebuilds_once(voc_home, linking):
    folder, commit, rebuild = linking
    seed(voc_home, MARA)
    dry = run(*RENAME, "--dryRun")
    real = run(*RENAME)
    commit.assert_called_once_with(folder, "journal", defer_rebuild=True)
    rebuild.assert_called_once_with("journal")
    assert json.loads((folder / "observations.json").read_text())[0]["canonical_name"] == "Mara J. Quill"
    assert real["effect"] == dry["effect"] and real["warnings"] == []


def test_accept_without_a_name_change_rekeys_nothing(voc_home, linking):
    folder, commit, rebuild = linking
    seed(voc_home, dict(MARA, status="pending"))
    out = run("accept", "v-a", "--domain", "journal")
    assert [c["kind"] for c in out["effect"]["changes"]] == ["vocabulary_entry"]
    commit.assert_not_called()


def test_an_open_mode_domain_rekeys_nothing(voc_home, monkeypatch):
    schema = voc_home / "schemas" / "journal_schema.yaml"
    schema.write_text("extraction: open\n" + schema.read_text())
    monkeypatch.setattr(ingest, "KG_DIR", voc_home / "kg")
    boom = MagicMock(side_effect=AssertionError("rekeyed"))
    monkeypatch.setattr(rekey, "rekey_domain", boom)
    seed(voc_home, MARA)
    out = run(*RENAME)
    assert [c["kind"] for c in out["effect"]["changes"]] == ["vocabulary_entry"]
    boom.assert_not_called()


def test_a_failed_commit_keeps_the_vocabulary_and_names_the_retry(voc_home, linking):
    folder, commit, rebuild = linking
    commit.return_value = False
    f = seed(voc_home, MARA)
    out = run(*RENAME)
    assert yaml.safe_load(f.read_text())["entries"][0]["name"] == "Mara J. Quill"
    assert any("note~aaa" in w for w in out["warnings"])
    assert out["next"] == "artmind vocabulary rekey --domain journal"
    # the retry: a dry run reports what waits, the real run commits exactly it
    dry = run("rekey", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and dry["effect"]["changes"][0]["sample"] == ["note~aaa"]
    assert dry["warnings"] and "note~aaa" in dry["warnings"][0]
    commit.reset_mock()
    commit.return_value = True
    out = run("rekey", "--domain", "journal")
    commit.assert_called_once_with(folder, "journal", defer_rebuild=True)
    assert rekey.failed_folders("journal") == [] and out["warnings"] == []


def test_rekey_with_nothing_pending_is_a_no_op(voc_home, linking):
    folder, commit, rebuild = linking
    seed(voc_home, MARA)
    out = run("rekey", "--domain", "journal")
    commit.assert_not_called()
    assert out["effect"]["changes"] == []


def test_a_review_command_that_makes_an_alias_conflict_is_refused(voc_home):
    f = seed(voc_home, MARA, {"id": "v-b", "name": "Quill", "class": "PERSON", "status": "accepted",
                              "documents": 1, "source": "proposal"})
    before = f.read_text()
    r = run("accept", "v-a", "--domain", "journal", "--alias", "Quill", code=1)
    assert "Quill" in r.output and f.read_text() == before


def test_alias_conflicts_lists_an_alias_equal_to_another_live_name():
    a = Entry("v-a", "Mara Quill", "PERSON", "accepted", aliases=["Quill"])
    b = Entry("v-b", "quill", "PERSON", "accepted")
    other_class = Entry("v-c", "Quill", "ORGANIZATION", "accepted")
    rejected = Entry("v-d", "Quill", "PERSON", "rejected")
    assert len(model.alias_conflicts(Vocabulary("journal", [a, b]))) == 1
    assert model.alias_conflicts(Vocabulary("journal", [a, other_class])) == []
    assert model.alias_conflicts(Vocabulary("journal", [a, rejected])) == []


def test_merge_and_rename_refuse_a_new_alias_conflict():
    a = Entry("v-a", "Mara Quill", "PERSON", "accepted", aliases=["Mara"])
    b = Entry("v-b", "Tobin Vale", "PERSON", "accepted")
    with pytest.raises(VocabularyError):  # renaming b to a's alias
        review.rename(Vocabulary("journal", [a, b]), "v-b", "Mara")
    keep = Entry("v-k", "Mara Quill", "PERSON", "accepted")
    drop = Entry("v-e", "Mara", "PERSON", "accepted", aliases=["Tobin"])
    third = Entry("v-t", "Tobin", "PERSON", "accepted")
    with pytest.raises(VocabularyError):  # the merged alias "Tobin" equals another entry's name
        review.merge(Vocabulary("journal", [keep, drop, third]), "v-k", "v-e")


def test_an_existing_conflict_does_not_block_an_unrelated_decision():
    a = Entry("v-a", "Mara Quill", "PERSON", "accepted", aliases=["Tobin"])
    t = Entry("v-t", "Tobin", "PERSON", "accepted")
    new, _ = review.accept(Vocabulary("journal", [a, t]), "v-t", aliases=["Tob"])
    assert new.get("v-t").aliases == ["Tob"]


def test_load_for_falls_back_to_the_family_root(voc_home):
    seed(voc_home, MARA)
    assert [e.id for e in model.load_for("journal.work").entries] == ["v-a"]
    own = voc_home / "vocabulary" / "journal.work.yaml"
    own.write_text(yaml.safe_dump({"format": 1, "domain": "journal.work", "entries": []}))
    assert model.load_for("journal.work").entries == []
    assert model.load_for("other.x").entries == []

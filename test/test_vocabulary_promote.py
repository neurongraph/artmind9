"""Promotion of document-scoped names (plan P4b task 6). Invented names only."""
import json
from unittest.mock import MagicMock

import pytest
import yaml

import artmind.ingest as ing
import artmind.worker as worker_module
import paths
from artmind.jobs import _create_job, _get_finalize
from artmind.observations import aggregate_key, key_string, observation_id, scope_token
from artmind.vocabulary import model, promote, rekey
from artmind.vocabulary.model import Entry, Vocabulary

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401

SCHEMA = yaml.safe_load("""\
domain: journal
extraction: linking
entity_types:
  PERSON: {identity: name, description: A person.}
  ORGANIZATION: {identity: name, admit: always, description: An organisation.}
""")


def _scoped(folder, name, cls="PERSON", chunk="c1", **extra):
    scope = scope_token(folder)
    o = {"id": observation_id(f"{folder}_{chunk}", name, cls, "journal", scope=scope), "name": name,
         "canonical_name": name, "entity_class": cls, "_domain": "journal", "_scope": "document",
         "chunk_id": f"{folder}_{chunk}", "doc_id": folder,
         "key": key_string(aggregate_key(name, cls, "journal", scope=scope))}
    o.update(extra)
    return o


def _stage(root, folder, *observations):
    d = root / "kg" / "journal" / folder
    d.mkdir(parents=True)
    (d / "document.json").write_text(json.dumps({"id": folder, "name": folder}))
    (d / "observations.json").write_text(json.dumps(list(observations)))
    (d / "relationships.json").write_text("[]")
    return d


@pytest.fixture
def linking(voc_home, monkeypatch):
    schema = voc_home / "schemas" / "journal_schema.yaml"
    schema.write_text("extraction: linking\n" + schema.read_text())
    monkeypatch.setattr(ing, "KG_DIR", voc_home / "kg")
    monkeypatch.setattr(ing, "LOGS_DIR", voc_home / "logs")
    monkeypatch.setattr(rekey, "_refuse_while_worker_runs", lambda: None)
    commit, rebuild = MagicMock(return_value=True), MagicMock(return_value={"ok": 1})
    monkeypatch.setattr(ing, "commit_to_graph", commit)
    monkeypatch.setattr(ing, "rebuild_projection", rebuild)
    return commit, rebuild


def _obs_of(folder):
    return json.loads((folder / "observations.json").read_text())


def test_a_name_in_two_documents_becomes_one_pending_entry(voc_home, linking):
    commit, rebuild = linking
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    b = _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    out = run("promote", "--domain", "journal")
    vocab = model.load("journal")
    assert [(e.name, e.status, e.source, e.documents) for e in vocab.entries] == [("Raj", "pending", "promotion", 2)]
    eid = vocab.entries[0].id
    for folder in (a, b):
        (o,) = _obs_of(folder)
        assert o["_vocabulary_id"] == eid and "_scope" not in o
        assert o["key"] == key_string(aggregate_key("Raj", "PERSON", "journal"))
    assert commit.call_count == 2 and rebuild.call_count == 1  # the CLI rebuilds once
    assert out["promotions"][0]["name"] == "Raj" and out["effect"]["changes"][0]["kind"] == "vocabulary_entry"


def test_one_document_alone_promotes_nothing_unless_the_class_admits_always(voc_home, linking):
    commit, rebuild = linking
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"), _scoped("note~aaa", "Acme Ltd", "ORGANIZATION"))
    out = run("promote", "--domain", "journal")
    vocab = model.load("journal")
    assert [(e.name, e.entity_class) for e in vocab.entries] == [("Acme Ltd", "ORGANIZATION")]
    scoped = [o for o in _obs_of(a) if o.get("_scope") == "document"]
    assert [o["name"] for o in scoped] == ["Raj"]
    assert out["promotions"][0]["documents"] == 1


def test_a_described_or_already_linked_mention_is_not_counted(voc_home, linking):
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj", _described=True))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj", _described=True))
    out = run("promote", "--domain", "journal")
    assert out["promotions"] == [] and not model.vocabulary_file("journal").exists()


def test_a_rejected_form_is_never_promoted(voc_home, linking):
    commit, _ = linking
    f = seed(voc_home, {"id": "v-r", "name": "Raj", "class": "PERSON", "status": "rejected", "documents": 2,
                        "source": "proposal"})
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    before = f.read_text()
    out = run("promote", "--domain", "journal")
    assert out["promotions"] == [] and f.read_text() == before
    assert _obs_of(a)[0]["_scope"] == "document"
    commit.assert_not_called()


def test_a_scoped_name_equal_to_an_alias_joins_that_entry(voc_home, linking):
    commit, _ = linking
    f = seed(voc_home, {"id": "v-m", "name": "Mara Quill", "class": "PERSON", "status": "accepted",
                        "aliases": ["Mazzy"], "documents": 3, "source": "proposal"})
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Mazzy"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Mazzy"))
    out = run("promote", "--domain", "journal")
    assert [e.id for e in model.load("journal").entries] == ["v-m"]  # no new entry
    (o,) = _obs_of(a)
    assert o["_vocabulary_id"] == "v-m" and o["canonical_name"] == "Mara Quill" and "_scope" not in o
    assert out["promotions"][0]["new"] is False
    assert commit.call_count == 2


def test_a_known_name_in_one_document_links_at_once(voc_home, linking):
    commit, _ = linking
    seed(voc_home, {"id": "v-m", "name": "Mara Quill", "class": "PERSON", "status": "accepted",
                    "aliases": ["Mazzy"], "documents": 3, "source": "proposal"})
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Mazzy"))
    out = run("promote", "--domain", "journal")
    (o,) = _obs_of(a)
    assert o["_vocabulary_id"] == "v-m" and "_scope" not in o
    assert out["promotions"][0]["new"] is False
    assert [e.id for e in model.load("journal").entries] == ["v-m"]


def test_a_child_without_its_own_file_saves_into_the_roots_file(voc_home, linking):
    commit, _ = linking
    (voc_home / "schemas" / "journal.work_schema.yaml").write_text(
        "extraction: linking\n" + (voc_home / "schemas" / "journal_schema.yaml").read_text().split("\n", 1)[1])
    root = seed(voc_home, {"id": "v-m", "name": "Mara Quill", "class": "PERSON", "status": "accepted",
                           "documents": 3, "source": "proposal"})
    for name in ("note~aaa", "note~bbb"):
        d = voc_home / "kg" / "journal.work" / name
        d.mkdir(parents=True)
        (d / "document.json").write_text(json.dumps({"id": name}))
        (d / "observations.json").write_text(json.dumps([_scoped(name, "Raj") | {"_domain": "journal.work"}]))
        (d / "relationships.json").write_text("[]")
    done = promote.promote_domain("journal.work", dry_run=False, rebuild=False)
    assert done["new_entries"] == ["Raj"]
    assert not model.vocabulary_file("journal.work").exists()
    assert [e.name for e in model.load("journal").entries] == ["Mara Quill", "Raj"]
    assert done["path"] == str(root)


def test_the_sync_hook_promotes_before_the_rebuild_and_warns(voc_home, linking, monkeypatch, tmp_path):
    from click.testing import CliRunner
    import artmind.cli as cli

    calls: list = []
    monkeypatch.setattr(cli, "ingest_file", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(cli, "kg_work_was_done", lambda r: True)
    monkeypatch.setattr(cli, "load_env", lambda: {})
    monkeypatch.setattr(cli, "resolve_llm_model", lambda env: "m")
    monkeypatch.setattr(promote, "run_hook", lambda d, **kw: calls.append(("promote", d)) or [f"{d}: sample warning"])
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: calls.append(("rebuild", d)) or {})
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("a")
    (docs / "b.md").write_text("b")
    result = CliRunner().invoke(cli.ingest_sync, [str(docs), "--domain", "general", "--compact"])
    assert result.exit_code == 0, result.output
    assert calls == [("promote", "general"), ("rebuild", "general")]
    payload = json.loads([ln for ln in result.stdout.splitlines() if ln.startswith("{")][-1])
    assert payload["warnings"] == ["general: sample warning"]


def test_the_most_common_spelling_names_the_entry(voc_home, linking):
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "raj", chunk="c1"), _scoped("note~aaa", "raj", chunk="c2"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    run("promote", "--domain", "journal")
    assert [e.name for e in model.load("journal").entries] == ["raj"]


def test_find_is_pure(voc_home, linking):
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    found = promote.find("journal", Vocabulary("journal", []), SCHEMA)
    assert [(p.entity_class, p.name, p.documents, p.new) for p in found] == [("PERSON", "Raj", 2, True)]
    assert not model.vocabulary_file("journal").exists()


def test_promoting_twice_changes_nothing_the_second_time(voc_home, linking):
    commit, _ = linking
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    run("promote", "--domain", "journal")
    commit.reset_mock()
    again = run("promote", "--domain", "journal")
    assert again["promotions"] == [] and again["effect"]["changes"] == []
    commit.assert_not_called()


# --- the hooks -----------------------------------------------------------------------------

def test_the_worker_promotes_before_each_rebuild(voc_home, linking, monkeypatch):
    commit, rebuild = linking
    monkeypatch.setattr(paths, "WORKER_PID_FILE", voc_home / "worker.pid")
    monkeypatch.setattr(paths, "DATA_DIR", voc_home / "data")
    calls: list = []
    real = promote.promote_domain

    def spy(domain, **kw):
        calls.append(("promote", domain, kw.get("rebuild"), kw.get("check_worker")))
        return real(domain, **kw)

    monkeypatch.setattr(promote, "promote_domain", spy)
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: calls.append(("rebuild", d)) or {"sweep_errors": []})
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    job_id = _create_job(["/vault/a.md"], domain="journal")
    from artmind.jobs import _add_finalize_domain

    _add_finalize_domain(job_id, "journal")
    worker_module._finalize_job(job_id)
    assert calls == [("promote", "journal", False, False), ("rebuild", "journal")]
    assert commit.call_count == 2 and _get_finalize(job_id)["state"] == "done"


def test_a_failing_promotion_is_reported_and_the_rebuild_still_runs(voc_home, linking, monkeypatch):
    monkeypatch.setattr(paths, "WORKER_PID_FILE", voc_home / "worker.pid")
    monkeypatch.setattr(paths, "DATA_DIR", voc_home / "data")
    rebuilt: list = []
    monkeypatch.setattr(promote, "promote_domain", MagicMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: rebuilt.append(d) or {"sweep_errors": []})
    job_id = _create_job(["/vault/a.md"], domain="journal")
    from artmind.jobs import _add_finalize_domain

    _add_finalize_domain(job_id, "journal")
    worker_module._finalize_job(job_id)  # must not raise
    assert rebuilt == ["journal"]
    fin = _get_finalize(job_id)
    assert fin["state"] == "done" and fin["error"] is None  # a promotion failure is a job warning, not a finalize error
    from artmind.jobs import _get_job_status

    assert _get_job_status(job_id)["warnings"] == ["journal: vocabulary promotion failed: boom"]


def test_the_hook_reports_a_failed_commit(voc_home, linking):
    commit, _ = linking
    commit.return_value = False
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    (warning,) = promote.run_hook("journal")
    assert "commit failed for 2 documents" in warning and "vocabulary rekey --domain journal" in warning


def test_a_retired_document_does_not_count_towards_promotion(voc_home, linking, monkeypatch):
    from artmind import lifecycle_records

    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    monkeypatch.setattr(lifecycle_records, "retired_in_working_tree", lambda doc_id: doc_id == "note~bbb")
    assert promote.find("journal", model.load("journal"), yaml.safe_load(
        (voc_home / "schemas" / "journal_schema.yaml").read_text())) == []


def test_a_name_the_entry_spells_with_a_title_joins_it_not_a_second_entry(voc_home, linking):
    """Mentions group by canonical name (`Wren`); the entry holds the spelling (`Dr. Wren`).
    Promotion must join the entry, not add a same-named one that makes the vocabulary invalid."""
    seed(voc_home, {"id": "v-w", "name": "Dr. Wren", "class": "PERSON", "status": "pending",
                    "documents": 3, "source": "promotion"})
    a = _stage(voc_home, "note~aaa", _scoped("note~aaa", "Dr. Wren", canonical_name="Wren"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Dr. Wren", canonical_name="Wren"))
    out = run("promote", "--domain", "journal")
    assert [e.id for e in model.load("journal").entries] == ["v-w"]
    (o,) = _obs_of(a)
    assert o["_vocabulary_id"] == "v-w" and "_scope" not in o
    assert out["promotions"][0]["new"] is False

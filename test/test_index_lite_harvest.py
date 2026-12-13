"""index_lite harvest (plan T6): stamped baseline notes routed into the vault. Invented notes."""

import os
from pathlib import Path

import pytest

from artmind import frontmatter
from artmind.index_lite import describe, harvest, readme
from artmind.index_lite.config import RootConfig
from artmind.index_lite.run import run_root
from artmind.index_lite.walk import walk_files
from artmind.preprocess.note_output import split_note

NOTE = "---\n_baseline_for: Research/clientA/Supplier notes.md\n_baseline_project: clientA\n---\n# Suppliers\n\nInvented supplier finding.\n"


@pytest.fixture(autouse=True)
def _offline(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(readme, "_readme_llm", lambda m, p: "## Summary\nAn invented project.\n")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "a file")


def _setup(tmp_path, note=NOTE):
    work = tmp_path / "work"
    (work / "clientA" / "_baseline").mkdir(parents=True)
    src = work / "clientA" / "_baseline" / "suppliers.md"
    src.write_text(note)
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    return work, src, vault, RootConfig("work", work, "project")


def _bump(path: Path, text: str) -> None:
    path.write_text(text)
    st = path.stat()
    os.utime(path, (st.st_mtime + 100, st.st_mtime + 100))


def test_a_new_note_goes_to_the_inbox_with_its_stamps_and_is_not_ingested_there(tmp_path):
    from artmind.ingest import collect_ingest_files

    work, src, vault, root = _setup(tmp_path)

    result = run_root(root, vault)

    inbox = vault / "_Inbox" / "Supplier notes.md"
    assert inbox.read_text() == NOTE
    assert result.harvest == [{"source": "clientA/_baseline/suppliers.md", "target": "Research/clientA/Supplier notes.md",
                               "action": "inbox", "dest": "_Inbox/Supplier notes.md"}]
    assert inbox not in collect_ingest_files(vault)


def test_an_unchanged_source_is_skipped(tmp_path):
    work, src, vault, root = _setup(tmp_path)
    run_root(root, vault)

    assert run_root(root, vault).harvest == []


def test_an_unedited_target_is_updated_in_place_after_the_user_filed_it(tmp_path):
    work, src, vault, root = _setup(tmp_path)
    run_root(root, vault)
    target = vault / "Research" / "clientA" / "Supplier notes.md"
    target.parent.mkdir(parents=True)
    (vault / "_Inbox" / "Supplier notes.md").rename(target)
    _bump(src, NOTE.replace("Invented supplier finding.", "Invented supplier finding, revised."))

    result = run_root(root, vault)

    assert [h["action"] for h in result.harvest] == ["update"]
    assert "revised" in target.read_text() and "_baseline_for:" in target.read_text()
    assert not (vault / "_Inbox" / "Supplier notes.md").exists()


def test_an_edited_target_gets_a_candidate_the_ingest_guard_refuses(tmp_path):
    from artmind.ingest import _note_output_guard

    work, src, vault, root = _setup(tmp_path)
    run_root(root, vault)
    target = vault / "Research" / "clientA" / "Supplier notes.md"
    target.parent.mkdir(parents=True)
    (vault / "_Inbox" / "Supplier notes.md").rename(target)
    target.write_text(target.read_text() + "\nMy own addition.\n")
    _bump(src, NOTE.replace("finding.", "finding, revised."))

    result = run_root(root, vault)

    [item] = result.harvest
    assert item["action"] == "candidate" and item["dest"] == "_Inbox/Supplier notes (regenerated).md"
    candidate = vault / item["dest"]
    meta, _, _ = split_note(candidate.read_text())
    assert meta["_regenerated_for"] == "[[Research/clientA/Supplier notes]]"
    assert "My own addition." in target.read_text()
    assert split_note(target.read_text())[0]["_regenerated"] == "[[_Inbox/Supplier notes (regenerated)]]"
    assert _note_output_guard(candidate)["status"] == "skipped"
    assert any("edited since the last harvest" in w for w in result.warnings)


@pytest.mark.parametrize("target", ["../outside.md", "/etc/passwd", "~/x.md", ".artmind/x.md", "_Inbox/x.md", ""])
def test_a_target_outside_the_vault_is_refused(tmp_path, target):
    work, src, vault, root = _setup(tmp_path, NOTE.replace("Research/clientA/Supplier notes.md", target or "''"))

    result = run_root(root, vault)

    assert [h["action"] for h in result.harvest] == ["refused"]
    assert not (vault / "_Inbox").exists()
    assert any("must be a path inside the vault" in w for w in result.warnings)


def test_unknown_stamps_warn_but_the_note_is_harvested(tmp_path):
    work, src, vault, root = _setup(tmp_path, NOTE.replace("_baseline_project", "_baseline_extra: 1\n_baseline_project"))

    result = run_root(root, vault)

    assert [h["action"] for h in result.harvest] == ["inbox"]
    assert any("_baseline_extra" in w for w in result.warnings)


def test_no_harvest_skips_it(tmp_path):
    work, src, vault, root = _setup(tmp_path)

    result = run_root(root, vault, harvest_notes=False)

    assert result.harvest == [] and not (vault / "_Inbox").exists()


def test_the_plan_writes_nothing(tmp_path):
    work, src, vault, root = _setup(tmp_path)

    planned = harvest.plan(work, walk_files(work).files, vault, {})

    assert [i.action for i in planned.items] == ["inbox"] and not (vault / "_Inbox").exists()


def test_a_note_without_stamps_is_left_alone(tmp_path):
    work, src, vault, root = _setup(tmp_path, "# Just a note\n")

    assert run_root(root, vault).harvest == []
    assert frontmatter.read_note(src) == "# Just a note\n"

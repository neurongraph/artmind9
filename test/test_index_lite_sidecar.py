"""index_lite walk + sidecar (plan T2). Invented trees under tmp_path only."""

import os
from pathlib import Path

import pytest

from artmind.index_lite import sidecar as sc
from artmind.index_lite import walk


def _write(path: Path, text: str, mtime: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _tree(root: Path) -> Path:
    _write(root / "Bank" / "statement.txt", "march", 1000)
    _write(root / "Bank" / "~$lock.docx", "lock", 1000)
    _write(root / "notes.md", "hello", 1000)
    _write(root / ".git" / "HEAD", "ref", 1000)
    _write(root / "node_modules" / "x.js", "x", 1000)
    _write(root / "Old" / "draft.bak", "bak", 1000)
    return root


def test_walk_lists_files_sorted_with_default_and_root_ignores(tmp_path):
    root = _tree(tmp_path / "docs")

    walked = walk.walk_files(root, ("*.bak",))

    assert [f.rel for f in walked.files] == ["Bank/statement.txt", "notes.md"]
    assert walked.files[0] == walk.FileStat("Bank/statement.txt", 1000, 5)
    assert walked.vaults_skipped == []


def test_a_nested_vault_is_skipped_with_its_whole_subtree_and_counted(tmp_path):
    root = _tree(tmp_path / "docs")
    nested = root / "MyVault"
    _write(nested / ".artmind" / "vault.yaml", "{}\n")
    _write(nested / "Private" / "secret.md", "private")
    _write(nested / ".artmind" / "data" / "kg.json", "{}")

    walked = walk.walk_files(root)

    assert not any(f.rel.startswith("MyVault") for f in walked.files)
    assert walked.vaults_skipped == ["MyVault"]


def test_a_root_that_is_itself_a_vault_lists_nothing(tmp_path):
    root = tmp_path / "v"
    _write(root / ".artmind" / "vault.yaml", "{}\n")
    _write(root / "note.md", "x")

    assert walk.walk_files(root, ("*.bak",)).files == []


def _record(stat: walk.FileStat, sha: str | None, desc: str = "old") -> sc.FileRecord:
    return sc.FileRecord(stat.rel, stat.mtime, stat.size, sha, desc, "llm")


def test_unchanged_files_are_never_hashed(tmp_path):
    root = _tree(tmp_path / "docs")
    walked = walk.walk_files(root, ("*.bak",)).files
    side = sc.Sidecar(files={f.rel: _record(f, "s") for f in walked})

    def no_hash(rel):
        raise AssertionError(f"hashed {rel}")

    out = sc.classify(walked, side, sha_of=no_hash)

    assert [r.path for r in out.unchanged] == [f.rel for f in walked]
    assert out.to_read == [] and out.gone == []


def test_a_touched_file_keeps_its_description_and_takes_the_new_mtime(tmp_path):
    root = _tree(tmp_path / "docs")
    [stat, other] = walk.walk_files(root, ("*.bak",)).files
    side = sc.Sidecar(files={stat.rel: sc.FileRecord(stat.rel, 1, stat.size, "same", "the March statement", "llm"),
                             other.rel: _record(other, "o")})

    out = sc.classify([stat, other], side, sha_of=lambda rel: "same")

    [touched] = out.touched
    assert (touched.mtime, touched.description, touched.sha256) == (stat.mtime, "the March statement", "same")
    assert out.to_read == []


def test_changed_new_and_gone(tmp_path):
    root = _tree(tmp_path / "docs")
    statement, notes = walk.walk_files(root, ("*.bak",)).files
    side = sc.Sidecar(files={
        statement.rel: sc.FileRecord(statement.rel, 1, 99, "before", "old", "llm"),
        "Removed/gone.pdf": sc.FileRecord("Removed/gone.pdf", 5, 5, "g", "gone", "llm"),
    })

    out = sc.classify([statement, notes], side, sha_of=lambda rel: "after")

    assert out.changed == [statement] and out.new == [notes]
    assert out.shas == {statement.rel: "after"}
    assert [r.path for r in out.gone] == ["Removed/gone.pdf"]


def test_the_dry_run_classifies_without_reading_content(tmp_path):
    root = _tree(tmp_path / "docs")
    statement, notes = walk.walk_files(root, ("*.bak",)).files
    side = sc.Sidecar(files={statement.rel: sc.FileRecord(statement.rel, 1, statement.size, "s", "d", "llm")})

    out = sc.classify([statement, notes], side, sha_of=None)

    assert out.changed == [statement] and out.new == [notes] and out.shas == {}


def test_a_record_never_hashed_counts_as_changed_when_it_moves(tmp_path):
    root = _tree(tmp_path / "docs")
    [statement, _] = walk.walk_files(root, ("*.bak",)).files
    side = sc.Sidecar(files={statement.rel: sc.FileRecord(statement.rel, 1, statement.size, None, None, "name-only")})

    out = sc.classify([statement], side, sha_of=lambda rel: (_ for _ in ()).throw(AssertionError("hashed")))

    assert out.changed == [statement]


def test_sidecar_round_trip(tmp_path):
    side = sc.Sidecar(
        root="docs", mode="files", generated_at="2026-12-13T00:00:00Z",
        files={"a.txt": sc.FileRecord("a.txt", 10, 3, "abc", "A text file", "llm"),
               "b.bin": sc.FileRecord("b.bin", 11, 4, None, None, "name-only", "unsupported type")},
        readmes={"proj": {"path": "proj/README.md", "block_sha256": "x"}},
        harvest={"p/_baseline/n.md": {"source": "p/_baseline/n.md", "sha256": "s", "target": "R/n.md", "harvested_at": "t"}},
    )
    path = tmp_path / "Index" / "docs" / sc.SIDECAR_NAME

    sc.save(path, side)

    assert sc.load(path) == side
    assert path.read_text().startswith("# Written by `artmind index-lite run`")
    assert "sha256" not in path.read_text().split("b.bin")[1].split("readmes")[0]


def test_a_missing_or_corrupt_sidecar_loads_empty(tmp_path):
    assert sc.load(tmp_path / "missing.yaml") == sc.Sidecar()
    bad = tmp_path / "bad.yaml"
    bad.write_text("files: [unclosed\n")
    assert sc.load(bad) == sc.Sidecar()


def test_an_atomic_write_leaves_no_temp_file_when_it_fails(tmp_path, monkeypatch):
    path = tmp_path / "Index" / "docs" / "index.md"

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(sc.os, "replace", fail)
    with pytest.raises(OSError):
        sc.atomic_write_text(path, "text")

    assert list(path.parent.iterdir()) == []


def test_readme_folders_up_to_depth(tmp_path):
    root = tmp_path / "projects"
    _write(root / "alpha" / "README.md", "# Alpha")
    _write(root / "alpha" / "sub" / "README.md", "# not walked")
    _write(root / "group" / "beta" / "README.md", "# Beta")
    _write(root / "group" / "deep" / "x" / "y" / "README.md", "# too deep")
    _write(root / "bare" / "main.py", "print()")
    _write(root / "v" / ".artmind" / "vault.yaml", "{}\n")

    found, skipped = walk.find_readme_folders(root, depth=2)

    assert found == ["alpha", "bare", "group/beta"]
    assert skipped == ["v"]


def test_project_folders_are_the_roots_children_with_files_plus_the_root(tmp_path):
    root = tmp_path / "work"
    _write(root / "clientA" / "slides" / "deck.pptx", "x")
    _write(root / "clientB" / "plan.xlsx", "x")
    _write(root / "loose.txt", "x")
    (root / "empty").mkdir()

    assert walk.project_folders(walk.walk_files(root)) == [".", "clientA", "clientB"]
    assert walk.folder_of("clientA/slides/deck.pptx") == "clientA" and walk.folder_of("loose.txt") == "."

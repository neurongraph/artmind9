"""Work-project baselining end to end (work-baseline plan T3, spec §6): the sequence the
`artmind-baseline` skill promises, driven through the real `index-lite run` CLI. Invented
project, invented notes; routing internals are `test_index_lite_harvest.py`'s job."""

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from artmind import frontmatter
from artmind.cli import cli
from artmind.index_lite import describe, readme
from artmind.preprocess.note_output import split_note

DELIVERABLE = ("## Deliverable\n\nAn invented 12-slide proposal for Client A's procurement team, "
               "presented 2026-11-28.\n\nShipped: `latest/Proposal_v3.pptx`.\n")
NOTE = ("---\n_baseline_for: Research/clienta-q1/Supplier notes.md\n_baseline_project: clienta-q1\n"
        "client: Client A\n---\n# Supplier notes\n\nInvented: about 40 new suppliers a quarter.\n")
TARGET = "Research/clienta-q1/Supplier notes.md"


@pytest.fixture
def flow(tmp_path, monkeypatch):
    import paths

    work = tmp_path / "work"
    project = work / "clienta-q1"
    (project / "latest").mkdir(parents=True)
    (project / "_baseline").mkdir()
    (project / "latest" / "Proposal_v3.pptx").write_bytes(b"invented deck")
    (project / "latest" / "pilot.xlsx").write_bytes(b"invented workbook")
    (project / "README.md").write_text("# Client A Q1\n\nMy own notes on the engagement.\n\n" + DELIVERABLE)
    (project / "_baseline" / "suppliers.md").write_text(NOTE)
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    (vault / ".artmind" / "index_lite.yaml").write_text(
        f"roots:\n  - {{name: work, path: '{work}', mode: project}}\n")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(paths, "ARTMIND_HOME", vault / ".artmind")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "an invented file")
    from artmind.index_lite import convert

    def fake_convert(source, out_dir, *, images):
        md = out_dir / f"{source.stem}.md"
        md.write_text(f"Invented text of {source.name}")
        return md

    monkeypatch.setattr(convert, "_convert", fake_convert)
    monkeypatch.setattr(describe, "text_model", lambda: "m")
    calls = []
    monkeypatch.setattr(readme, "_readme_llm",
                        lambda m, p: calls.append(p) or f"## Summary\nInvented summary {len(calls)}.\n\n## Contents\n- files\n")
    return work, project, vault


def _run(*extra):
    result = CliRunner().invoke(cli, ["index-lite", "run", "--root", "work", *extra, "--compact"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _tree(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def _dry_then_real(vault: Path, work: Path) -> tuple[dict, dict]:
    """A dry run writes nothing anywhere and plans the changes the real run then makes."""
    before = (_tree(vault), _tree(work))
    dry = _run("--dryRun")
    assert (_tree(vault), _tree(work)) == before
    return dry, _run()


def _kinds(payload: dict) -> dict[str, list[str]]:
    return {c["kind"]: c["sample"] for c in payload["effect"]["changes"]}


def _bump(path: Path, text: str) -> None:
    """Rewrite `path` with a later mtime than it had (two edits in one second must still differ)."""
    old = path.stat().st_mtime
    path.write_text(text)
    later = max(old, path.stat().st_mtime) + 100
    os.utime(path, (later, later))


def test_the_baseline_sequence(flow):
    from artmind.ingest import _note_output_guard, collect_ingest_files

    work, project, vault = flow
    note, inbox, target = project / "_baseline" / "suppliers.md", vault / "_Inbox" / "Supplier notes.md", vault / TARGET

    # 1-2. First run: the README gets index-lite's block without touching `## Deliverable` or
    #      the user's prose, and the stamped note lands in _Inbox with its stamps.
    dry, real = _dry_then_real(vault, work)
    assert "clienta-q1/_baseline/suppliers.md -> _Inbox/Supplier notes.md" in _kinds(dry)["harvest_note"]
    assert any(s.startswith("work:clienta-q1 ") for s in _kinds(dry)["readme_regenerate"])
    assert _kinds(dry) == _kinds(real)
    text = (project / "README.md").read_text()
    assert readme.MARKER_BEGIN in text and DELIVERABLE in text and "My own notes on the engagement." in text
    before, block, after = readme.parse_sections(text)
    assert "## Deliverable" not in (block or "") and "Invented summary" in block
    assert inbox.read_text() == NOTE
    assert inbox not in collect_ingest_files(vault)

    # 3. The user files it; an unchanged source is not harvested again.
    target.parent.mkdir(parents=True)
    inbox.rename(target)
    dry, real = _dry_then_real(vault, work)
    assert "harvest_note" not in _kinds(dry) and "harvest_note" not in _kinds(real)
    assert not inbox.exists() and target.read_text() == NOTE

    # 4. The agent refreshes the note; the filed copy is unedited, so it updates in place.
    v2 = NOTE.replace("40 new suppliers", "45 new suppliers")
    _bump(note, v2)
    dry, real = _dry_then_real(vault, work)
    assert _kinds(dry)["harvest_note"] == [f"clienta-q1/_baseline/suppliers.md -> {TARGET}"]
    assert target.read_text() == v2 and not inbox.exists()

    # 5. The user edits the filed copy; the next refresh parks a candidate and leaves the edit.
    edited = v2 + "\nMy own follow-up from the call.\n"
    target.write_text(edited)
    v3 = v2.replace("45 new suppliers", "50 new suppliers")
    _bump(note, v3)
    dry, real = _dry_then_real(vault, work)
    candidate = vault / "_Inbox" / "Supplier notes (regenerated).md"
    assert _kinds(dry)["harvest_note"] == ["clienta-q1/_baseline/suppliers.md -> _Inbox/Supplier notes (regenerated).md"]
    assert any("was edited since the last harvest" in w for w in real["warnings"])
    assert "50 new suppliers" in candidate.read_text()
    meta, _, body = split_note(frontmatter.read_note(target))
    assert meta["_regenerated"] == "[[_Inbox/Supplier notes (regenerated)]]"
    assert body == split_note(edited)[2]   # the user's edit is intact; only the pointer was added
    assert candidate not in collect_ingest_files(vault)
    assert _note_output_guard(candidate)["status"] == "skipped"   # never ingested, even when named

    # The README's `## Deliverable` survived every run.
    assert DELIVERABLE in (project / "README.md").read_text()


def test_a_deliverable_edit_regenerates_only_the_block(flow):
    work, project, vault = flow
    _run()
    readme_path = project / "README.md"
    text = readme_path.read_text()
    _bump(readme_path, text.replace("presented 2026-11-28", "presented 2026-11-29"))
    _bump(project / "latest" / "pilot.xlsx", "invented workbook v2")

    _run()

    after = readme_path.read_text()
    assert "presented 2026-11-29" in after and "My own notes on the engagement." in after
    assert "Invented summary 2" in readme.parse_sections(after)[1]
    assert not (project / readme.CANDIDATE_NAME).exists()

"""index_lite README handling (plan T4 readme mode, T5 project mode). Invented projects only."""

import os
from pathlib import Path

import pytest

from artmind.index_lite import describe, readme
from artmind.index_lite.config import RootConfig
from artmind.index_lite.run import run_root

BLOCK = "## Summary\nSupplier review for an invented client.\n\n## Contents\n- slides/deck.pptx: the review deck"


@pytest.fixture(autouse=True)
def _logs(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")


@pytest.fixture
def block_llm(monkeypatch):
    calls = []

    def fake(model, prompt):
        calls.append(prompt)
        return f"```markdown\n## Summary\nSummary number {len(calls)}.\n\n## Contents\n- files\n```"

    monkeypatch.setattr(readme, "_readme_llm", fake)
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: (_ for _ in ()).throw(AssertionError("per-file call")))
    return calls


def _vault(tmp_path):
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    return vault


# ── readme mode ──────────────────────────────────────────────────────────────


def test_excerpt_skips_frontmatter_headings_badges_and_lists():
    text = ("---\ntitle: x\n---\n# Alpha\n\n[![ci](b.svg)](x)\n\n- a list\n- of points\n\nShort.\n\n"
            "Alpha turns invented supplier spreadsheets into a weekly report that the team reads on Mondays.\n\nMore.")
    assert readme.excerpt(text).startswith("Alpha turns invented supplier spreadsheets")
    assert readme.excerpt("# Only a heading\n") is None
    assert readme.excerpt("# T\n\nTiny.\n") == "Tiny."
    long = readme.excerpt("# T\n\n" + "word " * 300)
    assert len(long) <= readme.EXCERPT_CHARS + 1 and long.endswith("…")


def test_readme_mode_reads_readmes_writes_nothing_in_the_root_and_calls_no_model(tmp_path, monkeypatch):
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: (_ for _ in ()).throw(AssertionError("llm")))
    projects = tmp_path / "projects"
    (projects / "alpha").mkdir(parents=True)
    (projects / "alpha" / "README.md").write_text("# Alpha\n\nAlpha is an invented tool that renames photos by the date they were taken, for the family archive.\n")
    (projects / "bare").mkdir()
    (projects / "bare" / "x.py").write_text("print()")
    before = sorted(p.relative_to(projects) for p in projects.rglob("*"))
    vault = _vault(tmp_path)
    root = RootConfig("code", projects, "readme", depth=2)

    first = run_root(root, vault)
    second = run_root(root, vault)

    assert sorted(p.relative_to(projects) for p in projects.rglob("*")) == before
    index = (vault / "Index/code/index.md").read_text()
    assert "| alpha |" in index and "renames photos" in index and "no README.md" in index
    assert (first.changed, second.changed, second.unchanged) == (1, 0, 1)


# ── project mode: the four write rules ───────────────────────────────────────


def test_no_readme_creates_one_with_the_stamp(tmp_path):
    folder = tmp_path / "clientA"
    folder.mkdir()

    out = readme.write_readme(folder, "clientA", "work", BLOCK, None)

    text = (folder / "README.md").read_text()
    assert out.action == "created" and text.startswith("---\n_index_lite:")
    assert readme.parse_sections(text)[1] == BLOCK
    assert out.block_sha256 == readme.block_sha(BLOCK)


def test_a_readme_without_markers_gets_the_block_after_its_frontmatter_and_nothing_else_changes(tmp_path):
    folder = tmp_path / "clientA"
    folder.mkdir()
    original = "---\nowner: me\n---\n# Client A\n\nMy own notes.\n\n## Deliverable\nThe signed report.\n"
    (folder / "README.md").write_text(original)

    out = readme.write_readme(folder, "clientA", "work", BLOCK, None)

    text = (folder / "README.md").read_text()
    assert out.action == "inserted"
    assert "owner: me" in text and "# Client A\n\nMy own notes.\n\n## Deliverable\nThe signed report.\n" in text
    assert text.index("owner: me") < text.index(readme.MARKER_BEGIN) < text.index("# Client A")


def test_an_unedited_block_is_regenerated_in_place_keeping_everything_outside(tmp_path):
    folder = tmp_path / "clientA"
    folder.mkdir()
    first = readme.write_readme(folder, "clientA", "work", BLOCK, None)
    path = folder / "README.md"
    path.write_text(path.read_text() + "\n## Deliverable\nWritten by hand.\n")

    out = readme.write_readme(folder, "clientA", "work", BLOCK.replace("Supplier", "Vendor"), first.block_sha256)

    text = path.read_text()
    assert out.action == "regenerated" and "Vendor review" in text and "Supplier review" not in text
    assert "## Deliverable\nWritten by hand." in text


def test_a_hand_edited_block_is_never_clobbered(tmp_path):
    folder = tmp_path / "clientA"
    folder.mkdir()
    first = readme.write_readme(folder, "clientA", "work", BLOCK, None)
    path = folder / "README.md"
    edited = path.read_text().replace("Supplier review", "Supplier review (my correction)")
    path.write_text(edited)

    out = readme.write_readme(folder, "clientA", "work", BLOCK.replace("Supplier", "Vendor"), first.block_sha256)

    assert out.action == "candidate" and out.candidate == "clientA/README (regenerated).md"
    text = path.read_text()
    assert "my correction" in text and "_regenerated:" in text
    assert "\n".join(ln for ln in text.splitlines() if not ln.startswith("_regenerated:")) + "\n" == edited
    candidate = (folder / "README (regenerated).md").read_text()
    assert "_regenerated_for:" in candidate and "Vendor review" in candidate


def test_a_later_clean_regeneration_removes_the_candidate_and_pointer(tmp_path):
    folder = tmp_path / "c"
    folder.mkdir()
    first = readme.write_readme(folder, "c", "work", BLOCK, None)
    path = folder / "README.md"
    path.write_text(path.read_text().replace("Supplier", "Edited"))
    readme.write_readme(folder, "c", "work", "## Summary\nB", first.block_sha256)
    # The user merges by taking our block back verbatim.
    text = path.read_text()
    _, block, _ = readme.parse_sections(text)
    path.write_text(text.replace(block, BLOCK))

    out = readme.write_readme(folder, "c", "work", "## Summary\nC", first.block_sha256)

    assert out.action == "regenerated"
    assert not (folder / "README (regenerated).md").exists() and "_regenerated:" not in path.read_text()


def test_summary_of_reads_the_summary_section():
    assert readme.summary_of(BLOCK) == "Supplier review for an invented client."
    assert readme.summary_of("## Contents\nx") is None


def test_clean_block_strips_fences_and_markers_and_needs_a_summary():
    assert readme.clean_block(f"```md\n{readme.MARKER_BEGIN}\n{BLOCK}\n{readme.MARKER_END}\n```") == BLOCK
    assert readme.clean_block("Just prose") is None


# ── project mode end to end ──────────────────────────────────────────────────


def _project_root(tmp_path):
    work = tmp_path / "work"
    (work / "clientA" / "slides").mkdir(parents=True)
    (work / "clientA" / "slides" / "notes.md").write_text("Invented supplier review notes.")
    (work / "clientB").mkdir()
    (work / "clientB" / "plan.txt").write_text("Invented plan.")
    return work, RootConfig("work", work, "project")


def test_one_call_per_changed_folder_and_none_when_nothing_moved(tmp_path, block_llm):
    work, root = _project_root(tmp_path)
    vault = _vault(tmp_path)

    first = run_root(root, vault)
    second = run_root(root, vault)

    assert len(block_llm) == 2 and first.llm_calls == 2
    assert second.llm_calls == 0 and second.readmes == [] and second.changed == 0 and second.new == 0
    assert {r["action"] for r in first.readmes} == {"created"}
    index = (vault / "Index/work/index.md").read_text()
    assert "## clientA" in index and "Summary number" in index and f"`{work}/clientA/README.md`" in index


def test_a_change_in_one_folder_regenerates_only_that_folder(tmp_path, block_llm):
    work, root = _project_root(tmp_path)
    vault = _vault(tmp_path)
    run_root(root, vault)
    note = work / "clientB" / "plan.txt"
    note.write_text("Invented plan, revised.")
    os.utime(note, (2_000_000_000, 2_000_000_000))

    result = run_root(root, vault)

    assert result.readmes == [{"folder": "clientB", "action": "regenerated"}]
    assert len(block_llm) == 3


def test_a_hand_edit_inside_the_block_makes_a_candidate_on_the_next_change(tmp_path, block_llm):
    work, root = _project_root(tmp_path)
    vault = _vault(tmp_path)
    run_root(root, vault)
    path = work / "clientA" / "README.md"
    path.write_text(path.read_text().replace("Summary number", "My summary"))
    (work / "clientA" / "new.txt").write_text("another file")

    result = run_root(root, vault)

    [entry] = result.readmes
    assert entry["action"] == "candidate" and "My summary" in path.read_text()
    assert any("edited by hand" in w for w in result.warnings)

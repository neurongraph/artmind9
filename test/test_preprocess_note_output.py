"""Path 3 note writer (spec 2026-12-05 §13.4-§13.6). Invented files and text."""
import pytest

from artmind import frontmatter
from artmind.preprocess import note_output as no

SRC = "03. Work/Workshops/Workshop Q4.pptx"
NOTE = "03. Work/Workshops/Workshop Q4.md"
CAND = "_Inbox/Workshop Q4 (regenerated).md"


def _write(vault, text, sha="s1", recipe="workshop-notes@1", template="{dir}/{stem}.md"):
    return no.write_note_output(vault, source_rel=SRC, source_sha256=sha, recipe_label=recipe,
                                prepared=text, template=template)


def _meta_body(path):
    meta, _, body = no.split_note(path.read_text())
    return meta, body


@pytest.fixture
def vault(tmp_path):
    (tmp_path / ".artmind").mkdir()
    return tmp_path


def test_render_target():
    assert no.render_target("{dir}/{stem}.md", SRC) == NOTE
    assert no.render_target("{dir}/{stem} voice.md", "a.m4a") == "a voice.md"
    assert no.render_target("Notes/{stem}.md", SRC) == "Notes/Workshop Q4.md"
    with pytest.raises(ValueError):
        no.render_target("../{stem}.md", SRC)


def test_first_write(vault):
    out = _write(vault, "## Decisions\n- Ship it\n")
    assert out == no.NoteOutcome("written", NOTE)
    meta, body = _meta_body(vault / NOTE)
    assert meta[no.SOURCE_KEY] == SRC and meta[no.SOURCE_SHA_KEY] == "s1"
    assert meta[no.RECIPE_KEY] == "workshop-notes@1"
    assert meta[no.PREPARED_KEY] == no.body_sha(body)
    assert body == "![[Workshop Q4.pptx]]\n\n## Decisions\n- Ship it\n"


def test_same_text_again_is_unchanged_and_keeps_bytes(vault):
    _write(vault, "A")
    before = (vault / NOTE).read_bytes()
    assert _write(vault, "A").action == "unchanged"
    assert (vault / NOTE).read_bytes() == before


def test_frontmatter_stamp_is_not_an_edit(vault):
    _write(vault, "A")
    p = vault / NOTE
    p.write_text(frontmatter.set_fields(p.read_text(), {"_artmind_id": "id-1", "_domain": "work"}) + "\n\n")
    out = _write(vault, "B", sha="s2")
    assert out.action == "regenerated"
    meta, body = _meta_body(p)
    assert meta["_artmind_id"] == "id-1" and meta["_domain"] == "work" and meta[no.SOURCE_SHA_KEY] == "s2"
    assert body.endswith("B\n")


def test_edited_note_gets_a_candidate_and_a_pointer(vault):
    _write(vault, "A")
    p = vault / NOTE
    edited = p.read_text() + "\nMy own thought.\n"
    p.write_text(edited)
    out = _write(vault, "B", sha="s2", recipe="workshop-notes@2")
    assert out == no.NoteOutcome("candidate", NOTE, candidate=CAND)
    meta, body = _meta_body(p)
    assert body.endswith("My own thought.\n") and "B" not in body
    assert meta[no.REGENERATED_KEY] == "[[_Inbox/Workshop Q4 (regenerated)]]"
    cmeta, cbody = _meta_body(vault / CAND)
    assert cmeta[no.REGENERATED_FOR_KEY] == "[[03. Work/Workshops/Workshop Q4]]"
    assert cmeta[no.RECIPE_KEY] == "workshop-notes@2" and cbody.endswith("B\n")
    assert no.is_candidate(cmeta)
    # a later regeneration overwrites its own candidate
    assert _write(vault, "C", sha="s3").candidate == CAND
    assert _meta_body(vault / CAND)[1].endswith("C\n")


def test_pointer_cleared_when_candidate_deleted(vault):
    _write(vault, "A")
    p = vault / NOTE
    p.write_text(p.read_text() + "\nedit\n")
    _write(vault, "B", sha="s2")
    (vault / CAND).unlink()
    assert no.clear_stale_pointer(vault, p) is True
    assert no.REGENERATED_KEY not in _meta_body(p)[0]
    assert no.clear_stale_pointer(vault, p) is False


def test_foreign_file_is_refused(vault):
    p = vault / NOTE
    p.parent.mkdir(parents=True)
    p.write_text("My own workshop notes.\n")
    out = _write(vault, "A")
    assert out.action == "refused" and "was not written from" in out.reason
    assert p.read_text() == "My own workshop notes.\n"


def test_foreign_candidate_path_is_refused(vault):
    _write(vault, "A")
    p = vault / NOTE
    p.write_text(p.read_text() + "\nedit\n")
    (vault / "_Inbox").mkdir()
    (vault / CAND).write_text("someone else's file\n")
    out = _write(vault, "B", sha="s2")
    assert out.action == "refused" and (vault / CAND).read_text() == "someone else's file\n"


def test_unedited_regeneration_removes_its_old_candidate(vault):
    _write(vault, "A")
    p = vault / NOTE
    original = p.read_text()
    p.write_text(original + "\nedit\n")
    _write(vault, "B", sha="s2")
    p.write_text(frontmatter.remove_fields(original, [no.REGENERATED_KEY]))  # user reverted
    assert _write(vault, "C", sha="s3").action == "regenerated"
    assert not (vault / CAND).exists()

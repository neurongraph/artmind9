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


N1 = "03. Work/Workshops/Workshop Q4~1.md"


def test_foreign_file_gets_a_numbered_note_beside_it(vault):
    p = vault / NOTE
    p.parent.mkdir(parents=True)
    p.write_text("My own workshop notes.\n")
    out = _write(vault, "A")
    assert out.action == "written" and out.note == N1 and out.numbered_from == NOTE
    assert out.to_json()["numbered_from"] == NOTE
    assert p.read_text() == "My own workshop notes.\n"
    assert _meta_body(vault / N1)[0][no.SOURCE_KEY] == SRC


def test_numbered_note_is_found_again_not_renumbered(vault):
    (vault / NOTE).parent.mkdir(parents=True)
    (vault / NOTE).write_text("Mine.\n")
    _write(vault, "A")
    assert _write(vault, "A").action == "unchanged"
    out = _write(vault, "B", sha="s2")
    assert out.action == "regenerated" and out.note == N1
    assert not (vault / "03. Work/Workshops/Workshop Q4~2.md").exists()


def test_next_free_number_is_used_and_candidate_follows_the_numbered_note(vault):
    (vault / NOTE).parent.mkdir(parents=True)
    (vault / NOTE).write_text("Mine.\n")
    (vault / N1).write_text("Also mine.\n")
    assert _write(vault, "A").note == "03. Work/Workshops/Workshop Q4~2.md"
    n2 = vault / "03. Work/Workshops/Workshop Q4~2.md"
    n2.write_text(n2.read_text() + "\nedit\n")
    out = _write(vault, "B", sha="s2")
    assert out.action == "candidate" and out.candidate == "_Inbox/Workshop Q4~2 (regenerated).md"


def test_a_note_at_the_plain_name_wins_over_a_numbered_one(vault):
    (vault / NOTE).parent.mkdir(parents=True)
    (vault / NOTE).write_text("Mine.\n")
    _write(vault, "A")  # -> ~1
    (vault / NOTE).unlink()  # the user cleared the plain name
    assert _write(vault, "A").action == "unchanged"  # still ~1, no duplicate at the plain name
    assert not (vault / NOTE).exists()


def test_refused_when_every_number_is_taken(vault):
    (vault / NOTE).parent.mkdir(parents=True)
    (vault / NOTE).write_text("Mine.\n")
    for n in range(1, no.MAX_NUMBERED + 1):
        (vault / no.numbered(NOTE, n)).write_text("Mine.\n")
    assert _write(vault, "A").action == "refused"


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

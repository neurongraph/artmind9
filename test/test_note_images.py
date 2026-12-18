"""note_images: embeds in a vault note, resolved inside the vault, spliced (spec 2026-12-18 §1)."""
import pytest

from artmind import note_images as ni


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    (v / "notes" / "img").mkdir(parents=True)
    (v / "assets").mkdir()
    (v / "notes" / "img" / "a.png").write_bytes(b"A")
    (v / "assets" / "b.png").write_bytes(b"B")
    (v / "assets" / "x y.jpg").write_bytes(b"XY")
    (v / "notes" / "note.md").write_text("x")
    return v


def _targets(body):
    return [e.target for e in ni.find_embeds(body)]


def test_every_embed_form_is_found():
    body = "![[a.png]] ![[a.png|300]] ![[img/a.png]] ![alt](img/a.png) ![s](x%20y.jpg) ![[b.png#c]]"
    assert _targets(body) == ["a.png", "a.png", "img/a.png", "img/a.png", "x y.jpg", "b.png"]


def test_remote_svg_pdf_and_other_embeds_are_not_found():
    body = "![r](https://example.com/a.png) ![d](data:image/png;base64,AAA) ![[d.svg]] ![[doc.pdf]] ![[talk.mp3]] [[a.png]]"
    assert _targets(body) == []


def test_resolution_order_note_relative_then_vault_root_then_unique_basename(vault):
    note = vault / "notes" / "note.md"
    assert ni.resolve("img/a.png", note, vault) == vault / "notes" / "img" / "a.png"
    assert ni.resolve("assets/b.png", note, vault) == vault / "assets" / "b.png"
    assert ni.resolve("b.png", note, vault) == vault / "assets" / "b.png"


def test_an_ambiguous_basename_is_unresolved(vault):
    (vault / "notes" / "b.png").write_bytes(b"B2")
    (vault / "other").mkdir()
    (vault / "other" / "b.png").write_bytes(b"B3")
    note = vault / "notes" / "img" / "deep.md"
    assert ni.resolve("b.png", note, vault) is None


def test_outside_the_vault_missing_and_hidden_folders_are_unresolved(vault, tmp_path):
    (tmp_path / "outside.png").write_bytes(b"O")
    (vault / ".artmind").mkdir()
    (vault / ".artmind" / "c.png").write_bytes(b"C")
    note = vault / "notes" / "note.md"
    assert ni.resolve("../../outside.png", note, vault) is None
    assert ni.resolve("missing.png", note, vault) is None
    assert ni.resolve("c.png", note, vault) is None


def test_splicing_replaces_each_resolved_embed_with_a_callout(vault):
    note = vault / "notes" / "note.md"
    body = "Before ![[img/a.png|200]] after.\n\n![[missing.png]]\n"
    resolved = ni.resolve_all(body, note, vault)
    out = ni.indexed_body(body, resolved, lambda path: f"{path.name} line 1\nline 2")
    assert out == (
        "Before\n\n> [!image] a.png\n> a.png line 1\n> line 2\n\nafter.\n\n![[missing.png]]\n"
    )


def test_one_description_per_image_even_when_embedded_twice(vault):
    note = vault / "notes" / "note.md"
    body = "![[img/a.png]]\n\n![x](img/a.png)\n"
    seen = []
    ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: seen.append(p) or "d")
    assert seen == [vault / "notes" / "img" / "a.png"]


def test_a_failed_description_keeps_the_embed(vault):
    note = vault / "notes" / "note.md"
    body = "![[img/a.png]]\n"
    assert ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: None) == body


def test_splicing_is_deterministic_and_a_body_without_embeds_is_byte_identical(vault):
    note = vault / "notes" / "note.md"
    body = "# Title\n\nNo pictures here.  \n"
    assert ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: "d") == body
    pic = "![[img/a.png]]\n"
    r = ni.resolve_all(pic, note, vault)
    assert ni.indexed_body(pic, r, lambda p: "d") == ni.indexed_body(pic, r, lambda p: "d")


def test_content_sha_is_the_plain_body_hash_without_images():
    from artmind.document_identity import compute_content_sha256

    assert ni.content_sha256("body", []) == compute_content_sha256("body")
    assert ni.content_sha256("body", ["b", "a"]) == ni.content_sha256("body", ["a", "b", "a"])
    assert ni.content_sha256("body", ["a"]) != ni.content_sha256("body", ["c"])


def test_embeds_at_start_end_and_in_a_row_leave_no_triple_newlines(vault):
    note = vault / "notes" / "note.md"

    def run(body):
        return ni.indexed_body(body, ni.resolve_all(body, note, vault), lambda p: "d")

    assert run("![[img/a.png]]\nText.\n") == "> [!image] a.png\n> d\n\nText.\n"
    assert run("Text.\n![[img/a.png]]\n") == "Text.\n\n> [!image] a.png\n> d\n"
    out = run("![[img/a.png]]\n![[assets/b.png]]\n")
    assert out == "> [!image] a.png\n> d\n\n> [!image] b.png\n> d\n"
    assert "\n\n\n" not in out


def test_a_basename_with_glob_characters_is_matched_literally(vault):
    (vault / "assets" / "p[1].png").write_bytes(b"P")
    (vault / "assets" / "p1.png").write_bytes(b"Q")
    note = vault / "notes" / "note.md"
    assert ni.resolve("p[1].png", note, vault) == vault / "assets" / "p[1].png"


def test_the_basename_index_prunes_hidden_and_app_folders_and_refreshes_on_reset(tmp_path):
    from PIL import Image

    from artmind import note_images as ni

    root = tmp_path / "v"
    for d in (".git", ".artmind", "deep/er"):
        (root / d).mkdir(parents=True)
    for d in (".git", ".artmind"):
        Image.new("RGB", (2, 2)).save(root / d / "hid.png")
    Image.new("RGB", (2, 2)).save(root / "deep/er" / "a.png")
    ni._reset_index()
    assert ni._by_basename("hid.png", root) == []
    assert len(ni._by_basename("a.png", root)) == 1
    Image.new("RGB", (2, 2)).save(root / "late.png")
    assert ni._by_basename("late.png", root) == [], "the index is cached"
    ni._reset_index()
    assert len(ni._by_basename("late.png", root)) == 1

"""The schema switch and a note's view: images, hash and extraction body (spec 2026-12-18 §2-§3)."""
import yaml

from artmind import schema_validate as sv


def test_describe_note_images_defaults_to_true():
    assert sv.describe_note_images({}) is True
    assert sv.describe_note_images({"describe_note_images": False}) is False


def test_a_dotted_child_does_not_inherit(tmp_path, monkeypatch):
    monkeypatch.setattr(sv, "DOMAIN_SCHEMAS_DIR", tmp_path)
    (tmp_path / "work_schema.yaml").write_text(yaml.safe_dump({"describe_note_images": False}))
    assert sv.domain_describe_note_images("work") is False
    assert sv.domain_describe_note_images("work.child") is True


def test_validation_rejects_a_non_boolean():
    errors = sv._validate_schema_checks({"describe_note_images": "yes"}, {}, "s")
    assert any("describe_note_images: must be true or false" in e for e in errors)


import pytest

import artmind.ingest as ing
from artmind import image_descriptions as idesc
from artmind import note_view as nv
from artmind.document_identity import compute_content_sha256


@pytest.fixture
def note(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "notes").mkdir(parents=True)
    from PIL import Image

    Image.new("RGB", (5, 5), "red").save(v / "notes" / "pic.png")
    n = v / "notes" / "n.md"
    n.write_text("x")
    monkeypatch.setattr(nv, "_vault_root", lambda: v)
    monkeypatch.setattr(nv, "_switch_on", lambda domain: True)
    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    return n


def test_a_note_without_images_keeps_the_plain_hash(note):
    view = nv.note_view("Just text.\n", note, "general")
    assert view.content_sha256 == compute_content_sha256("Just text.\n")
    assert view.images == () and view.uncached == ()


def test_an_image_enters_the_hash_and_is_uncached_until_described(note, monkeypatch):
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 != compute_content_sha256("![[pic.png]]\n")
    assert len(view.images) == 1 and view.uncached == view.images
    assert view.extraction_body() == "![[pic.png]]\n", "cache only: nothing described yet"

    monkeypatch.setattr(ing, "_describe_image", lambda image, model: "A red square.")
    body, stats = view.describe()
    assert "> [!image] pic.png\n> A red square." in body
    assert stats == {"embeds": 1, "described": 1, "cached": 0, "failed": 0, "unresolved": 0}
    again = nv.note_view("![[pic.png]]\n", note, "general")
    assert again.uncached == () and again.extraction_body() == body


def test_a_changed_image_changes_the_hash(note):
    before = nv.note_view("![[pic.png]]\n", note, "general").content_sha256
    from PIL import Image

    Image.new("RGB", (5, 5), "blue").save(note.parent / "pic.png")
    assert nv.note_view("![[pic.png]]\n", note, "general").content_sha256 != before


def test_a_deleted_image_leaves_the_plain_hash_and_the_embed_stays(note):
    before = nv.note_view("![[pic.png]]\n", note, "general").content_sha256
    (note.parent / "pic.png").unlink()
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 != before
    assert view.content_sha256 == compute_content_sha256("![[pic.png]]\n"), "unresolved embeds never enter the hash"
    assert view.extraction_body() == "![[pic.png]]\n"
    assert view.describe()[1]["unresolved"] == 1


def test_a_failed_description_is_reported_and_keeps_the_embed(note, monkeypatch):
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    body, stats = nv.note_view("![[pic.png]]\n", note, "general").describe()
    assert body == "![[pic.png]]\n" and stats["failed"] == 1


def test_switch_off_is_the_plain_note(note, monkeypatch):
    monkeypatch.setattr(nv, "_switch_on", lambda domain: False)
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 == compute_content_sha256("![[pic.png]]\n") and view.images == ()


def test_no_model_gives_the_same_hash_and_reports_every_image_failed(note, monkeypatch):
    with_model = nv.note_view("![[pic.png]]\n", note, "general")
    monkeypatch.delenv("ARTMIND_IMAGE_MODEL")
    monkeypatch.setattr(nv, "_model", lambda: None)
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.content_sha256 == with_model.content_sha256
    assert view.images == with_model.images and view.uncached == view.images
    assert view.extraction_body() == "![[pic.png]]\n"
    called = []
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: called.append(1) or "x")
    body, stats = view.describe()
    assert body == "![[pic.png]]\n" and called == []
    assert stats["failed"] == 1 and stats["failed_shas"] == list(view.images)


def test_a_deleted_image_counts_embeds_and_unresolved_and_returns_the_plain_body(note):
    (note.parent / "pic.png").unlink()
    view = nv.note_view("![[pic.png]]\n", note, "general")
    assert view.images == () and view.resolved == {"pic.png": None}
    assert view.content_sha256 == compute_content_sha256("![[pic.png]]\n")
    body, stats = view.describe()
    assert body == "![[pic.png]]\n"
    assert stats == {"embeds": 1, "described": 0, "cached": 0, "failed": 0, "unresolved": 1}


def test_stats_are_zero_when_the_view_is_off(note, monkeypatch):
    monkeypatch.setattr(nv, "_switch_on", lambda domain: False)
    body, stats = nv.note_view("![[pic.png]]\n", note, "general").describe()
    assert body == "![[pic.png]]\n"
    assert stats == {"embeds": 0, "described": 0, "cached": 0, "failed": 0, "unresolved": 0}


def test_a_twice_embedded_image_is_described_once_and_failures_name_their_sha(note, monkeypatch):
    calls = []
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(1) or "Red.")
    view = nv.note_view("![[pic.png]]\n\n![[pic.png]]\n", note, "general")
    body, stats = view.describe()
    assert len(calls) == 1 and stats["embeds"] == 2 and stats["described"] == 1
    assert body.count("[!image]") == 2
    assert nv.note_view("![[pic.png]]\n\n![[pic.png]]\n", note, "general").extraction_body() == body

    from PIL import Image

    Image.new("RGB", (5, 5), "green").save(note.parent / "g.png")
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    _, stats = nv.note_view("![[g.png]]\n", note, "general").describe()
    assert stats["failed"] == 1 and len(stats["failed_shas"]) == 1


def test_an_image_deleted_between_plan_and_describe_counts_as_failed(note, monkeypatch):
    view = nv.note_view("![[pic.png]]\n", note, "general")
    (note.parent / "pic.png").unlink()
    body, stats = view.describe()
    assert body == "![[pic.png]]\n" and stats["failed"] == 1
    assert view.extraction_body() == "![[pic.png]]\n"

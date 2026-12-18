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

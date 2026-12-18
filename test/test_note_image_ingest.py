# test/test_note_image_ingest.py
"""A vault note's embedded images through `ingest_file` (spec 2026-12-18 §2-§4). No LLM, no Neo4j."""
import json

import pytest

import artmind.ingest as ing
from artmind.document_identity import compute_content_sha256
from conftest import stage_as_extracted


@pytest.fixture
def nvault(ingest_env, monkeypatch):
    import paths
    from PIL import Image

    vault, _ = ingest_env
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setenv("ARTMIND_IMAGE_MODEL", "vision")
    monkeypatch.setattr("artmind.note_view._switch_on", lambda domain: True)
    (vault / "notes").mkdir()
    Image.new("RGB", (5, 5), "red").save(vault / "notes" / "pic.png")
    calls = []
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(image.name) or "A red square.")
    monkeypatch.setattr("artmind.delta.apply_metadata_only", lambda **k: None)
    return vault, calls


def _note(vault, name, body):
    p = vault / "notes" / name
    p.write_text(body, encoding="utf-8")
    return p


def _chunks_text(result):
    from pathlib import Path

    return "".join(p.read_text() for p in sorted(Path(result["chunks_dir"]).glob("chunk_*.md")))


def test_a_note_without_images_keeps_its_plain_hash(nvault):
    vault, calls = nvault
    r = ing.ingest_file(_note(vault, "plain.md", "Just text.\n"), "vision", "general")
    assert r["content_sha256"] == compute_content_sha256("Just text.\n")
    assert calls == [] and "images" not in r


def test_the_chunks_carry_the_description_and_the_note_is_untouched(nvault):
    vault, calls = nvault
    note = _note(vault, "n.md", "Look: ![[pic.png]]\n")
    r = ing.ingest_file(note, "vision", "general")
    after = note.read_text()
    assert "> [!image] pic.png\n> A red square." in _chunks_text(r)
    assert "![[pic.png]]" in after and "A red square" not in after, "the vault note is never written with it"
    assert r["images"] == {"embeds": 1, "described": 1, "cached": 0, "failed": 0, "unresolved": 0}


def test_a_changed_image_with_the_same_text_is_a_new_version(nvault):
    from PIL import Image

    vault, _ = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    stage_as_extracted(ing.KG_DIR, r1)
    Image.new("RGB", (5, 5), "blue").save(vault / "notes" / "pic.png")
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["tier"] == "content" and r2["version"] == r1["version"] + 1


def test_an_unchanged_note_with_a_cached_image_is_metadata_only(nvault):
    vault, calls = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    stage_as_extracted(ing.KG_DIR, ing.ingest_file(note, "vision", "general"))
    r = ing.ingest_file(note, "vision", "general")
    assert r["tier"] == "metadata_only" and calls == ["pic.png"]


def test_a_failed_image_is_recorded_and_the_next_sync_retries_only_it(nvault, monkeypatch):
    from PIL import Image

    vault, calls = nvault
    Image.new("RGB", (5, 5), "green").save(vault / "notes" / "ok.png")
    monkeypatch.setattr(ing, "_describe_image",
                        lambda image, model: calls.append(image.name) or (None if image.name == "pic.png" else "fine"))
    note = _note(vault, "n.md", "![[pic.png]]\n\n![[ok.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    assert r1["provenance"]["images_failed"] and r1["images"]["failed"] == 1
    assert "![[pic.png]]" in _chunks_text(r1)
    stage_as_extracted(ing.KG_DIR, r1)

    calls.clear()
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(image.name) or "now")
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["tier"] == "content" and calls == ["pic.png"]
    assert "images_failed" not in r2["provenance"]


def test_switch_off_leaves_the_note_plain(nvault, monkeypatch):
    vault, calls = nvault
    monkeypatch.setattr("artmind.note_view._switch_on", lambda domain: False)
    r = ing.ingest_file(_note(vault, "n.md", "![[pic.png]]\n"), "vision", "general")
    assert r["content_sha256"] == compute_content_sha256("![[pic.png]]\n")
    assert calls == [] and "[!image]" not in _chunks_text(r)


def test_an_image_in_two_notes_and_as_its_own_document_makes_one_call(nvault):
    vault, calls = nvault
    ing.ingest_file(_note(vault, "a.md", "![[pic.png]]\n"), "vision", "general")
    ing.ingest_file(_note(vault, "b.md", "![x](pic.png)\n"), "vision", "general")
    ing.ingest_file(vault / "notes" / "pic.png", "vision", "general")
    assert len(calls) == 1


def test_extraction_reads_the_same_spliced_body(nvault):
    """`extract_kg`'s chunk-cache check must not re-split the note back to its plain body."""
    vault, _ = nvault
    note = _note(vault, "n.md", "![[pic.png]]\n")
    r = ing.ingest_file(note, "vision", "general")
    from pathlib import Path

    body = ing._note_extraction_body(note, "general")
    assert ing._chunk_cache_matches(Path(r["chunks_dir"]), body, 6000)


def test_sync_reports_image_counts(nvault, monkeypatch):
    from click.testing import CliRunner

    from artmind.cli import cli

    vault, _ = nvault
    (vault / ".artmind" / "vault.yaml").write_text('ingest:\n  mappings:\n    - path: "notes/*.md"\n      domain: general\n')
    monkeypatch.setattr("artmind.cli._get_available_domains", lambda: ["general"])
    _note(vault, "n.md", "![[pic.png]]\n\n![[gone.png]]\n")

    out = CliRunner().invoke(cli, ["ingest", "sync", str(vault), "--compact"])
    assert out.exit_code == 0, out.output
    payload = json.loads(out.stdout)
    assert payload["images"] == {"embeds": 2, "described": 1, "cached": 0, "failed": 0, "unresolved": 1}


def test_the_extraction_key_moves_with_the_images_and_matches_the_retry_path(nvault):
    """`extract_kg` keys its chunk cache by `file_result["sha256"]`: same note bytes with a changed
    image must not resume the old cache; a note with no image keeps its file hash; `retry-job`
    rebuilds the same key."""
    from PIL import Image

    vault, _ = nvault
    plain = _note(vault, "plain.md", "Just text.\n")
    assert ing.ingest_file(plain, "vision", "general")["sha256"] == ing._compute_sha256(plain)

    note = _note(vault, "n.md", "![[pic.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    assert r1["sha256"] != ing._compute_sha256(note)
    stage_as_extracted(ing.KG_DIR, r1)
    Image.new("RGB", (5, 5), "blue").save(vault / "notes" / "pic.png")
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["sha256"] != r1["sha256"]
    rebuilt = ing._build_file_result_from_db("n.md", "general")
    assert rebuilt["sha256"] == r2["sha256"]


def test_a_permanently_failing_image_is_not_re_extracted_on_every_sync(nvault, monkeypatch):
    vault, calls = nvault
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: calls.append(image.name) or None)
    note = _note(vault, "n.md", "![[pic.png]]\n")
    r1 = ing.ingest_file(note, "vision", "general")
    assert r1["provenance"]["images_failed"]
    stage_as_extracted(ing.KG_DIR, r1)
    calls.clear()
    r2 = ing.ingest_file(note, "vision", "general")
    assert r2["tier"] == "metadata_only" and calls == ["pic.png"]
    folder = next(ing.KG_DIR.glob("general/*/document.json"))
    assert json.loads(folder.read_text()).get("images_failed"), "still recorded for the next try"


def test_no_model_means_no_images_retry(nvault, monkeypatch):
    vault, calls = nvault
    monkeypatch.setattr(ing, "_describe_image", lambda image, model: None)
    note = _note(vault, "n.md", "![[pic.png]]\n")
    stage_as_extracted(ing.KG_DIR, ing.ingest_file(note, "vision", "general"))
    monkeypatch.delenv("ARTMIND_IMAGE_MODEL")
    monkeypatch.setattr("artmind.note_view._model", lambda: None)
    plan = ing.plan_vault_native(note, domain="general", set_domain=None, fork=False, adopt=False)
    assert plan.images_retry is False and plan.tier == "metadata_only"

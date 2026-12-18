"""Integration-level tests for artmind.ingest._ingest_binary_derived:
converting a binary source (pdf/pptx/docx) to markdown and storing it
permanently at `.artmind`'s own markdown store (docs/vault.md, "The
ownership rule"), against a real (temp) vault + git repo + registry, with
docling itself stubbed out (`_convert_binary_via_docling` is monkeypatched to
return a controllable body instead of shelling out to a real conversion).

Covers the one decision left after promotion was deleted -- no_op vs
convert, driven by comparing the incoming binary's hash against the
`source_sha256` its last extraction staged in document.json (spec 2026-09-26
R6; the converted markdown's own `_source_sha256` frontmatter is the legacy
fallback) -- for both a source copied in from outside the vault and a
vault-resident source.
"""
import json
import subprocess

import pytest

import artmind.ingest as ing
from conftest import _fake_docling, stage_as_extracted


def _paper():
    """A pdf for the docling CLI to be handed: it reads its input (a link to it)."""
    source = ing.MARKDOWNS_DIR.parent / "paper.pdf"
    source.write_bytes(b"%PDF fake")
    return source


def _derived(source):
    """The converted markdown of `source`: named by its document key (not its
    bare stem), as `plan_binary` decides it."""
    return ing.plan_binary(source, "general").registered_path


def test_first_ingest_converts_and_mints_an_artmind_id(ingest_env, monkeypatch):
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"]))

    result = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert result["status"] == "ok"
    assert result["version"] == 1
    assert "artmind_id" in result
    derived_path = _derived(source)
    assert derived_path.exists()
    meta, body = ing._parse_md_frontmatter(derived_path.read_text())
    assert meta == {"_artmind_id": result["artmind_id"], "_domain": "general"}
    assert result["provenance"]["source_type"] == "pptx"
    assert result["provenance"]["source_sha256"] == ing._compute_sha256(source)
    assert body == "# Deck\n\nBody v1.\n"

    # artmind never commits (spec 2026-09-26 D1): the derived markdown is left
    # for Obsidian Git to commit, so history still holds only the fixture's seed.
    log = subprocess.run(["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True).stdout
    assert "convert" not in log
    status = subprocess.run(["git", "status", "--porcelain"], cwd=vault, capture_output=True, text=True).stdout
    assert status.strip(), "the derived markdown is on disk, uncommitted"


def test_reingest_unchanged_binary_is_a_no_op(ingest_env, monkeypatch):
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"]))
    r1 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1)

    # Re-ingest the identical binary bytes -- docling must not even be called.
    monkeypatch.setattr(
        ing, "_convert_binary_via_docling",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("docling should not run on a no_op")),
    )
    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert r2["status"] == "ok"
    assert r2["tier"] == "no_op"
    assert r2["artmind_id"] == r1["artmind_id"]
    assert r2["version"] == r1["version"]
    assert "chunks_dir" not in r2


def test_binary_changed_reconverts_and_bumps_version(ingest_env, monkeypatch):
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"]))
    r1 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1)

    source.write_bytes(b"fake binary v2 -- different bytes")
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v2.\n"]))
    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert r2["status"] == "ok"
    assert r2["artmind_id"] == r1["artmind_id"]
    assert r2["version"] == r1["version"] + 1
    derived_path = _derived(source)
    _, body = ing._parse_md_frontmatter(derived_path.read_text())
    assert body == "# Deck\n\nBody v2.\n"


def test_the_converted_markdown_stays_in_artmind(ingest_env, monkeypatch):
    """No `_derived/` in the vault: `.artmind/` owns the conversion, so it has
    one location for its whole life and nothing ever moves."""
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody.\n"]))

    ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert not (vault / "_derived").exists()
    assert (_derived(source)).is_file()


def test_a_vault_resident_binary_no_ops_on_an_unchanged_reingest(ingest_env, monkeypatch):
    """This is exactly the correctness gap `_source_sha256` was introduced to
    close: Task 5 left a vault-resident binary unable to tell if it changed
    (no separate persisted copy to diff bytes against), so it always
    reconverted, even byte-for-byte unchanged. Comparing the incoming
    binary's own hash against `_source_sha256` in the registered markdown's
    frontmatter fixes that regardless of where the source lives.
    """
    vault, _source = ingest_env
    resident = vault / "area1" / "deck.pptx"
    resident.parent.mkdir(parents=True)
    resident.write_bytes(b"fake binary v1")

    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"]))
    r1 = ing.ingest_file(resident, "gemma4:e4b", "general", chunk_size=6000)
    assert r1["status"] == "ok"
    stage_as_extracted(ing.KG_DIR, r1)

    monkeypatch.setattr(
        ing, "_convert_binary_via_docling",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("docling should not run on a no_op")),
    )
    r2 = ing.ingest_file(resident, "gemma4:e4b", "general", chunk_size=6000)

    assert r2["status"] == "ok"
    assert r2["tier"] == "no_op"
    assert r2["artmind_id"] == r1["artmind_id"]
    assert r2["version"] == r1["version"]
    assert "chunks_dir" not in r2


def test_an_unextracted_conversion_is_not_a_no_op(ingest_env, monkeypatch):
    """The source hash is recorded by the extraction (document.json), not at
    conversion: a conversion whose extraction never ran converts again
    rather than no-op forever on a markdown nothing was extracted from."""
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"] * 2))

    ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)  # extraction then fails
    again = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert again.get("tier") != "no_op"
    assert "chunks_dir" in again, "converted and chunked again, ready to extract"
    assert again["version"] == 1


def test_a_legacy_conversion_no_ops_from_its_own_frontmatter(ingest_env, monkeypatch):
    """Backward compatibility: a conversion stamped by pre-R6 artmind (fat
    frontmatter, a document.json without `source_sha256`) still no-ops."""
    vault, source = ingest_env
    derived = ing.MARKDOWNS_DIR / "deck.md"
    derived.write_text(
        "---\n_artmind_id: 0192legacy\n_version: 3\n_domain: general\n_source_sha256: "
        + ing._compute_sha256(source) + "\n---\n\n# Deck\n"
    )
    folder = ing.KG_DIR / "general" / "deck"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text(json.dumps({"id": "0192legacy", "version": 3}))
    monkeypatch.setattr(
        ing, "_convert_binary_via_docling",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("docling should not run on a no_op")),
    )

    result = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert (result["tier"], result["version"], result["artmind_id"]) == ("no_op", 3, "0192legacy")


# ── --reextract on an unchanged binary (study item 2) ──────────────────────────
#
# A binary whose source bytes did not change used to return `no_op`, so the
# schema-changed re-extraction `--reextract` promises never happened for PDFs or
# decks. It now re-runs the LLM steps over the markdown already stored: no
# docling, no conversion, no write to the converted body, the source untouched.


def _no_docling(monkeypatch):
    monkeypatch.setattr(
        ing, "_convert_binary_via_docling",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("docling must not run on a re-extraction")),
    )


def _converted_once(ingest_env, monkeypatch, body="# Deck\n\nBody v1.\n"):
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([body]))
    r1 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1)
    return r1


def test_reextract_of_an_unchanged_binary_reuses_the_markdown_and_runs_the_extraction(ingest_env, monkeypatch):
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    derived = _derived(source)
    body_before = derived.read_bytes()
    source_before = source.read_bytes()
    _no_docling(monkeypatch)

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert r2["status"] == "ok"
    assert r2["tier"] == "content", "an unchanged binary is re-extracted, not a no_op"
    assert r2["reextract"] is True
    assert r2["artmind_id"] == r1["artmind_id"]
    assert r2["version"] == r1["version"], "an unchanged body does not bump the version"
    assert derived.read_bytes() == body_before, "the converted markdown is not rewritten"
    assert source.read_bytes() == source_before, "the source is never edited or moved"
    assert int(r2["chunk_count"]) >= 1
    assert r2["chunks_dir"] == str(ing._chunks_dir(_derived(source).stem))


def test_reextract_reaches_extract_kg_with_the_flag_and_the_same_document(ingest_env, monkeypatch):
    """extract_kg does the replacement (cache set aside, rows reset, graph
    contribution replaced on commit) -- the binary path must reach it with the
    same `reextract` flag a note does, the same identity, and the hash of the
    markdown it will read."""
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    _no_docling(monkeypatch)
    seen = {}

    def spy(result, domain, *a, **k):
        seen.update(result)
        return None  # stop before the graph; the wiring is what is under test

    monkeypatch.setattr(ing, "extract_kg", spy)
    result = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)
    assert ing.ingest_to_kg(result, "general", "m", "e", 6000) is False

    assert seen["reextract"] is True and seen["artmind_id"] == r1["artmind_id"]
    assert seen["sha256"] == ing._compute_sha256(_derived(source))
    assert seen["provenance"]["source_sha256"] == ing._compute_sha256(source)
    assert seen["provenance"]["source_type"] == "pptx"


def test_reextract_of_a_binary_whose_markdown_is_missing_converts_it_as_usual(ingest_env, monkeypatch):
    """Nothing to re-extract from: the stored markdown is gone, so the binary
    converts (docling runs) and the ordinary path takes over."""
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    (_derived(source)).unlink()
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"]))

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert r2["status"] == "ok" and r2.get("tier") != "no_op"
    assert "chunks_dir" in r2
    assert (_derived(source)).exists()


def test_reextract_of_a_binary_never_extracted_is_an_ordinary_first_ingest(ingest_env, monkeypatch):
    """A binary converted but never extracted has no extraction to replace (the
    same case as `test_an_unextracted_conversion_is_not_a_no_op`): it converts
    again as usual, with or without --reextract."""
    vault, source = ingest_env
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v1.\n"] * 2))
    ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)  # no stage_as_extracted

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert r2.get("tier") != "no_op"
    assert "chunks_dir" in r2 and r2["version"] == 1


def test_reextract_is_not_reported_as_ignored_for_a_binary(ingest_env, monkeypatch):
    vault, source = ingest_env
    _converted_once(ingest_env, monkeypatch)
    _no_docling(monkeypatch)
    import loguru

    messages = []
    handle = loguru.logger.add(lambda m: messages.append(str(m)), level="WARNING")
    try:
        ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)
    finally:
        loguru.logger.remove(handle)
    assert not any("applies to vault notes only" in m for m in messages)


def test_reextract_of_a_binary_whose_markdown_was_edited_converts_it_again(ingest_env, monkeypatch):
    """The stored markdown is not the body the last extraction recorded: re-extracting
    it as-is would bump the version without registering the body. The unchanged source
    is converted again instead; its body matches the baseline, so the version stays."""
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    derived = _derived(source)
    derived.write_text(derived.read_text().replace("Body v1.", "Body v1, edited."))
    conversions = []

    def convert(dest_path, image_model, **kwargs):
        conversions.append(dest_path)
        return "# Deck\n\nBody v1.\n", {}

    monkeypatch.setattr(ing, "_convert_binary_via_docling", convert)

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert len(conversions) == 1, "the source is converted again"
    assert r2["status"] == "ok" and r2.get("tier") != "no_op"
    assert r2["reextract"] is True, "still a re-extraction, so extract_kg resets its cache"
    assert r2["version"] == r1["version"]
    assert "edited" not in derived.read_text()
    assert r2["provenance"]["content_sha256"] == r1["provenance"]["content_sha256"]


def test_reextract_of_an_edited_markdown_never_bumps_the_version_without_registering(ingest_env, monkeypatch):
    """A conversion that does change the body bumps the version AND registers it."""
    from artmind.db import _registry_row_by_artmind_id

    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    derived = _derived(source)
    derived.write_text(derived.read_text().replace("Body v1.", "Body v1, edited."))
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["# Deck\n\nBody v2.\n"]))

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert r2["version"] == r1["version"] + 1
    row = _registry_row_by_artmind_id(r2["artmind_id"])
    assert row["content_sha256"] == r2["provenance"]["content_sha256"]


def test_docling_image_links_are_made_relative_to_the_markdown(tmp_path):
    """An absolute link would commit the home directory with the vault and send
    it to the LLM in every chunk that holds the image."""
    base = tmp_path / "markdowns"
    md = (
        f"Intro.\n\n![Image]({base}/Deck_artifacts/image_000000_ab.png)\n\n"
        f"![Image](<{base.resolve()}/Deck (1)_artifacts/image_000001_cd.png>)\n\n"
        "![Logo](https://example.com/logo.png)\n"
    )

    out = ing._relativise_image_links(md, base)

    assert str(tmp_path) not in out
    assert "![Image](Deck_artifacts/image_000000_ab.png)" in out
    assert "![Image](<Deck (1)_artifacts/image_000001_cd.png>)" in out
    assert "![Logo](https://example.com/logo.png)" in out


# ── .docx conversion and re-conversion ─────────────────────────────────────────


def _fake_docling_run(markdowns, *, md, image=None, calls=None):
    """A `run_command` stand-in for the docling CLI: writes `md` into
    `markdowns`, plus `image` as an exported picture."""
    def run(cmd, cwd=None):
        if calls is not None:
            calls.append(cmd)
        stem = cmd.rsplit("/", 1)[-1].rstrip('"').rsplit(".", 1)[0]
        (markdowns / f"{stem}.md").write_text(md, encoding="utf-8")
        if image is not None:
            artifacts = markdowns / f"{stem}_artifacts"
            artifacts.mkdir(exist_ok=True)
            (artifacts / image).write_bytes(b"png")
        return 0, "", ""
    return run


def _no_cli(cmd, cwd=None):
    raise AssertionError("a .docx is not converted by the docling CLI")


def test_a_docx_is_converted_in_process_with_its_prepared_copy_under_logs(ingest_env, monkeypatch):
    import artmind.docx_convert as dc

    seen = {}

    def convert(source, md_file, *, work_dir=None):
        seen.update(source=source, md_file=md_file, work_dir=work_dir)
        md_file.write_text("Body.\n\n> [!comment] Comment\n> A: Note.", encoding="utf-8")
        return {"comments": 1}

    monkeypatch.setattr(ing, "run_command", _no_cli)
    monkeypatch.setattr(ing, "LOGS_DIR", ing.MARKDOWNS_DIR.parent / "logs")
    monkeypatch.setattr(dc, "convert_docx", convert)
    source = ing.MARKDOWNS_DIR.parent / "report.docx"

    body, err = ing._convert_binary_via_docling(source, "m", key="report")

    assert err == {"conversion": {
        "render_version": 1, "comments": 1, "page_check": "skipped", "why": "a .docx has no pages",
    }}
    assert body == "Body.\n\n> [!comment] Comment\n> A: Note."
    assert seen == {"source": source, "md_file": ing.MARKDOWNS_DIR / "report.md", "work_dir": ing.LOGS_DIR}


def test_a_failed_docx_conversion_is_a_failed_file(ingest_env, monkeypatch):
    import artmind.docx_convert as dc

    def convert(source, md_file, *, work_dir=None):
        raise ValueError("not a zip file")

    monkeypatch.setattr(ing, "run_command", _no_cli)
    monkeypatch.setattr(ing, "LOGS_DIR", ing.MARKDOWNS_DIR.parent / "logs")
    monkeypatch.setattr(dc, "convert_docx", convert)

    body, err = ing._convert_binary_via_docling(ing.MARKDOWNS_DIR.parent / "report.docx", "m", key="report")

    assert body is None
    assert err == {"status": "failed", "error": "Docling conversion failed"}


def test_a_pdf_conversion_runs_the_docling_cli(ingest_env, monkeypatch):
    calls = []
    monkeypatch.setattr(ing, "run_command", _fake_docling_run(ing.MARKDOWNS_DIR, md="Text.", calls=calls))

    body, _ = ing._convert_binary_via_docling(_paper(), "m", key="paper")

    assert body == "Text."
    assert calls[0].startswith("uv run docling --to md --to json --image-export-mode referenced")


def test_image_descriptions_are_reused_only_when_asked(ingest_env, monkeypatch):
    image = "image_000000_ab.png"
    md = f"Intro.\n\n![Image]({ing.MARKDOWNS_DIR}/paper_artifacts/{image})"
    monkeypatch.setattr(ing, "run_command", _fake_docling_run(ing.MARKDOWNS_DIR, md=md, image=image))
    described = []

    def describe(path, model):
        described.append(path.name)
        return "A red square."

    monkeypatch.setattr(ing, "_describe_image", describe)

    first, _ = ing._convert_binary_via_docling(_paper(), "m", key="paper")
    (ing.MARKDOWNS_DIR / "paper_artifacts" / f"{image}_desc.md").write_text("A stored description.")
    reused, _ = ing._convert_binary_via_docling(
        _paper(), "m", key="paper", reuse_image_descriptions=True,
    )
    # another model: the content cache (image_descriptions) answers the same model
    fresh, _ = ing._convert_binary_via_docling(_paper(), "m2", key="paper")

    assert described == [image, image], "no model call when the stored description is reused"
    assert first == fresh == "Intro.\n\nA red square."
    assert reused == "Intro.\n\nA stored description."


def _docx_source(ingest_env):
    vault, deck = ingest_env
    source = deck.with_name("report.docx")
    source.write_bytes(b"fake docx v1")
    return source


def test_reextract_of_an_unchanged_docx_converts_it_again_reusing_image_descriptions(ingest_env, monkeypatch):
    """A .docx converted before its comments were written inline gains them on
    --reextract: it is converted again (no model call for its images), and the
    version bumps only because the body changed."""
    source = _docx_source(ingest_env)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["Body.\n"]))
    r1 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1)
    seen = []

    def convert(dest_path, image_model, **kwargs):
        seen.append(kwargs)
        return "Body.\n\n> [!comment]\n> Noted.\n", {}

    monkeypatch.setattr(ing, "_convert_binary_via_docling", convert)

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert seen == [{"key": _derived(source).stem, "reuse_image_descriptions": True, "describe_images": True}]
    assert r2["status"] == "ok" and r2["reextract"] is True
    assert r2["artmind_id"] == r1["artmind_id"]
    assert r2["version"] == r1["version"] + 1
    assert "> [!comment]" in _derived(source).read_text()


def test_reextract_of_an_unchanged_docx_with_the_same_body_keeps_its_version(ingest_env, monkeypatch):
    source = _docx_source(ingest_env)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(["Body.\n", "Body.\n"]))
    r1 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r1)

    r2 = ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000, reextract=True)

    assert r2["reextract"] is True and "chunks_dir" in r2
    assert r2["version"] == r1["version"]


def test_an_ordinary_conversion_does_not_reuse_image_descriptions(ingest_env, monkeypatch):
    source = _docx_source(ingest_env)
    seen = []

    def convert(dest_path, image_model, **kwargs):
        seen.append(kwargs)
        return "Body.\n", {}

    monkeypatch.setattr(ing, "_convert_binary_via_docling", convert)

    ing.ingest_file(source, "gemma4:e4b", "general", chunk_size=6000)

    assert seen == [{"key": _derived(source).stem, "reuse_image_descriptions": False, "describe_images": True}]


def test_a_table_inside_an_image_description_is_laid_out_as_a_table(ingest_env, monkeypatch):
    """The image model transcribes a pictured table as markdown, glued to the
    line before it; it is put in after the body's tables were laid out."""
    image = "image_000000_ab.png"
    md = f"Intro.\n\n![Image]({ing.MARKDOWNS_DIR}/paper_artifacts/{image})\n\nAfter."
    monkeypatch.setattr(ing, "run_command", _fake_docling_run(ing.MARKDOWNS_DIR, md=md, image=image))
    monkeypatch.setattr(
        ing, "_describe_image",
        lambda path, model: "Clause 1.1 example:\n| Month   | Charge |\n|---------|--------|\n| Apr     | 10     |",
    )

    body, _ = ing._convert_binary_via_docling(_paper(), "m", key="paper")

    assert body == "Intro.\n\nClause 1.1 example:\n\n| Month | Charge |\n| - | - |\n| Apr | 10 |\n\nAfter."
    assert (ing.MARKDOWNS_DIR / "paper.md").read_text() == body


# ── a binary whose folder mapping now names another domain ────────────────────


def test_a_binary_mapped_to_another_domain_finds_its_old_extraction(ingest_env, monkeypatch):
    vault, source = ingest_env
    _converted_once(ingest_env, monkeypatch)

    plan = ing.plan_binary(source, "technical_paper")

    assert plan.staged_folder is not None and plan.staged_folder.parent.name == "general"
    assert plan.domain_changed is True
    assert plan.source_unchanged is True and plan.unchanged is False, "a domain change is not a no_op"
    assert ing.plan_binary(source, "general").unchanged is True, "the same domain still is"


def test_a_domain_change_reextracts_the_stored_markdown_under_the_new_domain(ingest_env, monkeypatch):
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    derived = _derived(source)
    _no_docling(monkeypatch)

    r2 = ing.ingest_file(source, "gemma4:e4b", "technical_paper", chunk_size=6000)

    assert r2["status"] == "ok" and r2["tier"] == "content" and r2["reextract"] is True
    assert r2["domain"] == "technical_paper"
    assert r2["artmind_id"] == r1["artmind_id"] and r2["version"] == r1["version"]
    assert r2["baseline_folder"] == str(ing._staging_dir("general", derived.stem))
    meta, _ = ing._parse_md_frontmatter(derived.read_text(encoding="utf-8"))
    assert meta == {"_artmind_id": r1["artmind_id"], "_domain": "technical_paper"}


def test_a_domain_change_extracts_into_the_new_domain_and_drops_the_old_folder(ingest_env, monkeypatch):
    vault, source = ingest_env
    r1 = _converted_once(ingest_env, monkeypatch)
    key = _derived(source).stem
    old = ing._staging_dir("general", key)
    (old / "summaries.json").write_text(json.dumps({"chunks": {}, "document": None}))
    _no_docling(monkeypatch)
    monkeypatch.setattr(ing, "_embed_text", lambda model, text: [0.0, 0.1])
    monkeypatch.setattr(
        ing, "_llm_extract",
        lambda step_name, *a, **k: ({"mentions": []} if step_name.endswith("_entities") else [], True),
    )
    seen = {}

    def summarise(chunks, *, prior, **k):
        seen["prior"] = prior
        return {"chunks": {}, "document": None}, []

    monkeypatch.setattr(ing, "_summarise_chunks", summarise)
    r2 = ing.ingest_file(source, "gemma4:e4b", "technical_paper", chunk_size=6000)
    folder = ing.extract_kg(r2, "technical_paper", max_workers=1)

    assert folder == ing._staging_dir("technical_paper", key)
    assert json.loads((folder / "document.json").read_text())["id"] == r1["artmind_id"]
    assert not old.exists(), "one id, one staging folder"
    assert seen["prior"] == {"chunks": {}, "document": None}, "the old folder's summaries are reused"


def test_the_sync_plan_reports_a_binary_domain_change(ingest_env, monkeypatch):
    from artmind import ingest_plan

    vault, source = ingest_env
    _converted_once(ingest_env, monkeypatch)

    entry = ingest_plan.plan_file(
        source, domain="technical_paper", set_domain=None, fork=False, adopt=False, reextract=False,
        chunk_size=6000, root=None,
    )

    assert entry["tier"] == "content" and entry["reason"] == "domain_change"
    assert not entry.get("estimated"), "chunks come from the stored markdown"

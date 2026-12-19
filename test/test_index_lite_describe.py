"""index_lite conversion and descriptions (plan T3). Stubbed LLM and conversion; invented files."""

import json
from pathlib import Path

import pytest

from artmind.index_lite import convert, describe
from artmind.index_lite.config import RootConfig
from artmind.index_lite.run import run_root


@pytest.fixture(autouse=True)
def _logs(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")


@pytest.fixture
def llm(monkeypatch):
    """The text seam: records prompts, answers with a fixed line."""
    calls = []

    def fake(model, prompt):
        calls.append((model, prompt))
        return "  A quarterly bank statement, March 2026.\nextra line  "

    monkeypatch.setattr(describe, "_describe_llm", fake)
    return calls


@pytest.fixture
def images(monkeypatch):
    calls = []

    def fake(model, image):
        calls.append(image.name)
        return "A bar chart of monthly spend"

    monkeypatch.setattr(describe, "_describe_image_llm", fake)
    return calls


def _root(path: Path, **kw) -> RootConfig:
    return RootConfig(name="docs", path=path, mode="files", **kw)


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    return vault


def _desc(model="m"):
    return describe.Describer(model=model, img_model="img")


def test_a_second_run_over_unchanged_files_makes_no_call(tmp_path, llm):
    docs = tmp_path / "docs"
    (docs / "Bank").mkdir(parents=True)
    (docs / "Bank" / "statement.txt").write_text("Account 1234, March 2026")
    vault = _vault(tmp_path)

    first = run_root(_root(docs), vault, describer=_desc())
    second = run_root(_root(docs), vault, describer=_desc())

    assert (first.llm_calls, second.llm_calls, second.unchanged) == (1, 0, 1)
    assert len(llm) == 1
    assert "A quarterly bank statement, March 2026." in (vault / "Index/docs/index.md").read_text()


def test_changed_content_is_described_again_and_a_revert_hits_the_cache(tmp_path, llm):
    docs = tmp_path / "docs"
    docs.mkdir()
    note = docs / "a.txt"
    note.write_text("first version")
    vault = _vault(tmp_path)
    run_root(_root(docs), vault, describer=_desc())

    note.write_text("second version, longer")
    changed = run_root(_root(docs), vault, describer=_desc())
    note.write_text("first version")
    reverted = run_root(_root(docs), vault, describer=_desc())

    assert (changed.changed, changed.llm_calls) == (1, 1)
    assert (reverted.llm_calls, reverted.cache_hits) == (0, 1)


def test_a_prompt_version_or_model_change_misses_the_cache(tmp_path, llm, monkeypatch):
    d = _desc()
    assert d.describe(content_sha="s", name="a.txt", folder=".", sample="x")
    assert d.describe(content_sha="s", name="a.txt", folder=".", sample="x")
    assert len(llm) == 1
    _desc(model="other").describe(content_sha="s", name="a.txt", folder=".", sample="x")
    monkeypatch.setattr(describe, "INDEX_DESC_PROMPT_VERSION", 2)
    _desc().describe(content_sha="s", name="a.txt", folder=".", sample="x")
    assert len(llm) == 3


def test_the_description_is_one_cleaned_line_within_the_limit():
    assert describe.clean('  "A statement | March"\nmore') == "A statement / March"
    long = describe.clean("word " * 100)
    assert len(long) <= describe.DESCRIPTION_CHARS + 1 and long.endswith("…")
    assert describe.clean("   \n  ") is None


def test_a_provider_failure_is_a_failed_row_and_the_run_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(describe, "_describe_llm", lambda model, prompt: None)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("text")
    (docs / "b.txt").write_text("more")
    vault = _vault(tmp_path)

    result = run_root(_root(docs), vault, describer=_desc())

    assert result.written and result.failed == 2 and result.name_only == 0
    assert any("description call failed" in w for w in result.warnings)
    assert "name only: the description call failed" in (vault / "Index/docs/index.md").read_text()


def test_the_temp_conversion_is_gone_after_the_run_also_when_it_fails(tmp_path, llm, monkeypatch):
    seen = []

    def fake_convert(source, out_dir, *, images):
        seen.append(out_dir)
        md = out_dir / f"{source.stem}.md"
        md.write_text("Converted text of a slide deck")
        return md

    monkeypatch.setattr(convert, "_convert", fake_convert)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "deck.pptx").write_bytes(b"pptx")
    vault = _vault(tmp_path)

    result = run_root(_root(docs), vault, describer=_desc())

    assert result.conversions == 1 and seen and not seen[0].exists()

    def boom(model, prompt):
        raise RuntimeError("provider down")

    monkeypatch.setattr(describe.Describer, "describe", lambda self, **kw: boom(None, None))
    (docs / "deck.pptx").write_bytes(b"pptx v2")
    failed = run_root(_root(docs), vault, describer=_desc())   # one file's error never ends the run
    assert failed.failed == 1 and any("provider down" in w for w in failed.warnings)
    assert not seen[-1].exists()
    assert not convert.tmp_root().exists()


def test_a_cached_description_needs_no_conversion(tmp_path, llm, monkeypatch):
    converted = []
    monkeypatch.setattr(convert, "_convert", lambda s, o, images: converted.append(s) or _md(o, s))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "deck.pptx").write_bytes(b"pptx")
    vault = _vault(tmp_path)
    run_root(_root(docs), vault, describer=_desc())

    run_root(_root(docs), vault, rebuild=True, describer=_desc())

    assert len(converted) == 1


def _md(out_dir, source):
    md = out_dir / f"{source.stem}.md"
    md.write_text("text")
    return md


def test_audio_and_unknown_files_are_name_only_with_a_reason(tmp_path, llm):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "call.m4a").write_bytes(b"audio")
    (docs / "blob.bin").write_bytes(b"\x00")
    vault = _vault(tmp_path)

    result = run_root(_root(docs), vault, describer=_desc())

    assert (result.llm_calls, result.name_only) == (0, 2)
    index = (vault / "Index/docs/index.md").read_text()
    assert "audio is not transcribed" in index and "no reader for .bin" in index


def test_images_are_name_only_and_never_sent_with_images_off(tmp_path, llm, images, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "scan.png").write_bytes(b"png")
    modes = []
    monkeypatch.setattr(convert, "_convert", lambda s, o, images: modes.append(images) or _md(o, s))
    (docs / "report.pdf").write_bytes(b"pdf")

    result = run_root(_root(docs), _vault(tmp_path), describer=_desc())

    assert images == [] and result.image_calls == 0
    assert modes == [False]   # docling asked to export no images


def test_images_on_describes_image_files_once_each_cached(tmp_path, llm, images):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "scan.png").write_bytes(b"png bytes")
    vault = _vault(tmp_path)

    first = run_root(_root(docs, images=True), vault, describer=_desc())
    run_root(_root(docs, images=True), vault, rebuild=True, describer=_desc())

    assert images == ["scan.png"] and first.image_calls == 1
    assert "A bar chart of monthly spend" in (vault / "Index/docs/index.md").read_text()


def test_html_is_described_from_its_text_and_never_calls_the_image_model(tmp_path, llm, images, monkeypatch):
    called = {}

    def fake_html(source, md, **kwargs):
        called["html"] = source.name
        md.write_text("Supplier terms page ![logo](x_artifacts/logo.png)")
        (md.parent / f"{md.stem}_artifacts").mkdir()
        (md.parent / f"{md.stem}_artifacts" / "logo.png").write_bytes(b"png")
        return {}

    import artmind.html_convert as html_convert

    monkeypatch.setattr(html_convert, "convert_html", fake_html)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "terms.html").write_text("<html>terms</html>")

    run_root(_root(docs, images=True), _vault(tmp_path), describer=_desc())

    assert called == {"html": "terms.html"} and images == []
    assert "Supplier terms page" in llm[0][1]


def test_xlsx_sends_sheet_names_headers_and_first_rows_only(tmp_path, llm):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["Month", "Spend"])
    for i in range(50):
        sheet.append([f"m{i}", i * 100])
    docs = tmp_path / "docs"
    docs.mkdir()
    book.save(docs / "plan.xlsx")

    run_root(_root(docs), _vault(tmp_path), describer=_desc())

    prompt = llm[0][1]
    assert "Sheet: Budget" in prompt and "Month | Spend" in prompt and "m4 | 400" in prompt
    assert "m5 |" not in prompt and "m49" not in prompt


def test_a_text_file_is_sampled_at_the_cap(tmp_path, llm, monkeypatch):
    monkeypatch.setenv("ARTMIND_INDEX_SAMPLE_CHARS", "600")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "long.txt").write_text("x" * 5000 + "TAIL")

    run_root(_root(docs), _vault(tmp_path), describer=_desc())

    assert "x" * 600 in llm[0][1] and "x" * 601 not in llm[0][1] and "TAIL" not in llm[0][1]


def test_the_cap_defers_the_rest_and_the_next_run_continues(tmp_path, llm):
    docs = tmp_path / "docs"
    docs.mkdir()
    for i in range(5):
        (docs / f"n{i}.txt").write_text(f"note {i}")
    (docs / "song.m4a").write_bytes(b"a")   # name-only: never counts against the cap
    vault = _vault(tmp_path)

    first = run_root(_root(docs, max_files=2), vault, describer=_desc())
    second = run_root(_root(docs, max_files=2), vault, describer=_desc())
    third = run_root(_root(docs, max_files=2), vault, describer=_desc())

    assert (first.llm_calls, first.deferred) == (2, 3)
    assert any("3 more file(s) deferred" in w for w in first.warnings)
    assert (second.llm_calls, second.deferred) == (2, 1)
    assert (third.llm_calls, third.deferred, third.described) == (1, 0, 5)


def test_llm_off_makes_no_call_and_lists_names(tmp_path, llm):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "licence.txt").write_text("private")

    result = run_root(_root(docs, llm=False), _vault(tmp_path), describer=_desc())

    assert llm == [] and result.name_only == 1
    assert "`llm: off`" in (tmp_path / "vault/Index/docs/index.md").read_text()


def test_cache_entries_hold_no_file_content(tmp_path, llm):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "secret.txt").write_text("SECRET-ACCOUNT-NUMBER")
    run_root(_root(docs), _vault(tmp_path), describer=_desc())

    for entry in describe.cache_dir().iterdir():
        assert "SECRET-ACCOUNT-NUMBER" not in entry.read_text()
        assert set(json.loads(entry.read_text())) == {"description", "prompt_version", "model"}


def _text_pdf(path: Path, text: str) -> None:
    import pypdfium2.raw as pdfium_c
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    page = pdf.new_page(595, 842)
    font = pdfium_c.FPDFText_LoadStandardFont(pdf.raw, b"Helvetica")
    for i, line in enumerate(text.split("\n")):
        obj = pdfium_c.FPDFPageObj_NewTextObj(pdf.raw, b"Helvetica", 10.0)
        encoded = (line + "\x00").encode("utf-16-le")
        import ctypes

        buf = (ctypes.c_ushort * (len(encoded) // 2)).from_buffer_copy(encoded)
        pdfium_c.FPDFText_SetText(obj, buf)
        pdfium_c.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40, 800 - 14 * i)
        pdfium_c.FPDFPage_InsertObject(page.raw, obj)
    pdfium_c.FPDFPage_GenerateContent(page.raw)
    pdfium_c.FPDFFont_Close(font) if hasattr(pdfium_c, "FPDFFont_Close") else None
    page.close()
    pdf.save(str(path))
    pdf.close()


INVENTED = "\n".join(f"Invented statement line {i} about a fictional hatchback service plan" for i in range(12))


def test_a_pdf_with_a_text_layer_is_read_without_docling(tmp_path, llm, monkeypatch):
    monkeypatch.setattr(convert, "_convert", lambda *a, **k: pytest.fail("docling must not run"))
    docs = tmp_path / "docs"
    docs.mkdir()
    _text_pdf(docs / "plan.pdf", INVENTED)

    result = run_root(_root(docs), _vault(tmp_path), describer=_desc())

    assert result.conversions == 0 and result.llm_calls == 1
    assert "fictional hatchback" in llm[0][1]


def test_the_pdf_sample_stops_at_the_cap(tmp_path):
    _text_pdf(tmp_path / "plan.pdf", INVENTED)

    got = convert.text_for(tmp_path / "plan.pdf", "plan.pdf", tmp_path, limit=100, images=False)

    assert got.text is not None and len(got.text) == 100 and not got.converted


def test_a_pdf_with_too_little_text_goes_to_docling(tmp_path, monkeypatch):
    converted = []
    monkeypatch.setattr(convert, "_convert", lambda s, o, images: converted.append(s) or _md(o, s))
    _text_pdf(tmp_path / "scan.pdf", "Page 1")

    got = convert.text_for(tmp_path / "scan.pdf", "scan.pdf", tmp_path, limit=4000, images=False)

    assert converted and got.converted and got.text == "text"


def test_with_images_on_a_text_pdf_still_goes_to_docling(tmp_path, monkeypatch):
    converted = []
    monkeypatch.setattr(convert, "_convert", lambda s, o, images: converted.append(images) or _md(o, s))
    _text_pdf(tmp_path / "plan.pdf", INVENTED)

    convert.text_for(tmp_path / "plan.pdf", "plan.pdf", tmp_path, limit=4000, images=True, describe_image=lambda p: None)

    assert converted == [True]


def test_a_failed_description_is_retried_by_the_next_run(tmp_path, monkeypatch):
    answers = iter([None, "An invented note"])
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: next(answers))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("invented")
    vault = _vault(tmp_path)

    first = run_root(_root(docs), vault, describer=_desc())
    second = run_root(_root(docs), vault, describer=_desc())
    third = run_root(_root(docs), vault, describer=_desc())

    assert (first.failed, first.llm_calls) == (1, 1)
    assert (second.described, second.llm_calls) == (1, 1)
    assert third.llm_calls == 0

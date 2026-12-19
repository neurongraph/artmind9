"""index_lite reads old Office files (.doc, .ppt, .xls) through LibreOffice: converted to their
modern form in the run's temp folder, then the .docx/.pptx conversion or the .xlsx table sample.
Without LibreOffice they stay name-only, and a later run reads them once it is installed."""

from pathlib import Path

import pytest

from artmind.index_lite import convert, describe
from artmind.index_lite import sidecar as sc
from artmind.index_lite.config import RootConfig
from artmind.index_lite.run import run_root


@pytest.fixture(autouse=True)
def _logs(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "An invented file.")
    yield


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    return vault


def _root(path: Path) -> RootConfig:
    return RootConfig(name="docs", path=path, mode="files")


def _with_soffice(monkeypatch, path="/opt/soffice"):
    monkeypatch.setattr(convert, "soffice", lambda: path)


@pytest.mark.parametrize("name, kind", [("a.doc", "legacy"), ("a.PPT", "legacy"), ("a.xls", "legacy"),
                                        ("a.rtf", "legacy"), ("a.lwp", "none")])
def test_old_office_files_are_legacy_when_libreoffice_is_there(name, kind, monkeypatch):
    _with_soffice(monkeypatch)
    assert convert.kind_of(name, images=False) == kind


def test_without_libreoffice_they_are_name_only_naming_the_fix(monkeypatch):
    _with_soffice(monkeypatch, None)
    assert convert.kind_of("a.doc", images=False) == "none"
    assert "brew install --cask libreoffice" in convert.name_only_reason("a.doc", images=False)


def test_the_libreoffice_command_converts_to_the_modern_form(tmp_path, monkeypatch):
    _with_soffice(monkeypatch)
    seen = {}

    def fake_group(argv, cwd, timeout, extra_env=None):
        seen.update(argv=argv, timeout=timeout)
        work = Path(argv[argv.index("--outdir") + 1])
        (work / "deck.pptx").write_bytes(b"pptx")
        return 0, "", ""

    monkeypatch.setattr(convert, "_run_group", fake_group)
    monkeypatch.setenv(convert.SOFFICE_TIMEOUT_ENV, "45")
    made = convert._legacy_to_modern(tmp_path / "deck.ppt", tmp_path)

    argv = seen["argv"]
    assert made.suffix == ".pptx" and made.parent.parent == tmp_path
    assert argv[0] == "/opt/soffice" and "--headless" in argv
    assert argv[argv.index("--convert-to") + 1] == "pptx"
    assert any(a.startswith("-env:UserInstallation=file://") for a in argv)
    assert seen["timeout"] == 45


def test_a_doc_is_described_through_the_docx_path(tmp_path, monkeypatch):
    _with_soffice(monkeypatch)
    converted = []

    def to_modern(source, out_dir):
        made = out_dir / f"{source.stem}.docx"
        made.write_bytes(b"docx")
        return made

    def fake_convert(source, out_dir, *, images):
        converted.append((source.suffix, images))
        md = out_dir / f"{source.stem}.md"
        md.write_text("An invented memo about travel claims")
        return md

    monkeypatch.setattr(convert, "_legacy_to_modern", to_modern)
    monkeypatch.setattr(convert, "_convert", fake_convert)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "memo.doc").write_bytes(b"doc")

    result = run_root(_root(docs), _vault(tmp_path), describer=describe.Describer(model="m", img_model="img"))

    assert converted == [(".docx", False)]
    assert result.described == 1 and result.conversions == 1


def test_an_xls_is_sampled_as_a_table_without_empty_cells(tmp_path, monkeypatch):
    from openpyxl import Workbook

    _with_soffice(monkeypatch)

    def to_modern(source, out_dir):
        book = Workbook()
        sheet = book.active
        sheet.title = "2011"
        sheet.append([None, None, "Invented holiday list", None, None])
        sheet.append([None, None, None])
        sheet.append(["1 Jan", None, "New Year"])
        made = out_dir / f"{source.stem}.xlsx"
        book.save(made)
        return made

    monkeypatch.setattr(convert, "_legacy_to_modern", to_modern)
    got = convert.text_for(tmp_path / "holidays.xls", "holidays.xls", tmp_path, limit=4000, images=False)

    assert got.text.splitlines() == ["## Sheet: 2011", "Invented holiday list", "1 Jan | New Year"]


def test_a_libreoffice_timeout_is_a_retryable_failure(tmp_path, monkeypatch):
    _with_soffice(monkeypatch)

    def stuck(source, out_dir):
        raise convert.ConversionTimeout("LibreOffice took longer than 90s")

    monkeypatch.setattr(convert, "_legacy_to_modern", stuck)
    got = convert.text_for(tmp_path / "a.doc", "a.doc", tmp_path, limit=4000, images=False)

    assert got.text is None and got.transient and "LibreOffice took longer" in got.why


def test_name_only_rows_are_read_once_libreoffice_is_installed(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "memo.doc").write_bytes(b"doc")
    vault = _vault(tmp_path)
    _with_soffice(monkeypatch, None)
    first = run_root(_root(docs), vault, describer=describe.Describer(model="m", img_model="img"))
    assert first.name_only == 1

    _with_soffice(monkeypatch)
    monkeypatch.setattr(convert, "_legacy_text", lambda path, out_dir, limit: convert.Converted("An invented memo", None, True))
    second = run_root(_root(docs), vault, describer=describe.Describer(model="m", img_model="img"))

    assert second.described == 1 and second.llm_calls == 1
    assert sc.load(vault / "Index/docs/index.sidecar.yaml").files["memo.doc"].source == "llm"

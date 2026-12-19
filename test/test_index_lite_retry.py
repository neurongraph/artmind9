"""index_lite retries: a passing failure (cloud-drive read error or timeout, docling timeout,
model call) is a `failed` row, retried up to MAX_ATTEMPTS runs while the file is unchanged, then
only with `retry_failed`; a long run checkpoints its index. Invented files, stubbed LLM."""

import time
from pathlib import Path

import pytest

from artmind.index_lite import convert, describe, run
from artmind.index_lite import sidecar as sc
from artmind.index_lite.config import RootConfig
from artmind.index_lite.run import run_root


@pytest.fixture(autouse=True)
def _logs(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "An invented file.")


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    return vault


def _root(path: Path) -> RootConfig:
    return RootConfig(name="docs", path=path, mode="files")


def _desc():
    return describe.Describer(model="m", img_model="img")


def _side(vault):
    return sc.load(vault / "Index/docs/index.sidecar.yaml")


def _docs(tmp_path, **files):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in files.items():
        (docs / name.replace("_", ".")).write_text(text)
    return docs


def test_a_read_error_is_a_failed_row_and_the_next_run_reads_it(tmp_path, monkeypatch):
    docs = _docs(tmp_path, a_txt="invented", b_txt="also invented")
    vault = _vault(tmp_path)
    real = run.sha256_file

    def flaky(path):
        if path.name == "a.txt":
            raise TimeoutError(60, "Operation timed out")
        return real(path)

    monkeypatch.setattr(run, "sha256_file", flaky)
    first = run_root(_root(docs), vault, describer=_desc())
    row = _side(vault).files["a.txt"]
    assert first.failed == 1 and first.described == 1
    assert (row.source, row.attempts) == ("failed", 1) and "TimeoutError" in row.why
    assert any("a.txt" in w and "retried by the next run" in w for w in first.warnings)

    monkeypatch.setattr(run, "sha256_file", real)
    second = run_root(_root(docs), vault, describer=_desc())
    assert second.failed == 0 and second.described == 2 and second.llm_calls == 1


def test_a_read_that_never_answers_is_cut_by_the_read_timeout(tmp_path, monkeypatch):
    docs = _docs(tmp_path, a_txt="invented")
    vault = _vault(tmp_path)
    monkeypatch.setenv(run.READ_TIMEOUT_ENV, "5")
    monkeypatch.setattr(run, "read_timeout", lambda env=None: 0.2)
    monkeypatch.setattr(run, "sha256_file", lambda path: time.sleep(5))

    started = time.monotonic()
    result = run_root(_root(docs), vault, describer=_desc())

    assert time.monotonic() - started < 3
    assert result.failed == 1 and "longer than" in _side(vault).files["a.txt"].why


def test_retries_stop_after_max_attempts_until_retry_failed(tmp_path, monkeypatch):
    docs = _docs(tmp_path, a_txt="invented")
    vault = _vault(tmp_path)
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: None)

    calls = [run_root(_root(docs), vault, describer=_desc()).llm_calls for _ in range(sc.MAX_ATTEMPTS + 1)]
    assert calls == [1] * sc.MAX_ATTEMPTS + [0]
    assert _side(vault).files["a.txt"].attempts == sc.MAX_ATTEMPTS

    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "An invented file.")
    again = run_root(_root(docs), vault, describer=_desc(), retry_failed=True)
    assert again.llm_calls == 1 and again.described == 1
    assert _side(vault).files["a.txt"].source == "llm"


def test_a_changed_failed_file_starts_its_attempts_again(tmp_path, monkeypatch):
    docs = _docs(tmp_path, a_txt="invented")
    vault = _vault(tmp_path)
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: None)
    for _ in range(sc.MAX_ATTEMPTS):
        run_root(_root(docs), vault, describer=_desc())
    (docs / "a.txt").write_text("invented, edited and longer")

    result = run_root(_root(docs), vault, describer=_desc())

    assert result.llm_calls == 1 and _side(vault).files["a.txt"].attempts == 1


def test_a_lasting_reason_stays_name_only_and_is_not_retried(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "clip.mp4").write_bytes(b"video")
    vault = _vault(tmp_path)

    first = run_root(_root(docs), vault, describer=_desc())
    row = _side(vault).files["clip.mp4"]

    assert first.name_only == 1 and first.failed == 0 and row.source == "name-only"
    assert row.sha256 is None     # never read: a cloud-only video is not downloaded to be listed
    assert run_root(_root(docs), vault, describer=_desc()).unchanged == 1


def test_a_docling_timeout_falls_back_to_a_thin_text_layer(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "scan.pdf").write_bytes(b"%PDF")
    vault = _vault(tmp_path)
    monkeypatch.setattr(convert, "_pdf_text", lambda path, limit: "Invoice 42")   # too thin to skip docling

    def stuck(source, out_dir, *, images):
        raise convert.DoclingTimeout("docling took longer than 90s")

    monkeypatch.setattr(convert, "_convert", stuck)
    result = run_root(_root(docs), vault, describer=_desc())

    assert result.described == 1 and result.failed == 0
    assert any("longer than 90s" in w for w in result.warnings)


def test_a_long_run_checkpoints_its_index(tmp_path, monkeypatch):
    docs = _docs(tmp_path, a_txt="one", b_txt="two")
    vault = _vault(tmp_path)
    monkeypatch.setattr(run, "CHECKPOINT_S", 0)
    seen = []

    def answer(model, prompt):
        side = vault / "Index/docs/index.sidecar.yaml"
        seen.append(sorted(sc.load(side).files) if side.exists() else None)
        return "An invented file."

    monkeypatch.setattr(describe, "_describe_llm", answer)
    run_root(_root(docs), vault, describer=_desc())

    assert seen == [None, ["a.txt"]]     # b.txt's call saw a.txt already saved


def test_status_counts_failed_rows(tmp_path, monkeypatch):
    from artmind.index_lite import commands

    docs = _docs(tmp_path, a_txt="invented")
    vault = _vault(tmp_path)
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: None)
    run_root(_root(docs), vault, describer=_desc())

    assert commands.status_of([_root(docs)], vault)[0]["failed"] == 1


def test_progress_lists_only_files_that_are_read(tmp_path, capsys):
    docs = _docs(tmp_path, a_txt="invented")
    (docs / "clip.mp4").write_bytes(b"video")
    run_root(_root(docs), _vault(tmp_path), describer=_desc())

    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("index-lite:")]
    assert len(lines) == 1 and "docs 1/1 a.txt" in lines[0]

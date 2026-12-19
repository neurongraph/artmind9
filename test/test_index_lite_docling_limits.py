"""index_lite docling limits and per-file progress: a stuck conversion is killed (with the child
`uv run` started) and becomes a name-only row; every file read prints one stderr line."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from artmind.index_lite import convert, describe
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


@pytest.mark.parametrize("raw, want", [(None, 90), ("", 90), ("x", 90), ("5", 10), ("45", 45), ("99999", 3600)])
def test_docling_timeout_reads_its_variable_within_bounds(raw, want):
    env = {} if raw is None else {convert.DOCLING_TIMEOUT_ENV: raw}
    assert convert.docling_timeout(env) == want


@pytest.mark.parametrize("raw, want", [(None, 5), ("0", 1), ("12", 12), ("900", 200)])
def test_docling_pages_reads_its_variable_within_bounds(raw, want):
    env = {} if raw is None else {convert.DOCLING_PAGES_ENV: raw}
    assert convert.docling_pages(env) == want


def test_the_docling_command_converts_only_the_opening_pages(tmp_path, monkeypatch):
    seen = {}

    def fake_run(argv, cwd, timeout):
        seen.update(argv=argv, timeout=timeout)
        (tmp_path / "deck.md").write_text("text")
        return 0, "", ""

    monkeypatch.setattr(convert, "_run_docling", fake_run)
    monkeypatch.setenv(convert.DOCLING_PAGES_ENV, "3")
    monkeypatch.setenv(convert.DOCLING_TIMEOUT_ENV, "40")
    convert._docling_cli(tmp_path / "deck.pptx", tmp_path, images=False)
    argv = seen["argv"]
    assert argv[argv.index("--page-range") + 1] == "1-3"
    assert seen["timeout"] == 40


def test_a_timed_out_run_kills_its_whole_process_group(tmp_path):
    """The parent stands in for `uv run`, its child for docling: both must be gone."""
    pid_file = tmp_path / "child.pid"
    script = (f"import subprocess, sys, time; "
              f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
              f"open({str(pid_file)!r}, 'w').write(str(c.pid)); time.sleep(60)")
    started = time.monotonic()
    with pytest.raises(convert.DoclingTimeout):
        convert._run_docling([sys.executable, "-c", script], tmp_path, timeout=2)
    assert time.monotonic() - started < 15
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail("docling's child process outlived the timeout")


def test_a_docling_timeout_is_a_failed_row_with_a_warning(tmp_path, monkeypatch, capsys):
    def stuck(source, out_dir, *, images):
        raise convert.DoclingTimeout("docling took longer than 90s")

    monkeypatch.setattr(convert, "_convert", stuck)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "deck.pptx").write_bytes(b"pptx")
    (docs / "a.txt").write_text("invented note")
    vault = _vault(tmp_path)

    result = run_root(_root(docs), vault, describer=describe.Describer(model="m", img_model="img"))

    assert any("deck.pptx" in w and "longer than 90s" in w for w in result.warnings)
    assert result.described == 1 and result.failed == 1 and result.name_only == 0
    err = capsys.readouterr().err
    assert "index-lite: docs 1/2 a.txt (text+llm," in err
    assert "index-lite: docs 2/2 deck.pptx (failed, attempt 1," in err


def test_progress_says_cache_on_a_second_run(tmp_path, capsys):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("invented note")
    vault = _vault(tmp_path)
    run_root(_root(docs), vault, describer=describe.Describer(model="m", img_model="img"), rebuild=True)
    capsys.readouterr()

    run_root(_root(docs), vault, describer=describe.Describer(model="m", img_model="img"), rebuild=True)

    assert "index-lite: docs 1/1 a.txt (cache," in capsys.readouterr().err

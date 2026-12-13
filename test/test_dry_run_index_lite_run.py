"""`index-lite run --dryRun` (plan T7, spec R7): a stat walk only — no content read, no
conversion, no LLM call, no file written anywhere — and an effect naming what the real run
then writes. Its LLM count is an upper bound, so the two effects differ only there."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from _dry_run import assert_effect_shape
from artmind.cli import cli
# Imported before any patching: a module first imported while `walk.sha256_file` is patched
# would bind the stub for good.
from artmind.index_lite import convert, describe, harvest, readme, run, sidecar, walk


@pytest.fixture
def setup(tmp_path, monkeypatch):
    import paths

    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    docs = tmp_path / "docs"
    (docs / "Bank").mkdir(parents=True)
    (docs / "Bank" / "statement.txt").write_text("invented statement")
    (docs / "song.m4a").write_bytes(b"audio")
    work = tmp_path / "work"
    (work / "clientA" / "_baseline").mkdir(parents=True)
    (work / "clientA" / "deck.txt").write_text("invented deck text")
    (work / "clientA" / "_baseline" / "n.md").write_text(
        "---\n_baseline_for: Research/n.md\n_baseline_project: clientA\n---\nInvented.\n")
    (vault / ".artmind" / "index_lite.yaml").write_text(
        f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n  - {{name: work, path: '{work}', mode: project}}\n")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(paths, "ARTMIND_HOME", vault / ".artmind")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return vault, docs, work


def _run(*args):
    return CliRunner().invoke(cli, ["index-lite", "run", *args, "--compact"])


def _snapshot(*roots: Path) -> dict:
    return {str(p): p.read_bytes() for r in roots for p in sorted(r.rglob("*")) if p.is_file()}


def test_the_dry_run_reads_converts_sends_and_writes_nothing(setup, tmp_path, monkeypatch):
    vault, docs, work = setup
    before = _snapshot(vault, docs, work)
    forbidden = AssertionError("touched content on a dry run")

    def refuse(*a, **k):
        raise forbidden

    monkeypatch.setattr(walk, "sha256_file", refuse)
    monkeypatch.setattr(sidecar, "atomic_write_text", refuse)
    monkeypatch.setattr(run, "sha256_file", refuse)
    monkeypatch.setattr(harvest, "sha256_file", refuse)
    monkeypatch.setattr(convert, "text_for", refuse)
    monkeypatch.setattr(describe, "_describe_llm", refuse)
    monkeypatch.setattr(describe, "_describe_image_llm", refuse)
    monkeypatch.setattr(readme, "_readme_llm", refuse)

    result = _run("--dryRun")

    assert result.exit_code == 0, result.output
    assert _snapshot(vault, docs, work) == before
    assert not (tmp_path / "logs").exists()
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True and payload["command"] == "index-lite run"
    assert_effect_shape(payload["effect"], llm_calls=2)
    kinds = {c["kind"]: c for c in payload["effect"]["changes"]}
    assert kinds["index_write"]["sample"] == ["Index/docs/index.md", "Index/work/index.md"]
    assert kinds["readme_regenerate"]["sample"] == ["work:clientA (created)"]
    assert kinds["harvest_note"]["sample"] == ["clientA/_baseline/n.md -> _Inbox/n.md"]
    assert payload["effect"]["travels"] is True
    assert payload["effect"]["llm"]["est_cost_usd"] > 0


def test_the_real_run_writes_what_the_dry_run_named(setup, monkeypatch):
    vault, docs, work = setup
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "an invented file")
    monkeypatch.setattr(readme, "_readme_llm", lambda m, p: "## Summary\nAn invented project.\n")
    monkeypatch.setattr(describe, "text_model", lambda: "m")

    dry_result = _run("--dryRun")
    assert dry_result.exit_code == 0, dry_result.output
    dry = json.loads(dry_result.stdout)
    real_result = _run()
    assert real_result.exit_code == 0, real_result.output
    real = json.loads(real_result.stdout)

    assert "dry_run" not in real
    plan = {c["kind"]: c["sample"] for c in dry["effect"]["changes"]}
    done = {c["kind"]: c["sample"] for c in real["effect"]["changes"]}
    assert plan == done
    assert real["effect"]["llm"]["calls"] <= dry["effect"]["llm"]["calls"]
    for rel in plan["index_write"]:
        assert (vault / rel).is_file()
    assert (vault / "_Inbox" / "n.md").is_file() and (work / "clientA" / "README.md").is_file()

    again = json.loads(_run("--dryRun").stdout)
    assert again["effect"]["llm"]["calls"] == 0
    assert [c["kind"] for c in again["effect"]["changes"]] == ["index_write"]

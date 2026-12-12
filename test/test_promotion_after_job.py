"""Promotion runs after every job and every sync, single-file ones included (plan P4b review fix B)."""
import json
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

import artmind.cli as cli
import artmind.ingest as ing
import artmind.worker as worker_module
import paths
from artmind.jobs import _create_job, _get_finalize, _get_job_status
from artmind.vocabulary import promote

from _vocabulary_cli import voc_home  # noqa: F401
from test_vocabulary_promote import _scoped, _stage, linking  # noqa: F401


@pytest.fixture
def worker_env(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "WORKER_PID_FILE", tmp_path / "worker.pid")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", None)
    monkeypatch.setattr(worker_module, "ARTMIND_VAULT_DIR", None)
    monkeypatch.setattr(worker_module, "ingest_file",
                        lambda path, *a, **k: {"status": "ok", "sha256": f"sha-{path}", "domain": "journal"})
    monkeypatch.setattr(worker_module, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(worker_module, "kg_work_was_done", lambda result: True)
    calls: list = []
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: calls.append(("rebuild", d)) or {"sweep_errors": []})
    return calls


def _hook(monkeypatch, calls, warnings=()):
    def fake(domain, *, in_worker=False, rebuild=False):
        calls.append(("promote", domain, in_worker, rebuild))
        return list(warnings)

    monkeypatch.setattr(promote, "run_hook", fake)


def test_a_single_file_job_promotes_after_its_incremental_commit(worker_env, monkeypatch):
    _hook(monkeypatch, worker_env)
    job_id = _create_job(["/vault/a.md"], domain="journal")
    worker_module._process_job(job_id, "journal", env={})
    assert worker_env == [("promote", "journal", True, True)]  # no deferred rebuild owed, none run here


def test_a_multi_file_job_promotes_once_before_the_deferred_rebuild(worker_env, monkeypatch):
    _hook(monkeypatch, worker_env)
    job_id = _create_job(["/vault/a.md", "/vault/b.md"], domain="journal")
    worker_module._process_job(job_id, "journal", env={})
    assert worker_env == [("promote", "journal", True, False), ("rebuild", "journal")]


def test_a_stage_only_job_does_not_promote(worker_env, monkeypatch):
    _hook(monkeypatch, worker_env)
    job_id = _create_job(["/vault/a.md"], domain="journal", stage_only=True)
    worker_module._process_job(job_id, "journal", env={}, stage_only=True)
    assert worker_env == []


def test_a_hook_warning_is_a_job_warning_and_finalize_stays_done(worker_env, monkeypatch):
    _hook(monkeypatch, worker_env, ["journal: vocabulary promotion failed: boom"])
    job_id = _create_job(["/vault/a.md", "/vault/b.md"], domain="journal")
    worker_module._process_job(job_id, "journal", env={})
    status = _get_job_status(job_id)
    assert status["warnings"] == ["journal: vocabulary promotion failed: boom"]
    assert status["finalize"]["state"] == "done" and status["finalize"]["error"] is None
    assert status["status"] == "completed"


def test_a_single_file_hook_warning_reaches_the_job(worker_env, monkeypatch):
    _hook(monkeypatch, worker_env, ["journal: vocabulary promotion failed: boom"])
    job_id = _create_job(["/vault/a.md"], domain="journal")
    worker_module._process_job(job_id, "journal", env={})
    assert _get_job_status(job_id)["warnings"] == ["journal: vocabulary promotion failed: boom"]
    assert "warnings" not in _get_job_status(_create_job(["/vault/x.md"], domain="journal"))


def test_a_hook_that_raises_does_not_fail_the_job(worker_env, monkeypatch):
    monkeypatch.setattr(promote, "run_hook", MagicMock(side_effect=RuntimeError("boom")))
    job_id = _create_job(["/vault/a.md"], domain="journal")
    worker_module._process_job(job_id, "journal", env={})
    status = _get_job_status(job_id)
    assert status["status"] == "completed" and "boom" in status["warnings"][0]


# --- the hook itself ----------------------------------------------------------------------

def test_the_hook_rebuilds_only_when_it_rekeyed_something(voc_home, linking):
    commit, rebuild = linking
    assert promote.run_hook("journal", rebuild=True) == []
    rebuild.assert_not_called()
    _stage(voc_home, "note~aaa", _scoped("note~aaa", "Raj"))
    _stage(voc_home, "note~bbb", _scoped("note~bbb", "Raj"))
    assert promote.run_hook("journal", rebuild=True) == []
    assert commit.call_count == 2
    rebuild.assert_called_once_with("journal")


# --- ingest sync --------------------------------------------------------------------------

def _sync(monkeypatch, tmp_path, *names, stage_only=False):
    monkeypatch.setattr(cli, "ingest_file", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(cli, "kg_work_was_done", lambda r: True)
    monkeypatch.setattr(cli, "load_env", lambda: {})
    monkeypatch.setattr(cli, "resolve_llm_model", lambda env: "m")
    docs = tmp_path / "docs"
    docs.mkdir()
    for n in names:
        (docs / n).write_text(n)
    target = docs if len(names) > 1 else docs / names[0]
    args = [str(target), "--domain", "general", "--compact"] + (["--stageOnly"] if stage_only else [])
    result = CliRunner().invoke(cli.ingest_sync, args)
    assert result.exit_code == 0, result.output
    return json.loads([ln for ln in result.stdout.splitlines() if ln.startswith("{")][-1])


def test_a_single_file_sync_promotes_with_its_own_rebuild(voc_home, monkeypatch, tmp_path):
    calls: list = []
    monkeypatch.setattr(promote, "run_hook",
                        lambda d, **kw: calls.append(("promote", d, kw.get("rebuild"))) or [f"{d}: warn"])
    payload = _sync(monkeypatch, tmp_path, "a.md")
    assert calls == [("promote", "general", True)]
    assert payload["warnings"] == ["general: warn"]


def test_a_multi_file_sync_promotes_once_without_a_rebuild_of_its_own(voc_home, monkeypatch, tmp_path):
    calls: list = []
    monkeypatch.setattr(promote, "run_hook", lambda d, **kw: calls.append(("promote", d, kw.get("rebuild", False))) or [])
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: calls.append(("rebuild", d)) or {})
    _sync(monkeypatch, tmp_path, "a.md", "b.md")
    assert calls == [("promote", "general", False), ("rebuild", "general")]


def test_a_stage_only_sync_does_not_promote(voc_home, monkeypatch, tmp_path):
    calls: list = []
    monkeypatch.setattr(promote, "run_hook", lambda d, **kw: calls.append(d) or [])
    _sync(monkeypatch, tmp_path, "a.md", stage_only=True)
    assert calls == []

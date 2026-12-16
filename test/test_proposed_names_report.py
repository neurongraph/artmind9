"""Proposed names on the job row, in job-status and in `ingest sync` (P4b Task 7). Counts only."""
import json

import paths
import artmind.ingest as ing
import artmind.worker as worker_module
from artmind.vocabulary import model, promote
from artmind.vocabulary.model import Entry, Vocabulary

from _vocabulary_cli import voc_home  # noqa: F401


def _three_files(tmp_path, monkeypatch):
    import artmind.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "registry.db")
    conn = db._get_db()
    conn.execute(
        "INSERT INTO ingestion_jobs (job_id, status, file_count, processed_count, queued_at) "
        "VALUES ('j1', 'processing', 3, 1, 'now')"
    )
    for name in ("a.md", "b.md", "c.md"):
        conn.execute("INSERT INTO ingestion_job_files (job_id, filename, status) VALUES ('j1', ?, 'completed')", (name,))
    conn.commit()
    conn.close()


def test_job_status_shows_proposed_names_per_file_and_summed(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._update_job_file_status("j1", "a.md", proposed_names=2)
    jobs._update_job_file_status("j1", "b.md", proposed_names=3)
    jobs._update_job_file_status("j1", "c.md", proposed_names=0)

    status = jobs._get_job_status("j1")
    a, b, c = status["files"]
    assert (a["proposed_names"], b["proposed_names"]) == (2, 3)
    assert "proposed_names" not in c  # 0 is not reported
    assert status["proposed_names"] == 5
    active = jobs._fetch_active_jobs()[0]
    assert active["files"][0]["proposed_names"] == 2
    assert active["proposed_names"] == 5


def test_a_job_without_proposed_names_has_no_key(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    status = jobs._get_job_status("j1")
    assert "proposed_names" not in status
    assert all("proposed_names" not in f for f in status["files"])


def test_a_retry_clears_proposed_names(tmp_path, monkeypatch):
    import artmind.db as db
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._update_job_file_status("j1", "a.md", proposed_names=2)
    conn = db._get_db()
    conn.execute("UPDATE ingestion_job_files SET status='failed' WHERE filename='a.md'")
    conn.commit()
    conn.close()
    jobs._retry_job("j1")
    assert "proposed_names" not in jobs._get_job_status("j1")["files"][0]


def test_the_worker_forwards_proposed_names(monkeypatch, tmp_path):
    from artmind.jobs import _create_job

    job_id = _create_job(["/vault/Notes/plain.md"], domain="fiction")
    sent: list[dict] = []

    def fake_ingest_to_kg(result, *a, **k):
        result["proposed_names"] = 4
        return True

    monkeypatch.setattr(worker_module, "ARTMIND_VAULT_DIR", tmp_path, raising=False)
    monkeypatch.setattr(worker_module, "ingest_file", lambda *a, **k: {"status": "ok", "sha256": "s1"})
    monkeypatch.setattr(worker_module, "ingest_to_kg", fake_ingest_to_kg)
    monkeypatch.setattr(worker_module, "_update_job_file_status", lambda *a, **k: sent.append(k))
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: {}, raising=False)

    worker_module._process_job(job_id=job_id, domain="fiction", env={})

    finished = [k for k in sent if k.get("status") == "completed"]
    assert finished and finished[-1]["proposed_names"] == 4


def _sync(monkeypatch, tmp_path, proposed, *, pending):
    from click.testing import CliRunner
    import artmind.cli as cli

    entries = [Entry(f"v-0000000{i}", f"Name {i}", "PERSON", "pending") for i in range(pending)]
    model.save(Vocabulary("general", entries + [Entry("v-00000099", "Kept", "PERSON", "accepted")]))
    results = iter(proposed)

    def fake_file(*a, **k):
        return {"status": "ok", "domain": "general", "proposed_names": next(results)}

    monkeypatch.setattr(cli, "ingest_file", fake_file)
    monkeypatch.setattr(cli, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(cli, "kg_work_was_done", lambda r: True)
    monkeypatch.setattr(cli, "load_env", lambda: {})
    monkeypatch.setattr(cli, "resolve_llm_model", lambda env: "m")
    monkeypatch.setattr(promote, "run_hook", lambda d, **kw: [])
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: {})
    docs = tmp_path / "docs"
    docs.mkdir()
    for i in range(len(proposed)):
        (docs / f"{i}.md").write_text("x")
    result = CliRunner().invoke(cli.ingest_sync, [str(docs), "--domain", "general", "--compact"])
    assert result.exit_code == 0, result.output
    return json.loads([ln for ln in result.stdout.splitlines() if ln.startswith("{")][-1])


def test_sync_names_pending_entries_and_proposed_names(voc_home, monkeypatch, tmp_path):
    payload = _sync(monkeypatch, tmp_path, [2, 3], pending=2)
    assert payload["vocabulary"] == {"general": {"pending": 2, "proposed_names": 5}}
    assert payload["next"] == "artmind vocabulary list --domain general --status pending"


def test_sync_has_no_next_without_pending(voc_home, monkeypatch, tmp_path):
    payload = _sync(monkeypatch, tmp_path, [1, 0], pending=0)
    assert payload["vocabulary"] == {"general": {"pending": 0, "proposed_names": 1}}
    assert payload["next"] is None


def test_a_retry_clears_job_warnings(tmp_path, monkeypatch):
    import artmind.db as db
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._add_job_warnings("j1", ["promotion failed: boom"])
    assert jobs._get_job_status("j1")["warnings"]
    conn = db._get_db()
    conn.execute("UPDATE ingestion_job_files SET status='failed' WHERE filename='a.md'")
    conn.commit()
    conn.close()
    jobs._retry_job("j1")
    assert "warnings" not in jobs._get_job_status("j1")


def _sync_empty(monkeypatch, tmp_path, *, pending):
    """Like `_sync`, but the vocabulary holds no accepted entry and three documents are staged."""
    from click.testing import CliRunner
    import artmind.cli as cli

    if pending:
        model.save(Vocabulary("general", [Entry("v-00000001", "Name 1", "PERSON", "pending")]))
    for i in range(3):
        d = paths.KG_DIR / "general" / f"doc{i}"
        d.mkdir(parents=True)
        (d / "document.json").write_text(json.dumps({"id": f"doc{i}"}))
    monkeypatch.setattr(cli, "ingest_file", lambda *a, **k: {"status": "ok", "domain": "general", "proposed_names": 0})
    monkeypatch.setattr(cli, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(cli, "kg_work_was_done", lambda r: True)
    monkeypatch.setattr(cli, "load_env", lambda: {})
    monkeypatch.setattr(cli, "resolve_llm_model", lambda env: "m")
    monkeypatch.setattr(promote, "run_hook", lambda d, **kw: [])
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: {})
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("x")
    result = CliRunner().invoke(cli.ingest_sync, [str(docs), "--domain", "general", "--compact"])
    assert result.exit_code == 0, result.output
    return json.loads([ln for ln in result.stdout.splitlines() if ln.startswith("{")][-1])


def test_sync_flags_an_empty_vocabulary(voc_home, monkeypatch, tmp_path):
    payload = _sync_empty(monkeypatch, tmp_path, pending=0)
    assert payload["vocabulary"] == {"general": {"pending": 0, "proposed_names": 0, "empty": True}}
    assert payload["warnings"] == [
        "general: no vocabulary yet (3 documents); names written differently stay separate until it is "
        "built: artmind vocabulary propose --domain general --dryRun"]
    assert payload["next"] == "artmind vocabulary propose --domain general --dryRun"


def test_sync_with_only_pending_entries_is_not_empty_and_points_to_review(voc_home, monkeypatch, tmp_path):
    """Linking reads pending entries, so a pending-only vocabulary is built: review it (kgx P9 finding)."""
    payload = _sync_empty(monkeypatch, tmp_path, pending=1)
    assert "empty" not in payload["vocabulary"]["general"]
    assert payload["next"] == "artmind vocabulary list --domain general --status pending"

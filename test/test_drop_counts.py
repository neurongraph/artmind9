"""Extraction drop counts (P4a Task 8): on the job file row and in job-status, counts only."""
from artmind import ingest as ing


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


def test_job_status_shows_drops_per_file_and_summed_per_job(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._update_job_file_status("j1", "a.md", drops={"span_missing": 2, "class_mismatch": 1})
    jobs._update_job_file_status("j1", "b.md", drops={"span_missing": 3})

    status = jobs._get_job_status("j1")
    a, b, c = status["files"]
    assert a["drops"] == {"span_missing": 2, "class_mismatch": 1}
    assert b["drops"] == {"span_missing": 3}
    assert "drops" not in c  # an open-mode file reports nothing new
    assert status["drops"] == {"span_missing": 5, "class_mismatch": 1}
    active = jobs._fetch_active_jobs()[0]
    assert active["files"][0]["drops"] == {"span_missing": 2, "class_mismatch": 1}
    assert active["drops"] == {"span_missing": 5, "class_mismatch": 1}


def test_a_job_without_drops_has_no_drops_key(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    status = jobs._get_job_status("j1")
    assert "drops" not in status
    assert all("drops" not in f for f in status["files"])


def test_a_hand_edited_row_with_a_non_int_count_does_not_crash_job_status(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._update_job_file_status("j1", "a.md", drops={"span_missing": 2, "r": "x"})
    jobs._update_job_file_status("j1", "b.md", drops={"span_missing": 3})

    assert jobs._get_job_status("j1")["drops"] == {"span_missing": 5}
    assert jobs._fetch_active_jobs()[0]["drops"] == {"span_missing": 5}


def test_an_update_can_clear_drops_and_none_leaves_them(tmp_path, monkeypatch):
    from artmind import jobs

    _three_files(tmp_path, monkeypatch)
    jobs._update_job_file_status("j1", "a.md", drops={"span_missing": 2})
    jobs._update_job_file_status("j1", "a.md", status="completed")  # None: untouched
    assert jobs._get_job_status("j1")["files"][0]["drops"] == {"span_missing": 2}
    jobs._update_job_file_status("j1", "a.md", drops={})  # {}: cleared to NULL
    assert "drops" not in jobs._get_job_status("j1")["files"][0]


def test_the_worker_forwards_the_drops(monkeypatch, tmp_path):
    import artmind.worker as worker_module
    from artmind.jobs import _create_job

    job_id = _create_job(["/vault/Notes/plain.md"], domain="fiction")
    sent: list[dict] = []

    def fake_ingest_to_kg(result, *a, **k):
        result["drops"] = {"span_missing": 4}
        return True

    monkeypatch.setattr(worker_module, "ARTMIND_VAULT_DIR", tmp_path, raising=False)
    monkeypatch.setattr(worker_module, "ingest_file", lambda *a, **k: {"status": "ok", "sha256": "s1"})
    monkeypatch.setattr(worker_module, "ingest_to_kg", fake_ingest_to_kg)
    monkeypatch.setattr(worker_module, "_update_job_file_status", lambda *a, **k: sent.append(k))
    monkeypatch.setattr(ing, "rebuild_projection", lambda d: {}, raising=False)

    worker_module._process_job(job_id=job_id, domain="fiction", env={})

    finished = [k for k in sent if k.get("status") == "completed"]
    assert finished and finished[-1]["drops"] == {"span_missing": 4}

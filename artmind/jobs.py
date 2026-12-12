import glob
import json
import uuid
from datetime import datetime
from pathlib import Path

from artmind.db import _get_db
from paths import KG_DIR


def worker_alive() -> bool:
    """Whether an ingest worker holds its pid-file lock right now.

    Inside a vault, the same check `vault sync` refuses on
    (`vault_sync.worker_running`: the vault's own pid file and both
    process-wide fallbacks), so "stalled" and "sync would refuse" can never
    disagree. Read through `paths` at call time, so a test that repoints them
    is honoured.
    """
    import paths
    from artmind.worker_pid import live_pid

    if paths.ARTMIND_VAULT_DIR:
        from artmind.vault_sync import worker_running

        return worker_running(Path(paths.ARTMIND_VAULT_DIR))
    return any(
        live_pid(pid_file) is not None
        for pid_file in (paths.WORKER_PID_FILE, paths.DATA_DIR / "worker.pid")
    )


def _stalled(status: str) -> bool:
    """A job the worker marked `processing` whose worker is gone: it died (a
    crash, a reboot, a killed terminal) mid-job, and nothing will finish it.
    Only `processing`, never `queued` -- a job just submitted is queued for
    the moment before its worker takes the lock, and must not read as stalled.
    """
    return status == "processing" and not worker_alive()


def _create_job(
    batch_files: list[str], domain: str = "general", force: bool = False, stage_only: bool = False,
    reextract: bool = False,
) -> str:
    """Create a new ingestion job with per-file rows; return job_id."""
    job_id = str(uuid.uuid4())
    conn = _get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO ingestion_jobs (job_id, status, file_count, queued_at, domain, force, stage_only, reextract)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job_id,
                "queued",
                len(batch_files),
                datetime.now().isoformat(),
                domain,
                int(force),
                int(stage_only),
                int(reextract),
            ),
        )
        cursor.executemany(
            "INSERT INTO ingestion_job_files (job_id, status, filename) VALUES (?, ?, ?)",
            [(job_id, "queued", f) for f in batch_files],
        )
        conn.commit()
        return job_id
    finally:
        conn.close()


def _update_job_status(
    job_id: str,
    status: str | None = None,
    processed_count: int | None = None,
    started_at: str | None = None,
    completed_at: str | None = None,
    error_message: str | None = None,
) -> None:
    """Update parent job status and metadata."""
    conn = _get_db()
    cursor = conn.cursor()
    try:
        updates, params = [], []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if processed_count is not None:
            updates.append("processed_count = ?")
            params.append(processed_count)
        if started_at is not None:
            updates.append("started_at = ?")
            params.append(started_at)
        if completed_at is not None:
            updates.append("completed_at = ?")
            params.append(completed_at)
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message)
        if not updates:
            return
        params.append(job_id)
        cursor.execute(
            f"UPDATE ingestion_jobs SET {', '.join(updates)} WHERE job_id = ?", params
        )
        conn.commit()
    finally:
        conn.close()


def _update_job_file_status(
    job_id: str,
    filename: str,
    status: str | None = None,
    current_step: str | None = None,
    doc_sha256: str | None = None,
    started_at: str | None = None,
    completed_at: str | None = None,
    error_message: str | None = None,
    kg_counts: dict | None = None,
    domain: str | None = None,
    failed_chunks: list[int] | None = None,
    page_check: dict | None = None,
    date_counts: dict | None = None,
    preprocess: dict | None = None,
    drops: dict | None = None,
    proposed_names: int | None = None,
) -> None:
    """Update per-file status in ingestion_job_files. `failed_chunks` is what a
    finished extraction reported ([] for none); `page_check` the counts the
    conversion's page check found (flagged / repaired / unrepaired); `date_counts`
    how a staged extraction's facts were dated (dated / ranges / unparsed, spec
    2026-11-15 §3.4); `preprocess` the preprocess stage's counts (spec 2026-12-05 §7);
    None leaves each column as is."""
    conn = _get_db()
    cursor = conn.cursor()
    try:
        updates, params = [], []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if current_step is not None:
            updates.append("current_step = ?")
            params.append(current_step)
        if doc_sha256 is not None:
            updates.append("doc_sha256 = ?")
            params.append(doc_sha256)
        if started_at is not None:
            updates.append("started_at = ?")
            params.append(started_at)
        if completed_at is not None:
            updates.append("completed_at = ?")
            params.append(completed_at)
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message)
        if kg_counts is not None:
            updates.extend(["entity_count = ?", "relationship_count = ?"])
            params.extend([kg_counts.get("entities"), kg_counts.get("relationships")])
        if domain is not None:
            updates.append("domain = ?")
            params.append(domain)
        if failed_chunks is not None:
            updates.append("failed_chunks = ?")
            params.append(json.dumps(sorted(failed_chunks)))
        if page_check is not None:
            updates.append("page_check = ?")
            params.append(json.dumps(page_check))
        if date_counts is not None:
            updates.append("date_counts = ?")
            params.append(json.dumps(date_counts))
        if preprocess is not None:
            updates.append("preprocess = ?")
            params.append(json.dumps(preprocess))
        if drops is not None:  # {} (an open-mode file, or a re-run) writes NULL
            updates.append("drops = ?")
            params.append(json.dumps(drops, sort_keys=True) if drops else None)
        if proposed_names is not None:
            updates.append("proposed_names = ?")
            params.append(proposed_names)
        if not updates:
            return
        params.extend([job_id, filename])
        cursor.execute(
            f"UPDATE ingestion_job_files SET {', '.join(updates)} WHERE job_id = ? AND filename = ?",
            params,
        )
        conn.commit()
    finally:
        conn.close()


FINALIZE_STATES = ("pending", "done", "failed")


def _finalize(state: str | None, domains_json: str | None, error: str | None) -> dict:
    """The `finalize` block every job read path returns: whether the job's
    deferred projection rebuild and embed sweeps have run.

    `none` -- the job deferred nothing; `pending` -- owed and not finished
    (running now, or its worker died -- see `stalled`); `done`; `failed` --
    `error` says why. `domains` -- what it owes (or owed)."""
    return {
        "state": state or "none",
        "domains": json.loads(domains_json) if domains_json else [],
        "error": error,
    }


def _add_finalize_domain(job_id: str, domain: str) -> None:
    """Record that `job_id` owes `domain` a rebuild + sweeps, as each file's
    KG commit defers. Idempotent per domain; marks the job `pending`. A
    missing job is a no-op."""
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT finalize_domains FROM ingestion_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if row is None:
            return
        domains = json.loads(row[0]) if row[0] else []
        if domain not in domains:
            domains.append(domain)
        conn.execute(
            "UPDATE ingestion_jobs SET finalize_domains = ?, finalize_state = 'pending',"
            " finalize_error = NULL WHERE job_id = ?",
            (json.dumps(sorted(domains)), job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _get_finalize(job_id: str) -> dict:
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT finalize_state, finalize_domains, finalize_error FROM ingestion_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    return _finalize(*row) if row else _finalize(None, None, None)


def _add_job_warnings(job_id: str, lines: list[str]) -> None:
    """Append warning lines to the job row (repeats are kept once)."""
    if not lines:
        return
    conn = _get_db()
    try:
        row = conn.execute("SELECT job_warnings FROM ingestion_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return
        have = _json_list(row[0]) or []
        have += [line for line in lines if line not in have]
        conn.execute("UPDATE ingestion_jobs SET job_warnings = ? WHERE job_id = ?", (json.dumps(have), job_id))
        conn.commit()
    finally:
        conn.close()


def _job_warnings(raw) -> dict:
    lines = _json_list(raw) or []
    return {"warnings": lines} if lines else {}


def _set_finalize_state(job_id: str, state: str, error: str | None = None) -> None:
    """Set the finalize state; `error` is written as given, so `done` clears it."""
    if state not in FINALIZE_STATES:
        raise ValueError(f"finalize state must be one of {FINALIZE_STATES}, not {state!r}")
    conn = _get_db()
    try:
        conn.execute(
            "UPDATE ingestion_jobs SET finalize_state = ?, finalize_error = ? WHERE job_id = ?",
            (state, error, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _resolve_failed_finalizes() -> list[str]:
    """Mark every job whose deferred rebuild failed as `done`, and return
    their ids. Only `projection rebuild --sweep` calls this, and only after a
    clean run: a full rebuild of every domain plus both sweeps for each is a
    superset of what any of those jobs still owed. A host with no registry DB
    (query-only) has no jobs, and gets no DB created for it."""
    import artmind.db as db

    if not Path(db.DB_PATH).exists():
        return []
    conn = _get_db()
    try:
        ids = [
            r[0] for r in conn.execute(
                "SELECT job_id FROM ingestion_jobs WHERE finalize_state = 'failed' ORDER BY queued_at"
            ).fetchall()
        ]
        if ids:
            conn.executemany(
                "UPDATE ingestion_jobs SET finalize_state = 'done', finalize_error = NULL WHERE job_id = ?",
                [(job_id,) for job_id in ids],
            )
            conn.commit()
        return ids
    finally:
        conn.close()


def _fetch_active_jobs() -> list[dict]:
    """Return queued/processing jobs with their file rows."""
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT job_id, status, file_count, processed_count,"
            " queued_at, started_at, domain, finalize_state, finalize_domains, finalize_error, job_warnings"
            " FROM ingestion_jobs WHERE status IN ('queued','processing')"
            " ORDER BY queued_at DESC LIMIT 20"
        ).fetchall()
        result = []
        for row in rows:
            job_id = row[0]
            files = conn.execute(
                "SELECT filename, status, current_step, doc_sha256, entity_count, relationship_count, domain,"
                " failed_chunks, error_message, page_check, date_counts, preprocess, drops, proposed_names FROM ingestion_job_files WHERE job_id = ? ORDER BY id",
                (job_id,),
            ).fetchall()
            file_entries = []
            for f in files:
                entry = {
                    "filename": f[0], "status": f[1], "current_step": f[2], "doc_sha256": f[3],
                    "entities": f[4], "relationships": f[5],
                }
                if f[1] == "failed":
                    entry["error_message"] = f[8]
                # While a file is mid-extraction, entity/relationship counts are
                # still NULL (they're only written once the whole document
                # finishes) -- chunk_progress is the only live signal, same as
                # _get_job_status.
                if f[3] and (f[2] == "extract_kg" or f[1] == "failed"):
                    entry["chunk_progress"] = _get_chunk_progress(f[3], reported=_json_list(f[7]))
                if f[6]:  # domain
                    entry["domain"] = f[6]
                if counts := _json_object(f[9]):
                    entry["page_check"] = counts
                if (dates := _json_object(f[10])) is not None:
                    entry["date_counts"] = dates
                if prep := _json_object(f[11]):
                    entry["preprocess"] = prep
                if drops := _json_object(f[12]):
                    entry["drops"] = drops
                if f[13]:
                    entry["proposed_names"] = f[13]
                file_entries.append(entry)
            result.append({
                "job_id": job_id,
                "status": row[1],
                "file_count": row[2],
                "processed_count": row[3],
                "queued_at": row[4],
                "started_at": row[5],
                "domain": row[6] or "general",
                "stalled": _stalled(row[1]),
                "finalize": _finalize(row[7], row[8], row[9]),
                "files": file_entries,
                **_job_warnings(row[10]),
                **_job_drops(file_entries),
                **_job_proposed_names(file_entries),
            })
        return result
    finally:
        conn.close()


def _fetch_completed_jobs(limit: int = 100) -> list[dict]:
    """Return completed/failed jobs with per-file summary rows."""
    conn = _get_db()
    try:
        jobs = conn.execute(
            "SELECT job_id, status, file_count, processed_count,"
            " queued_at, started_at, completed_at, domain, error_message"
            " FROM ingestion_jobs WHERE status IN ('completed','failed')"
            " ORDER BY completed_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result = []
        for row in jobs:
            job_id = row[0]
            files = conn.execute(
                "SELECT filename, status, error_message, started_at, completed_at,"
                " entity_count, relationship_count, domain"
                " FROM ingestion_job_files WHERE job_id = ? ORDER BY id",
                (job_id,),
            ).fetchall()
            result.append({
                "job_id": job_id,
                "status": row[1],
                "file_count": row[2],
                "processed_count": row[3],
                "queued_at": row[4],
                "started_at": row[5],
                "completed_at": row[6],
                "domain": row[7] or "general",
                "error_message": row[8],
                "files": [
                    {
                        "filename": f[0],
                        "status": f[1],
                        "error_message": f[2],
                        "started_at": f[3],
                        "completed_at": f[4],
                        "entities": f[5],
                        "relationships": f[6],
                        **({"domain": f[7]} if f[7] else {}),
                    }
                    for f in files
                ],
            })
        return result
    finally:
        conn.close()


def _chunk_counts(domain: str, doc_stem: str, doc_sha256: str, seq: int) -> dict | None:
    """Entity/relationship counts for one chunk, read from its extraction
    cache file (`extract_kg`'s `chunk_data_dir` in ingest.py) -- the same
    per-chunk JSON that lets a resumed run skip already-ok steps, so it's
    written as soon as that chunk's entities/relationships step finishes,
    not just once the whole document is staged. The synthetic EXTRACTED_FROM
    edge `extract_kg` adds per entity is excluded -- it's bookkeeping, not
    something the LLM found in the chunk's text.

    None on any miss (wrong domain guess, chunk not processed yet, file
    gone) -- a best-effort number, never required for the status dots.
    """
    chunk_json = KG_DIR / domain / doc_stem / "chunks" / doc_sha256 / f"chunk_{seq:03d}.json"
    if not chunk_json.exists():
        # A document ingested since document keys is staged under
        # `<stem>~<hex>`, which a caller holding only the filename cannot
        # name; the content hash is unique to the document, so find by it
        # among the folders of that stem -- never another document's, and
        # never a `.artmind-tmp`/`.artmind-old` scratch copy of one.
        from artmind.atomic_dir import is_scratch

        found = sorted(
            p for p in (KG_DIR / domain).glob(
                f"{glob.escape(doc_stem)}~*/chunks/{doc_sha256}/chunk_{seq:03d}.json"
            )
            if not is_scratch(p.parents[2])
        )
        chunk_json = found[0] if found else chunk_json
    try:
        data = json.loads(chunk_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    relationships = [r for r in data.get("relationships", []) if r.get("rel_type") != "EXTRACTED_FROM"]
    return {"entities": len(data.get("entities", [])), "relationships": len(relationships)}


def _fetch_chunks(doc_sha256: str, domain: str | None = None, doc_stem: str | None = None) -> list[dict]:
    """Return per-chunk KG extraction status for a document.

    `domain`/`doc_stem` are optional and additive: when given, each row also
    carries that chunk's own entity/relationship counts (see _chunk_counts)
    alongside the existing pass/fail dots -- the dots alone say nothing about
    *how much* a chunk contributed, which is what a user comparing chunks
    actually wants once the document-level total is already visible above.
    """
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT chunk_seq, entities_status, properties_status, relationships_status"
            " FROM kg_chunk_status WHERE doc_sha256 = ? ORDER BY chunk_seq",
            (doc_sha256,),
        ).fetchall()
        chunks = [{"seq": r[0], "e": r[1], "p": r[2], "r": r[3]} for r in rows]
        if domain and doc_stem:
            for chunk in chunks:
                counts = _chunk_counts(domain, doc_stem, doc_sha256, chunk["seq"])
                chunk["entities"] = counts["entities"] if counts else None
                chunk["relationships"] = counts["relationships"] if counts else None
        return chunks
    finally:
        conn.close()


def _job_file_sha256(job_id: str, document: str) -> str | None:
    """The doc_sha256 the worker recorded for `document` (a basename, as the
    progress views show it) in this job, or None if it has none yet.

    Read from the job's own file row rather than the document registry: a
    converted binary registers under its derived markdown, so the registry
    never knows `report.pdf` by that name -- and the job row is unambiguous
    where two domains hold same-named documents.
    """
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT filename, doc_sha256 FROM ingestion_job_files WHERE job_id = ? AND doc_sha256 IS NOT NULL",
            (job_id,),
        ).fetchall()
    finally:
        conn.close()
    target = document.upper()
    for filename, sha in rows:
        if Path(filename).name.upper() == target:
            return sha
    return None


def _json_object(value) -> dict | None:
    try:
        parsed = json.loads(value) if value else None
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _job_drops(files: list[dict]) -> dict:
    """The job's drop counts, the files' summed by reason; `{}` (no key) when none dropped."""
    total: dict[str, int] = {}
    for entry in files:
        for reason, count in (entry.get("drops") or {}).items():
            if isinstance(count, int) and not isinstance(count, bool):  # a hand-edited row
                total[reason] = total.get(reason, 0) + count
    return {"drops": total} if total else {}


def _job_proposed_names(files: list[dict]) -> dict:
    """The job's proposed-name count, the files' summed; `{}` (no key) when none."""
    total = sum(entry.get("proposed_names") or 0 for entry in files)
    return {"proposed_names": total} if total else {}


def _json_list(value) -> list | None:
    try:
        parsed = json.loads(value) if value else None
    except ValueError:
        return None
    return parsed if isinstance(parsed, list) else None


def _get_chunk_progress(doc_sha256: str, reported: list | None = None) -> dict:
    """Summarise kg_chunk_status for a document; shown in job-status during
    extract_kg and on a failed file. `failed_chunks` is `reported` -- what the
    finished extraction said, stored on the file row -- when there is one, else
    the chunks with a failed step now."""
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT entities_status, properties_status, relationships_status, chunk_seq"
            " FROM kg_chunk_status WHERE doc_sha256 = ? ORDER BY chunk_seq",
            (doc_sha256,),
        ).fetchall()
        return {
            "total_chunks": len(rows),
            # The chunks to look at: a step failed, so the file is not staged.
            "failed_chunks": reported if reported is not None else [r[3] for r in rows if "failed" in r[:3]],
            "entities_done": sum(1 for r in rows if r[0] in ("ok", "skipped")),
            "properties_done": sum(1 for r in rows if r[1] in ("ok", "skipped")),
            "relationships_done": sum(1 for r in rows if r[2] in ("ok", "skipped")),
        }
    finally:
        conn.close()


def _get_job_status(job_id: str) -> dict | None:
    """Retrieve job status with per-file progress; return None if not found."""
    conn = _get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT job_id, status, file_count, processed_count, queued_at, started_at,"
            " completed_at, error_message, domain, finalize_state, finalize_domains, finalize_error,"
            " job_warnings FROM ingestion_jobs WHERE job_id = ?",
            (job_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        cursor.execute(
            "SELECT filename, status, current_step, doc_sha256, entity_count, relationship_count, domain,"
            " failed_chunks, error_message, page_check, date_counts, preprocess, drops, proposed_names FROM ingestion_job_files WHERE job_id = ? ORDER BY id",
            (job_id,),
        )
        files = []
        for r in cursor.fetchall():
            entry = {
                "filename": r[0], "status": r[1], "current_step": r[2],
                "entities": r[4], "relationships": r[5],
            }
            if r[1] == "failed":
                entry["error_message"] = r[8]
            if r[3] and (r[2] == "extract_kg" or r[1] == "failed"):
                entry["chunk_progress"] = _get_chunk_progress(r[3], reported=_json_list(r[7]))
            if r[6]:  # domain
                entry["domain"] = r[6]
            if counts := _json_object(r[9]):
                entry["page_check"] = counts
            if (dates := _json_object(r[10])) is not None:
                entry["date_counts"] = dates
            if prep := _json_object(r[11]):
                entry["preprocess"] = prep
            if drops := _json_object(r[12]):
                entry["drops"] = drops
            if r[13]:
                entry["proposed_names"] = r[13]
            files.append(entry)
        return {
            "job_id": row[0],
            "status": row[1],
            "file_count": row[2],
            "processed_count": row[3],
            "queued_at": row[4],
            "started_at": row[5],
            "completed_at": row[6],
            "error_message": row[7],
            "domain": row[8] or "general",
            "stalled": _stalled(row[1]),
            "finalize": _finalize(row[9], row[10], row[11]),
            "files": files,
            **_job_warnings(row[12]),
            **_job_drops(files),
            **_job_proposed_names(files),
        }
    finally:
        conn.close()


def _get_job_results(job_id: str) -> dict | None:
    """Retrieve detailed per-file results; return None if not found."""
    conn = _get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT status, file_count, error_message, finalize_state, finalize_domains, finalize_error"
            " FROM ingestion_jobs WHERE job_id = ?",
            (job_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        status, file_count, error_message = row[:3]
        finalize = _finalize(*row[3:])
        cursor.execute(
            "SELECT filename, status, error_message, started_at, completed_at,"
            " entity_count, relationship_count, domain"
            " FROM ingestion_job_files WHERE job_id = ? ORDER BY id",
            (job_id,),
        )
        files = [
            {
                "filename": r[0],
                "status": r[1],
                "error_message": r[2],
                "started_at": r[3],
                "completed_at": r[4],
                "entities": r[5],
                "relationships": r[6],
                **({"domain": r[7]} if r[7] else {}),
            }
            for r in cursor.fetchall()
        ]
        result = {
            "job_id": job_id, "status": status, "file_count": file_count,
            "finalize": finalize, "files": files,
        }
        if error_message:
            result["error_message"] = error_message
        return result
    finally:
        conn.close()


def _registered_paths(source: Path) -> set[str]:
    """The registry paths `source` may have been registered under: its own
    canonical path (a vault note or a tabular source), and the copy an
    ingest made of a source from outside the vault (`external_copy_path`,
    or the data-dir original when no vault is configured).

    A vault binary's row names its converted markdown (`markdowns/<key>.md`),
    which is not looked for: its re-ingest is decided by the staged baseline,
    not by this row, and the row is its path <-> id cache."""
    import artmind.ingest as ing
    from artmind.document_identity import canonical_path

    paths = {canonical_path(source)}
    if ing.ARTMIND_VAULT_DIR is None:
        paths.add(canonical_path(ing.ORIGINALS_DIR / source.name))
    elif not ing._is_inside_vault(source, ing.ARTMIND_VAULT_DIR):
        paths.add(canonical_path(ing.external_copy_path(source, ing.ARTMIND_VAULT_DIR)))
    return paths


def _retry_job(job_id: str, include_skipped: bool = False) -> dict:
    """Reset failed (and optionally skipped) files for re-processing.

    Removes those files from the document registry and resets both the file rows
    and the parent job to 'queued' so the worker picks them up again.

    A stalled job (`processing`, no live worker) also resets the file its
    worker died on -- left at `processing`, nothing would ever pick it up.
    While a live worker still has the job, there is nothing to retry yet:
    resetting its rows underneath it would race the worker, so that refuses.
    """
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT domain, status FROM ingestion_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Job '{job_id}' not found")
        domain = row[0] or "general"
        stalled = False
        if row[1] == "processing":
            if worker_alive():
                raise ValueError(f"Job '{job_id}' is still running; retry it once it finishes")
            stalled = True

        statuses = ("failed", "skipped") if include_skipped else ("failed",)
        if stalled:
            statuses = (*statuses, "processing")
        placeholders = ",".join("?" * len(statuses))
        file_rows = conn.execute(
            f"SELECT filename FROM ingestion_job_files"
            f" WHERE job_id = ? AND status IN ({placeholders})",
            (job_id, *statuses),
        ).fetchall()
        filenames = [r[0] for r in file_rows]

        if not filenames and not stalled:
            return {"job_id": job_id, "domain": domain, "retried": 0, "deregistered": 0, "files": [], "stalled": False}
        # A stalled job with nothing failed (its worker died between files)
        # still needs re-queueing: its remaining `queued` files are the retry.

        # Remove each file's own registry row, found by the path it was
        # registered under -- never by bare filename, which would also drop
        # every same-named document in the domain.
        deregistered = 0
        for path in sorted({p for f in filenames for p in _registered_paths(Path(f))}):
            cursor = conn.execute(
                "DELETE FROM documents WHERE domain = ? AND path = ?", (domain, path)
            )
            deregistered += cursor.rowcount

        # Reset file rows to queued
        fn_placeholders = ",".join("?" * len(filenames))
        if filenames:
            conn.execute(
                f"UPDATE ingestion_job_files"
                f" SET status='queued', current_step=NULL, doc_sha256=NULL,"
                f"     started_at=NULL, completed_at=NULL, error_message=NULL,"
                f"     entity_count=NULL, relationship_count=NULL, failed_chunks=NULL, page_check=NULL, date_counts=NULL, preprocess=NULL, drops=NULL, proposed_names=NULL"
                f" WHERE job_id = ? AND filename IN ({fn_placeholders})",
                (job_id, *filenames),
            )

        # processed_count = files that are already done and won't be re-queued
        remaining = conn.execute(
            "SELECT COUNT(*) FROM ingestion_job_files"
            " WHERE job_id = ? AND status IN ('completed', 'skipped')",
            (job_id,),
        ).fetchone()[0]

        conn.execute(
            "UPDATE ingestion_jobs SET status='queued', processed_count=?,"
            " started_at=NULL, completed_at=NULL, error_message=NULL, job_warnings=NULL WHERE job_id = ?",
            (remaining, job_id),
        )
        conn.commit()

        return {
            "job_id": job_id,
            "domain": domain,
            "retried": len(filenames),
            "deregistered": deregistered,
            "files": filenames,
            "stalled": stalled,
        }
    finally:
        conn.close()


def _list_jobs(status_filter: str | None = None) -> list[dict]:
    """List recent jobs; optionally filter by status."""
    conn = _get_db()
    cursor = conn.cursor()
    try:
        if status_filter:
            cursor.execute(
                "SELECT job_id, status, file_count, processed_count, queued_at FROM ingestion_jobs"
                " WHERE status = ? ORDER BY queued_at DESC LIMIT 50",
                (status_filter,),
            )
        else:
            cursor.execute(
                "SELECT job_id, status, file_count, processed_count, queued_at FROM ingestion_jobs"
                " ORDER BY queued_at DESC LIMIT 50"
            )
        return [
            {
                "job_id": row[0],
                "status": row[1],
                "file_count": row[2],
                "processed_count": row[3],
                "queued_at": row[4],
            }
            for row in cursor.fetchall()
        ]
    finally:
        conn.close()

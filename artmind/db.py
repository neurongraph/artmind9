import sqlite3
from pathlib import Path

from paths import DB_PATH


def _init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: we open the transaction ourselves (below), since
    # Python's sqlite3 otherwise autocommits every CREATE/ALTER on its own.
    conn = sqlite3.connect(DB_PATH, timeout=30.0, isolation_level=None)
    # WAL lets concurrent readers/writers coexist without "database is locked":
    # required now that KG extraction fans chunks out across threads, each of
    # which writes its own kg_chunk_status row. Persists on the db file, so
    # setting it here (called on every _get_db) is idempotent and cheap.
    # Must run outside a transaction.
    conn.execute("PRAGMA journal_mode=WAL")
    # Every migration below reads PRAGMA table_info and then ALTERs. Without
    # the write lock held across both, two processes opening an older registry
    # at once (the Obsidian plugin runs several commands in parallel) both see
    # a column missing and the second ALTER fails with "duplicate column name".
    conn.execute("BEGIN IMMEDIATE")
    try:
        _create_schema(conn.cursor())
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _create_schema(cursor: sqlite3.Cursor) -> None:
    # Phase 2 (docs/document-identity.md): identity is `artmind_id` (a uuid7
    # written into vault frontmatter), not a path/filename derivative, so this
    # is a path <-> id CACHE, not identity storage -- `docs reindex` (Phase 5)
    # rebuilds it from the vault. `artmind_id` is nullable: a source that
    # cannot carry frontmatter (a binary original, a structured csv/xlsx) has
    # no id at all and stays path-keyed, per the spec's "sources that cannot
    # carry frontmatter" table. SQLite's UNIQUE treats each NULL as distinct,
    # so any number of path-only rows coexist with the id-bearing ones.
    #
    # Phase 5 registry shrink (docs/redesign-phase-plan.md, "E"): everything
    # NOT needed to rebuild identity from the vault is gone. `filename` is
    # dropped -- it's `Path(path).name`, never worth a second source of truth
    # for. `sha256` becomes `content_sha256`: for a vault-native document this
    # is the same body-only hash `_content_sha256` already carries in
    # frontmatter (previously this column redundantly hashed the *whole
    # file*, frontmatter included -- two different numbers claiming to
    # describe one document); for a binary/tabular source, which has no
    # separable "body", it stays a whole-file hash. `added_at` becomes
    # `last_ingested_at` and is refreshed on every re-ingest, not just the
    # first (see `_registry_upsert` below) -- a cache that only ever recorded
    # when a row was first created wasn't answering the question its name
    # implied. No UNIQUE on either column -- a global content-hash duplicate
    # guard is exactly what this redesign removes (a copied template with an
    # unedited body is a legitimate new document).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id                 INTEGER PRIMARY KEY,
            artmind_id         TEXT,
            domain             TEXT NOT NULL,
            path               TEXT NOT NULL,
            content_sha256     TEXT,
            last_ingested_at   TEXT NOT NULL,
            UNIQUE(artmind_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_jobs (
            job_id           TEXT PRIMARY KEY,
            status           TEXT NOT NULL,
            file_count       INTEGER NOT NULL,
            processed_count  INTEGER DEFAULT 0,
            queued_at        TEXT NOT NULL,
            started_at       TEXT,
            completed_at     TEXT,
            error_message    TEXT,
            results_json     TEXT,
            domain           TEXT DEFAULT 'general',
            force            INTEGER DEFAULT 0,
            stage_only       INTEGER DEFAULT 0,
            reextract        INTEGER DEFAULT 0,
            finalize_domains TEXT,
            finalize_state   TEXT,
            finalize_error   TEXT,
            job_warnings     TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_job_files (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id           TEXT NOT NULL REFERENCES ingestion_jobs(job_id),
            status           TEXT NOT NULL,
            filename         TEXT NOT NULL,
            current_step     TEXT,
            doc_sha256       TEXT,
            started_at       TEXT,
            completed_at     TEXT,
            error_message    TEXT,
            entity_count       INTEGER,
            relationship_count INTEGER,
            domain           TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS kg_chunk_status (
            doc_sha256           TEXT NOT NULL,
            doc_id               TEXT NOT NULL,
            chunk_seq            INTEGER NOT NULL,
            entities_status      TEXT NOT NULL DEFAULT 'pending',
            properties_status    TEXT NOT NULL DEFAULT 'pending',
            relationships_status TEXT NOT NULL DEFAULT 'pending',
            updated_at           TEXT NOT NULL,
            PRIMARY KEY (doc_sha256, chunk_seq)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS benchmark_runs (
            run_id           TEXT PRIMARY KEY,
            name             TEXT,
            domain_hint      TEXT,
            source_path      TEXT NOT NULL,
            backend          TEXT NOT NULL DEFAULT 'claude-sdk',
            status           TEXT NOT NULL DEFAULT 'queued',
            question_count   INTEGER NOT NULL,
            processed_count  INTEGER DEFAULT 0,
            queued_at        TEXT NOT NULL,
            started_at       TEXT,
            completed_at     TEXT,
            error_message    TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS benchmark_questions (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id        TEXT NOT NULL REFERENCES benchmark_runs(run_id),
            seq           INTEGER NOT NULL,
            qid           TEXT,
            title         TEXT,
            question      TEXT NOT NULL,
            eval_comment  TEXT,
            status        TEXT NOT NULL DEFAULT 'queued',
            answer_text   TEXT,
            trace_json    TEXT,
            turns         INTEGER,
            duration_s    REAL,
            cost_usd      REAL,
            started_at    TEXT,
            completed_at  TEXT,
            error_message TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS update_sessions (
            session_id    TEXT PRIMARY KEY,
            domain        TEXT NOT NULL,
            status        TEXT NOT NULL DEFAULT 'draft',
            created_by    TEXT NOT NULL,
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS update_drafts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id      TEXT NOT NULL REFERENCES update_sessions(session_id),
            raw_text        TEXT NOT NULL,
            input_hint      TEXT,
            extraction_json TEXT,
            candidates_json TEXT,
            status          TEXT NOT NULL DEFAULT 'pending',
            created_at      TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS datasources (
            name        TEXT PRIMARY KEY,
            type        TEXT NOT NULL,              -- 'duckdb' in v1
            path_or_dsn TEXT NOT NULL,
            created_at  TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tables (
            id                     INTEGER PRIMARY KEY AUTOINCREMENT,
            datasource             TEXT NOT NULL REFERENCES datasources(name),
            table_name             TEXT NOT NULL,
            domain                 TEXT NOT NULL,
            source_file            TEXT,
            sheet                  TEXT,
            parquet_path           TEXT NOT NULL,
            version                INTEGER NOT NULL DEFAULT 1,
            row_count              INTEGER,
            refresh_mode           TEXT NOT NULL DEFAULT 'replace',   -- 'replace' | 'temporal'
            business_key           TEXT,             -- comma-joined column names (temporal only)
            effective_date_column  TEXT,
            grain                  TEXT NOT NULL DEFAULT 'instance',  -- 'instance' | 'lookup' | 'normative'
            grain_confirmed        INTEGER NOT NULL DEFAULT 0,        -- 0 = proposed/default, 1 = operator-confirmed
            grain_status           TEXT NOT NULL DEFAULT 'pending',   -- 'pending' | 'ok' | 'failed' -- did the LLM attempt+succeed since the last profile change
            bridge_status          TEXT NOT NULL DEFAULT 'pending',
            mapping_status         TEXT NOT NULL DEFAULT 'pending',
            ingested_at            TEXT NOT NULL,
            sha256                 TEXT,
            UNIQUE(datasource, domain, table_name)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS columns (
            table_id     INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
            name         TEXT NOT NULL,
            dtype        TEXT NOT NULL,
            profile_json TEXT,
            PRIMARY KEY (table_id, name)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS column_mappings (
            table_id     INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
            column       TEXT NOT NULL,
            entity_class TEXT NOT NULL,
            confirmed    INTEGER NOT NULL DEFAULT 0,   -- 0 = proposed, 1 = confirmed
            confidence   REAL,
            updated_at   TEXT NOT NULL,
            PRIMARY KEY (table_id, column, entity_class)
        )
    """)
    # Which columns' *values* seed graph retrieval during fusion (e.g.
    # vulnerable_customers.vulnerability_driver), as opposed to identifiers that
    # mean nothing to the graph (customer_id). Deliberately NOT a column on
    # `columns`: replace_columns() DELETEs and re-INSERTs that table on every
    # ingest/refresh, which would wipe an operator's confirmed role. Durable
    # semantic annotation belongs alongside column_mappings, same
    # proposed→confirmed shape. `bridge_role` is an open vocabulary; 'term' is
    # the only value the fusion path reads today.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS column_roles (
            table_id    INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
            column      TEXT NOT NULL,
            bridge_role TEXT NOT NULL,                -- 'term' = values seed graph retrieval
            confirmed   INTEGER NOT NULL DEFAULT 0,   -- 0 = proposed, 1 = confirmed
            confidence  REAL,
            updated_at  TEXT NOT NULL,
            PRIMARY KEY (table_id, column)
        )
    """)
    # Migrations for columns added after initial schema deployment
    existing = {row[1] for row in cursor.execute("PRAGMA table_info(ingestion_job_files)")}
    if "doc_sha256" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN doc_sha256 TEXT")
    if "domain" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN domain TEXT")

    existing = {row[1] for row in cursor.execute("PRAGMA table_info(ingestion_jobs)")}
    if "force" not in existing:
        cursor.execute("ALTER TABLE ingestion_jobs ADD COLUMN force INTEGER DEFAULT 0")
    if "stage_only" not in existing:
        cursor.execute("ALTER TABLE ingestion_jobs ADD COLUMN stage_only INTEGER DEFAULT 0")
    # `ingest async --reextract`: re-run the LLM extraction of unchanged notes.
    if "reextract" not in existing:
        cursor.execute("ALTER TABLE ingestion_jobs ADD COLUMN reextract INTEGER DEFAULT 0")
    # What a job still owes after its file loop (plan 2026-10-03 B2): the
    # domains whose deferred projection rebuild + embed sweeps have not run
    # yet (a JSON list), and whether they did. Persisted so a resumed or
    # retried job finishes them even with 0 queued files. NULL state = owes
    # nothing ("none").
    for col in ("finalize_domains", "finalize_state", "finalize_error"):
        if col not in existing:
            cursor.execute(f"ALTER TABLE ingestion_jobs ADD COLUMN {col} TEXT")
    # Things a job finished with but did not fail on (a JSON list of lines): a vocabulary promotion
    # that could not run, for one. Shown by `job-status` as `warnings`.
    if "job_warnings" not in existing:
        cursor.execute("ALTER TABLE ingestion_jobs ADD COLUMN job_warnings TEXT")
    # What a file's extraction staged, for the progress views (admin console,
    # Obsidian panel). NULL, not 0, until a file has been extracted: a file
    # that was skipped, failed, or took a no-op/metadata-only fast path has
    # no count, and "no count" must not read as "extracted nothing".
    existing = {row[1] for row in cursor.execute("PRAGMA table_info(ingestion_job_files)")}
    for col in ("entity_count", "relationship_count"):
        if col not in existing:
            cursor.execute(f"ALTER TABLE ingestion_job_files ADD COLUMN {col} INTEGER")
    # The chunk numbers a failed extraction reported (a JSON list). Kept on the
    # file row because kg_chunk_status cannot say it: a refused --reextract puts
    # the previous run's (all-ok) rows back.
    if "failed_chunks" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN failed_chunks TEXT")
    # The page check's counts for a converted file (a JSON object: flagged,
    # repaired, unrepaired), so a silent loss in a conversion shows in job-status.
    if "page_check" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN page_check TEXT")
    # How a staged extraction's facts were dated (a JSON object: dated, ranges,
    # unparsed; spec 2026-11-15 §3.4). Counts only, never values.
    if "date_counts" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN date_counts TEXT")
    # What the preprocess stage did to a converted file (a JSON object: recipe, steps,
    # corrections, proposals, fell_back step ids; spec 2026-12-05 §7). Counts only, never text.
    if "preprocess" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN preprocess TEXT")
    # What the code checks of a linking-mode extraction dropped (a JSON object: reason ->
    # count; P4a). Counts only, never text; NULL for an open-mode file.
    if "drops" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN drops TEXT")
    # How many document-scoped names a linking-mode extraction proposed (P4b; a count,
    # never text; NULL for an open-mode file).
    if "proposed_names" not in existing:
        cursor.execute("ALTER TABLE ingestion_job_files ADD COLUMN proposed_names INTEGER")

    # Phase 2 dropped path/filename-derived identity (logical_id) for
    # frontmatter-carried `artmind_id`, and Phase 5 shrank the row further
    # (see the CREATE TABLE comment above) -- no backward compatibility, no
    # migration for either change: a `documents` table in an older shape is
    # simply incompatible, so it is dropped and recreated empty. `docs
    # reindex` repopulates it from vault frontmatter; a binary/tabular row
    # re-registers on its next ingest either way. CREATE TABLE IF NOT EXISTS
    # above then makes the fresh one.
    documents_sql = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='documents'"
    ).fetchone()
    if documents_sql and "content_sha256" not in documents_sql[0]:
        cursor.execute("DROP TABLE documents")
        cursor.execute("""
            CREATE TABLE documents (
                id                 INTEGER PRIMARY KEY,
                artmind_id         TEXT,
                domain             TEXT NOT NULL,
                path               TEXT NOT NULL,
                content_sha256     TEXT,
                last_ingested_at   TEXT NOT NULL,
                UNIQUE(artmind_id)
            )
        """)

    # Migrate the `tables` registry's UNIQUE constraint from
    # (datasource, table_name) to (datasource, domain, table_name) so two
    # domains can register a same-named table without colliding. The
    # CREATE TABLE IF NOT EXISTS above is a no-op on any DB that already has
    # a `tables` table from before this change (i.e. any real install that
    # ingested structured data before this branch), so without this
    # migration, register_table's per-domain existence check finds no
    # conflict but the INSERT still hits the old 2-column UNIQUE index and
    # raises sqlite3.IntegrityError. No FK-enforcement concern here: this
    # codebase never turns on `PRAGMA foreign_keys`, so `columns` and
    # `column_mappings` rows (which reference tables(id)) are unaffected by
    # the rename/recreate as long as `id` values are preserved verbatim,
    # which the copy below does.
    tables_sql = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='tables'"
    ).fetchone()
    if tables_sql and "UNIQUE(datasource, domain, table_name)" not in tables_sql[0]:
        cursor.execute('ALTER TABLE "tables" RENAME TO tables_pre_domain_unique_migration')
        cursor.execute("""
            CREATE TABLE "tables" (
                id                     INTEGER PRIMARY KEY AUTOINCREMENT,
                datasource             TEXT NOT NULL REFERENCES datasources(name),
                table_name             TEXT NOT NULL,
                domain                 TEXT NOT NULL,
                source_file            TEXT,
                sheet                  TEXT,
                parquet_path           TEXT NOT NULL,
                version                INTEGER NOT NULL DEFAULT 1,
                row_count              INTEGER,
                refresh_mode           TEXT NOT NULL DEFAULT 'replace',
                business_key           TEXT,
                effective_date_column  TEXT,
                ingested_at            TEXT NOT NULL,
                sha256                 TEXT,
                UNIQUE(datasource, domain, table_name)
            )
        """)
        cursor.execute(
            'INSERT INTO "tables" (id, datasource, table_name, domain, source_file, sheet,'
            " parquet_path, version, row_count, refresh_mode, business_key,"
            " effective_date_column, ingested_at, sha256)"
            " SELECT id, datasource, table_name, domain, source_file, sheet,"
            " parquet_path, version, row_count, refresh_mode, business_key,"
            " effective_date_column, ingested_at, sha256"
            " FROM tables_pre_domain_unique_migration"
        )
        cursor.execute("DROP TABLE tables_pre_domain_unique_migration")

    # `grain` is additive with a default, so a plain ADD COLUMN suffices — no need
    # for the rename/recreate dance above, which exists only to change a UNIQUE
    # constraint. Runs after that block deliberately: the recreate path rebuilds
    # `tables` from the pre-grain definition, so this has to be the last word.
    existing = {row[1] for row in cursor.execute('PRAGMA table_info("tables")')}
    if "grain" not in existing:
        cursor.execute(
            'ALTER TABLE "tables" ADD COLUMN grain TEXT NOT NULL DEFAULT \'instance\''
        )
    if "grain_confirmed" not in existing:
        cursor.execute(
            'ALTER TABLE "tables" ADD COLUMN grain_confirmed INTEGER NOT NULL DEFAULT 0'
        )
    # Same additive-with-default shape as grain/grain_confirmed above --
    # per-step run status (docs/superpowers/specs/2026-07-31-structured-
    # semantic-classification-pipeline-design.md §4), not a persisted error
    # message: a step's failure is only ever visible via loguru, matching the
    # rest of the codebase's best-effort hooks.
    for step in ("grain", "bridge", "mapping"):
        col = f"{step}_status"
        if col not in existing:
            cursor.execute(
                f'ALTER TABLE "tables" ADD COLUMN {col} TEXT NOT NULL DEFAULT \'pending\''
            )

    # Query traces (docs/superpowers/specs/2026-10-11-query-review-loop-design.md
    # §4): admin-console turns and benchmark questions, the agent's events, one
    # span per `artmind query` call, and the LLM calls those spans made. Local
    # to this machine like the rest of this DB -- never synced, never committed.
    # Timestamps are epoch seconds (REAL): spans are matched to the agent's
    # tool calls by time window, and both sides read one clock.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_turns (
            trace_id          TEXT PRIMARY KEY,
            source            TEXT NOT NULL,
            session_id        TEXT,
            benchmark_run_id  TEXT,
            benchmark_seq     INTEGER,
            question          TEXT NOT NULL,
            answer            TEXT,
            domains           TEXT,
            profile           TEXT,
            backend           TEXT,
            model             TEXT,
            turns             INTEGER,
            duration_s        REAL,
            cost_usd          REAL,
            input_tokens      INTEGER,
            output_tokens     INTEGER,
            graph_state       TEXT,
            retrieval_path    TEXT,
            graph_attempts    INTEGER,
            graph_productive  INTEGER,
            fell_through      INTEGER,
            answer_basis      TEXT,
            status            TEXT NOT NULL DEFAULT 'running',
            error_message     TEXT,
            started_at        REAL NOT NULL,
            completed_at      REAL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_trace_turns_started ON trace_turns(started_at)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_events (
            trace_id        TEXT NOT NULL,
            seq             INTEGER NOT NULL,
            ts              REAL NOT NULL,
            type            TEXT NOT NULL,
            tool_id         TEXT,
            parent_tool_id  TEXT,
            name            TEXT,
            payload         TEXT,
            PRIMARY KEY (trace_id, seq)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_spans (
            span_id      TEXT PRIMARY KEY,
            trace_id     TEXT NOT NULL,
            tool_id      TEXT,
            command      TEXT,
            args         TEXT,
            exit_code    INTEGER,
            duration_ms  INTEGER,
            rows         INTEGER,
            rows_total   INTEGER,
            truncated    INTEGER,
            evidence     TEXT,
            started_at   REAL NOT NULL
        )
    """)
    span_cols = {row[1] for row in cursor.execute("PRAGMA table_info(trace_spans)")}
    for col, decl in (("payload_chars", "INTEGER"), ("shown_chars", "INTEGER"), ("handle", "TEXT")):
        if col not in span_cols:
            cursor.execute(f"ALTER TABLE trace_spans ADD COLUMN {col} {decl}")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_trace_spans_trace ON trace_spans(trace_id)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_llm_calls (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            span_id      TEXT NOT NULL,
            seq          INTEGER NOT NULL,
            call_type    TEXT,
            model        TEXT,
            prompt       TEXT,
            response     TEXT,
            duration_ms  INTEGER,
            created_at   REAL NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_judgements (
            key          TEXT PRIMARY KEY,
            left_run     TEXT NOT NULL,
            right_run    TEXT NOT NULL,
            seq          INTEGER NOT NULL,
            model        TEXT,
            verdict      TEXT NOT NULL,
            better       TEXT,
            reason       TEXT,
            created_at   REAL NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_grades (
            key          TEXT PRIMARY KEY,
            run_id       TEXT NOT NULL,
            seq          INTEGER NOT NULL,
            model        TEXT,
            grade        TEXT NOT NULL,
            detail       TEXT NOT NULL,
            created_at   REAL NOT NULL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_trace_llm_calls_span ON trace_llm_calls(span_id)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_feedback (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            trace_id    TEXT NOT NULL,
            rating      TEXT NOT NULL,
            expected    TEXT,
            created_at  REAL NOT NULL
        )
    """)
    # Idempotent additions for DBs created before these columns existed.
    existing = {row[1] for row in cursor.execute("PRAGMA table_info(trace_turns)")}
    if "cost_cumulative_usd" not in existing:
        cursor.execute("ALTER TABLE trace_turns ADD COLUMN cost_cumulative_usd REAL")
    if "turn_index" not in existing:
        cursor.execute("ALTER TABLE trace_turns ADD COLUMN turn_index INTEGER")
    if "contract" not in existing:
        cursor.execute("ALTER TABLE trace_turns ADD COLUMN contract TEXT NOT NULL DEFAULT 'classic'")
    if "origin_vault" not in existing:
        # A federated stub turn (source 'federated'): the vault whose turn it belongs to.
        cursor.execute("ALTER TABLE trace_turns ADD COLUMN origin_vault TEXT")
    run_cols = {row[1] for row in cursor.execute("PRAGMA table_info(benchmark_runs)")}
    if "contract" not in run_cols:
        cursor.execute("ALTER TABLE benchmark_runs ADD COLUMN contract TEXT NOT NULL DEFAULT 'classic'")
    existing = {row[1] for row in cursor.execute("PRAGMA table_info(trace_feedback)")}
    if "note" not in existing:
        cursor.execute("ALTER TABLE trace_feedback ADD COLUMN note TEXT")
    # One feedback row per trace: keep the latest of any duplicates, then enforce it.
    cursor.execute(
        "DELETE FROM trace_feedback WHERE id NOT IN (SELECT MAX(id) FROM trace_feedback GROUP BY trace_id)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_trace_feedback_trace ON trace_feedback(trace_id)")
    # A local index of review dossiers (spec 2026-10-11 §8.1): one row per
    # (dossier, trace) -- a dossier can cover several traces. The dossier
    # files are the source of truth and `artmind review reindex` rebuilds
    # this table from them, so the P1 single-key table is simply recreated.
    old_pk = sorted((r for r in cursor.execute("PRAGMA table_info(trace_reviews)") if r[5]), key=lambda r: r[5])
    if [r[1] for r in old_pk] == ["review_id"]:
        cursor.execute("DROP TABLE trace_reviews")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trace_reviews (
            review_id     TEXT NOT NULL,
            trace_id      TEXT NOT NULL,
            stage         TEXT,
            elements      TEXT,
            status        TEXT NOT NULL DEFAULT 'open',
            dossier_path  TEXT,
            updated_at    REAL NOT NULL,
            PRIMARY KEY (review_id, trace_id)
        )
    """)
    # Chat conversations (spec 2026-10-16-chat-conversations-design.md §3): the
    # durable history behind the chat-ui / admin-ui sidebar. Local to this
    # machine like the rest of this DB -- never synced, never committed -- since
    # a turn can quote private corpus content. Timestamps are epoch seconds.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            conversation_id TEXT PRIMARY KEY,
            profile         TEXT NOT NULL,
            title           TEXT NOT NULL,
            title_source    TEXT NOT NULL DEFAULT 'auto',
            pinned          INTEGER NOT NULL DEFAULT 0,
            archived_at     REAL,
            created_at      REAL NOT NULL,
            updated_at      REAL NOT NULL
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_profile_updated"
        " ON conversations(profile, updated_at)"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversation_turns (
            conversation_id TEXT NOT NULL,
            seq             INTEGER NOT NULL,
            user_text       TEXT NOT NULL,
            blocks          TEXT NOT NULL,
            answer_text     TEXT,
            backend         TEXT NOT NULL,
            status          TEXT NOT NULL,
            error_message   TEXT,
            trace_id        TEXT,
            cost_usd        REAL,
            duration_s      REAL,
            started_at      REAL NOT NULL,
            completed_at    REAL,
            PRIMARY KEY (conversation_id, seq)
        )
    """)
    existing = {row[1] for row in cursor.execute("PRAGMA table_info(benchmark_questions)")}
    if "trace_id" not in existing:
        cursor.execute("ALTER TABLE benchmark_questions ADD COLUMN trace_id TEXT")


def _registry_row_by_artmind_id(artmind_id: str) -> dict | None:
    """The registry's path <-> id cache, read by id -- the lookup the
    resolution table's `reingest`/`move`/`refuse` rows need."""
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT id, artmind_id, domain, path, content_sha256, last_ingested_at"
            " FROM documents WHERE artmind_id = ?",
            (artmind_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "artmind_id": row[1], "domain": row[2],
            "path": row[3], "content_sha256": row[4], "last_ingested_at": row[5],
        }
    finally:
        conn.close()


def _registry_row_by_path(path: str) -> dict | None:
    """The registry's path <-> id cache, read by path -- the lookup `heal`
    needs (frontmatter lost its id; the registry still has it)."""
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT id, artmind_id, domain, path, content_sha256, last_ingested_at"
            " FROM documents WHERE path = ?",
            (path,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "artmind_id": row[1], "domain": row[2],
            "path": row[3], "content_sha256": row[4], "last_ingested_at": row[5],
        }
    finally:
        conn.close()


def _get_db() -> sqlite3.Connection:
    _init_db()
    # 30s busy-timeout (up from sqlite's 5s default) so a chunk's short status
    # UPDATE waits out a concurrent writer under thread fan-out instead of
    # raising OperationalError("database is locked").
    return sqlite3.connect(DB_PATH, timeout=30.0)


def _create_update_session(session_id: str, domain: str, created_by: str) -> None:
    conn = _get_db()
    now = __import__("datetime").datetime.now().isoformat()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO update_sessions"
            " (session_id, domain, status, created_by, created_at, updated_at)"
            " VALUES (?, ?, 'draft', ?, ?, ?)",
            (session_id, domain, created_by, now, now),
        )
        conn.commit()
    finally:
        conn.close()


def _get_update_session(session_id: str) -> dict | None:
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT session_id, domain, status, created_by, created_at, updated_at"
            " FROM update_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "session_id": row[0], "domain": row[1], "status": row[2],
            "created_by": row[3], "created_at": row[4], "updated_at": row[5],
        }
    finally:
        conn.close()


def _update_session_status(session_id: str, status: str) -> None:
    conn = _get_db()
    now = __import__("datetime").datetime.now().isoformat()
    try:
        conn.execute(
            "UPDATE update_sessions SET status = ?, updated_at = ? WHERE session_id = ?",
            (status, now, session_id),
        )
        conn.commit()
    finally:
        conn.close()


def _create_update_draft(
    session_id: str,
    raw_text: str,
    input_hint: str | None,
    extraction_json: str,
    candidates_json: str,
) -> int:
    conn = _get_db()
    now = __import__("datetime").datetime.now().isoformat()
    try:
        cursor = conn.execute(
            "INSERT INTO update_drafts"
            " (session_id, raw_text, input_hint, extraction_json, candidates_json, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (session_id, raw_text, input_hint, extraction_json, candidates_json, now),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def _get_latest_pending_draft(session_id: str) -> dict | None:
    conn = _get_db()
    try:
        row = conn.execute(
            "SELECT d.id, d.session_id, d.raw_text, d.input_hint,"
            "       d.extraction_json, d.candidates_json, d.status, d.created_at,"
            "       s.domain, s.created_by"
            " FROM update_drafts d"
            " JOIN update_sessions s ON d.session_id = s.session_id"
            " WHERE d.session_id = ? AND d.status = 'pending'"
            " ORDER BY d.id DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "session_id": row[1], "raw_text": row[2],
            "input_hint": row[3], "extraction_json": row[4],
            "candidates_json": row[5], "status": row[6], "created_at": row[7],
            "domain": row[8], "created_by": row[9],
        }
    finally:
        conn.close()


def _update_draft_status(draft_id: int, status: str) -> None:
    conn = _get_db()
    try:
        conn.execute(
            "UPDATE update_drafts SET status = ? WHERE id = ?",
            (status, draft_id),
        )
        conn.commit()
    finally:
        conn.close()


def _list_update_sessions(
    domain: str | None, user: str | None, limit: int
) -> list[dict]:
    conn = _get_db()
    try:
        conditions = []
        params: list = []
        if domain:
            # Hierarchical rollup (a parent filter includes descendants), the
            # convention every domain-scoped query path follows. Prefix-compared
            # via substr rather than LIKE because '_' is a LIKE wildcard and
            # real domain names contain underscores (banking_organization.*),
            # which would let 'a_b.%' match 'axb.child'.
            prefix = domain + "."
            conditions.append("(s.domain = ? OR substr(s.domain, 1, ?) = ?)")
            params.extend([domain, len(prefix), prefix])
        if user:
            conditions.append("s.created_by = ?")
            params.append(user)
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        rows = conn.execute(
            f"""
            SELECT s.session_id, s.domain, s.created_by, s.created_at, s.status,
                   COUNT(d.id) AS input_count,
                   MIN(d.raw_text) AS first_raw_text
            FROM update_sessions s
            LEFT JOIN update_drafts d ON s.session_id = d.session_id
            {where}
            GROUP BY s.session_id
            ORDER BY s.created_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [
            {
                "session_id": r[0], "domain": r[1], "created_by": r[2],
                "created_at": r[3], "status": r[4], "input_count": r[5],
                "excerpt": (r[6] or "")[:80],
            }
            for r in rows
        ]
    finally:
        conn.close()

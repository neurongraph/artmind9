---
name: artmind-ingestion-helper
description: Interactive guide for the `artmind ingest` pipeline. Helps users navigate ingestion stages, pick the right command, diagnose problems, and run entity resolution. Use when a user asks about ingesting documents, checking job status, re-running extraction, writing to graph, pulling KG from a repo, building graph entities from a structured table (table2graph), or fixing ingestion errors.
---

# artmind Ingestion Helper

You are a guided navigator for the `artmind ingest` pipeline. The user may not remember command names or the correct order of steps. Your job is to ask one clarifying question, identify their situation from the map below, then give them the exact command(s) to run — no more, no less.

## Step 0 — Orient the user

If the user hasn't stated their goal clearly, ask:

> "What are you trying to do? For example: ingest new documents, check the status of a running job, re-run extraction, write extracted JSON to Neo4j, pull KG from another repo, turn a structured table into graph entities, or clean up duplicate entities?"

Once you know the goal, go to the matching section below.

---

## Preview a write with `--dryRun`

Every command that changes the graph, staging or vault files takes `--dryRun`: it plans from reads,
writes nothing, calls no LLM, and returns `dry_run: true` plus an `effect` block (what would change
with counts and samples, which topics and views go stale, how many LLM calls, whether it can be
undone and with what, whether the change travels to other machines). Read `effect` before the real
run, which prints the same block. On a command that does not support it yet, `--dryRun` fails with
"not available ... yet; nothing was changed" and does nothing.

## Upgrading a vault

A write command refuses with "this vault's data is at model N, the code needs M" (or "this graph's data ...") when the vault's committed files or this machine's graph predate the code. Reads still work and carry a warning. The migration to model 1 (the temporal model) was removed from artmind once every vault was at version 1, so there is no `artmind migrate` command: a vault at an older model needs an artmind release from before that removal, run from inside the vault. Do not hand-edit `<vault>/.artmind/data_model.yaml` to silence the gate.

- A graph that is behind its vault's *files* is a different, ordinary case: `artmind vault status` says so and `artmind vault sync` replays the committed changes.

---

## Situation Map

### A. Ingest new documents for the first time

**Single file (recommended, blocking):**
```bash
artmind ingest sync path/to/document.pdf --domain YOUR_DOMAIN
```
- If `--domain` is omitted, the CLI prompts interactively.
- Runs the full pipeline: convert → chunk → LLM extract → write to Neo4j.
- Takes a few minutes per document. Watch the log output.

**Folder of files (blocking):**
```bash
artmind ingest sync path/to/folder/ --domain YOUR_DOMAIN
```

**Background / batch (non-blocking):**
```bash
artmind ingest async path/to/document.pdf --domain YOUR_DOMAIN
# returns a job_id immediately
```
Then track it with the admin UI's dashboard (`artmind admin-ui`, then open `/dashboard`) or `artmind ingest job-status JOB_ID`.

**Just what changed, inside a vault:**
```bash
artmind ingest pending --compact       # read-only: new/changed mapped files, no LLM
artmind ingest async --pending         # one background job for exactly that list
```
`ingest pending` walks the vault the way `ingest async .` does (mapped folders only, no
`_Inbox`, no dot-folders) and applies the ingest's own rules: a note is listed when its body
changed since the extraction staged in its `document.json` (or its `_domain` changed), a
binary when its bytes differ from the ones last converted, a csv/xlsx when its bytes differ
from the ones registered. A note that only moved is not listed (re-ingesting it extracts
nothing). It prints `{notes, binaries, tables, errors}`, each entry a vault-relative `path`
and a `reason` (`new`/`changed`); `errors` names mapped files the ingest would refuse as they
stand (an `_artmind_id` collision, a `_domain` that is not a folder name). With nothing
pending, `ingest async --pending` prints `{"job_id": null, "file_count": 0}` and starts
nothing. This is what the Obsidian plugin's *Ingest what changed* runs.

**A vault-native markdown file gets its identity stamped on first ingest**:
`_artmind_id` (a uuid7) and `_domain` — and nothing else — are written into the
file's frontmatter, leaving its body and your own keys untouched; the Obsidian
Git plugin commits the change (artmind never commits). The version, body hash
and other per-ingest provenance live in the staging folder's `document.json`
(`.artmind/data/kg/<domain>/<note>/`), so re-ingesting never rewrites the note.
If a vault's git setup looks wrong (pushes rejected, a merge rebasing, generated
folders committed), run `artmind vault doctor`: it prints the exact fix for
each problem. Re-ingesting the same file later bumps the version only if the
body changed (an extraction that failed is retried at the same version);
editing only frontmatter (tags, title) takes a metadata-only fast path with no
new version and no re-extraction. If `--domain` is omitted, a file's own
`_domain` frontmatter wins over anything passed on the command line.

**Notes from an older artmind still carry `_version`, `_content_sha256`,
`_ingested_at` and friends.** They keep working. To move them into
`document.json` once: stop the ingest worker (the command refuses while it
runs, `--dryRun` included; `artmind ingest job-status` shows it), pause
Obsidian Git's auto commit-and-sync, then run
`artmind vault migrate-frontmatter --dryRun` and `artmind vault
migrate-frontmatter` (idempotent; re-run after an interruption), and commit
the result as one change. A note with no staging folder, unparsable or
BOM-prefixed frontmatter, or a duplicate `_artmind_id` is left untouched and
listed under `skipped` with the reason.

**A multi-file batch defers its projection rebuild to one pass at the end**
(true for both a folder `sync` and a multi-file `async` job) — every
document's observations get written, then one rebuild + one embed sweep
covers the whole batch. The deliberate next step after a bulk load is:
```bash
artmind projection synthesize --domain YOUR_DOMAIN --compact
```
This rewrites entity descriptions from their full observation set — the only
step in the pipeline that spends language-model budget without being asked
to, so it never runs automatically. See `/artmind-curate` for the full
`projection synthesize` reference.

**If the deferred rebuild fails** (Neo4j down or out of memory), the job's files
still show `completed`, but `ingest job-status <id> --compact` shows
`finalize.state: "failed"` and the reason. `pending` with `stalled: true` means
the worker died mid-rebuild: `ingest retry-job <id>` finishes it even though no
file is re-queued. To repair directly, and to clear a failed `finalize`:
```bash
artmind projection rebuild --sweep --compact   # batched full rebuild + both embed sweeps per domain
artmind projection status --compact            # expect drift false, unembedded_entities 0, unprojected_keys 0
```

**Which to use?**
- Single file or small batch → `sync` (simpler, log is right there)
- Large batch or want to keep working → `async`

**Batch concurrency limit — important:**
When running multiple background `sync` jobs in parallel, **cap at 5 concurrent jobs**. The LLM backend (Ollama cloud) has rate limiter constraints: running more than 5 simultaneous extraction jobs causes chunks to fail instantly with 0 entities extracted — the jobs appear to complete quickly but produce no useful output. Always wait for a batch of 5 to finish before launching the next batch.

**Need a domain first?** Ask the user: does a suitable domain already exist? Run:
```bash
artmind domains list
```
If not, point them at `/artmind-create-schema` to create one.

---

### B. Check the status of an async job

```bash
# List recent jobs:
artmind ingest jobs

# Status for a specific job:
artmind ingest job-status JOB_ID

# Detailed per-file results:
artmind ingest job-results JOB_ID

# List all recent jobs (optional status filter):
artmind ingest jobs
artmind ingest jobs --status failed
```

With `--compact`, each file in `job-status`/`job-results` carries `entities` and
`relationships`: what its extraction staged (distinct entities, not observations). They are
`null` until the file is extracted, and stay `null` for a skipped, failed, or no-op file, so
read `null` as "not extracted", never as "extracted nothing". While a file is in `extract_kg`,
`job-status` also gives its `chunk_progress` (chunks done per step).

**How a converted body looks.** Every converted document (pdf, pptx, docx, html) has its tables
unpadded, a cell merged across columns written once, empty rows and columns dropped, and each
table as its own block; a pptx slide's speaker notes follow it under `**Speaker notes:**`.
This only reaches a document when it is converted again.

**An audio recording that failed or came out empty.** Audio (`.m4a .mp3 .wav .aac .ogg .flac`)
is transcribed by the hex CLI on the device. A failed file's error says why: `Audio
transcription failed: audio transcription needs the hex CLI: brew install --cask
anomalyco/tap/hex`, or hex's own message (a model not downloaded names `hex model install
<id>`; a bad `ARTMIND_ASR_MODEL` / `ARTMIND_ASR_LANGUAGE` names the setting). `artmind vault
doctor` has a `hex (audio transcription)` row. A recording with no speech is ingested with an
empty body and `conversion.flagged: ["no speech recognised"]`. The transcript is plain text
(no timestamps); recordings transcribed before hex keep their timestamped text, and
`--reextract` never transcribes again.

**A converted pdf or pptx whose pages lost text.** docling can drop text without any
error (a table cell's last line, say). After converting a pdf or pptx, artmind compares each
page with the file's own text and flags a page that lacks it. `job-status` then shows
`page_check: {flagged, repaired, unrepaired}` for that file, the ingestion log has one
`lack source text docling should have kept` warning naming the pages, and the document's
`conversion.json` (beside its chunks) lists them under `conversion.flagged`
(`page`, `coverage`, `reason`). A pdf with no text layer (a scan) is `skipped`, never flagged.
`ARTMIND_PAGE_REPAIR` in `config.env` sets what happens next:

| Value | Effect |
|---|---|
| `detect` (default) | Flags only. No model call; nothing leaves the machine. |
| `repair` | Also sends each flagged **pdf** page, as an image, to `ARTMIND_IMAGE_MODEL` and uses its transcription if it covers the page's text and keeps every number; otherwise the page stays as docling made it (`unrepaired`). Answers are cached under `<data dir>/page_repair_cache/`. pptx pages are flagged, never repaired. |
| `off` | No check. |

`repair` sends page images to the configured provider, so it is opt-in. To repair a document
already converted: set `ARTMIND_PAGE_REPAIR=repair` and re-convert it (change the source file;
`--reextract` re-extracts from the stored markdown and does not convert again).

Job history is per data dir: inside a vault, it's the vault's `.artmind/data`. Jobs run before
the vault existed live in the old `~/artmind_data` registry, and don't show from inside the
vault.

If files failed, go to **Situation E** (retry).

---

### C. Write extracted JSON to Neo4j (without re-running LLM)

Use this when Neo4j had a problem and you want to replay already-extracted data, or after a `pull-kg`.

**Single document:**
```bash
artmind ingest write-to-graph DOCUMENT_NAME --domain YOUR_DOMAIN
```
`DOCUMENT_NAME` is the registered filename (e.g. `report.pdf`).

**All documents in a domain folder:**
```bash
artmind ingest write-to-graph --folder data/kg/YOUR_DOMAIN
```

**Folder that contains domain sub-folders (e.g. `data/kg`):**
```bash
artmind ingest write-to-graph --domain YOUR_DOMAIN --folder data/kg
```
The CLI will search recursively, show you the list of documents it found, and ask for confirmation before writing.

**Prerequisites:** The `document.json` must already exist in `data/kg/DOMAIN/DOCNAME/`. If it doesn't, run `extract-kg` first (Situation D).

**Chunk embeddings:** `write-to-graph` runs a resumable chunk-embedding sweep afterwards by
default — committed KG staging carries no vectors on purpose (see `docs/vault.md`,
"Embeddings"), so restoring from it (a fresh clone, a `pull-kg`, a wiped graph) always needs
this once. Pass `--noEmbed` to skip it and run it separately later:
```bash
artmind ingest embed-passages
```

---

### C.1 — Documents carry the wrong date (all `_valid_time_source: default_ingestion`)

Every document's date is resolved once, at extraction, and frozen into its staging folder. Symptom: `MATCH (d:Document) WHERE d._domain = $domain RETURN d._valid_time_source, count(*)` shows only `default_ingestion`, and `_valid_from` is a day you ran ingestion. Cause: no schema label or pattern matched the date. Fix it in the schema first (`temporal.document_patterns` for a date in the filename or first line; see the `artmind-create-schema` skill), then re-date what is already ingested:

```bash
artmind ingest retime --domain YOUR_DOMAIN --dryRun     # preview: counts per source, sample before/after
artmind ingest retime --domain YOUR_DOMAIN              # no LLM: rewrite staging, commit, one rebuild
artmind ingest retime --domain YOUR_DOMAIN --redoProperties --limit 5   # LLM: re-extract date properties
artmind ingest retime --domain YOUR_DOMAIN --redoProperties --document 2026-01-18.md   # one chosen entry
```

With no flags it is deterministic and cheap. It also applies the schema's property-key rules (`property_aliases`, singular/plural folding) to existing observations and drops every key the observation's class does not declare (the dropped values are kept under `logs/retime-dropped/<domain>/<folder>.json`), so run it after changing either; `--dryRun` shows what it would drop. It also re-derives chunk dates and occasion day keys (`name~YYYY-MM-DD`) and strips dates a model put in an occasion's name, always keeping existing observation ids: after a retime, a later `--reextract` replaces occasion observations rather than moving them in place. Table folders (`table2graph`) are skipped. `--redoProperties` re-asks, from the staged chunk text, only the `temporal:` properties of classes that declare one, with the document's date in the prompt (it is `ingest backfill-properties` over those classes in one pass). `date_or_time`-style properties become ISO dates instead of "today". Every other entity is never shown to the model, and a key the model does not answer keeps its value. It costs one LLM call per staged chunk that has a dated entity, keeps every entity's existing canonical name (identity is not re-decided), needs no chunk cache, and keeps each changed `observations.json` under `logs/backfill-stash/`. Run it with `--limit` first.

To see how each class of a domain is dated before or after a retime (read-only, no LLM): `artmind ingest date-audit --domain YOUR_DOMAIN` (or `just ingest-date-audit YOUR_DOMAIN`) reports, per class, the share dated by each date property, the precision mix (`day|half|month|quarter|year|none`), ranges, `unparsed` values that could not be read as a date, and `unknown` (property-dated observations stored without a precision, e.g. not yet retimed). A class with many `unparsed` values or a high `none` share needs a schema `temporal:` fix or a better `DATES` hint; a family root scans its children.

### C.2 — Fill a newly declared property on documents already ingested (`backfill-properties`)

A key added to a class's `properties:` reaches only documents extracted afterwards. To fill it on staged documents without re-running entities, names, relationships or summaries:

```bash
artmind ingest backfill-properties --domain YOUR_DOMAIN --entityClass CLASS --property key[,key] --dryRun   # documents, chunks, LLM calls; asks nothing
artmind ingest backfill-properties --domain YOUR_DOMAIN --entityClass CLASS --property key --match '2026-01-*'  # a few folders first
artmind ingest backfill-properties --undo RUN_ID [--dryRun]          # put back what run RUN_ID wrote, commit, rebuild
artmind ingest backfill-properties --retryCommit RUN_ID [--dryRun]   # commit what a failed commit left staged
```

The keys must be declared on the class. One LLM call per staged chunk holding an observation of the class: **each such chunk's text goes to the configured provider** (answers cached under `logs/backfill-cache/`, so a re-run resumes). Only the named keys of observations that get a value change; a key the model does not answer keeps its value, and a document where nothing is filled is not written. Changed documents are committed and the projection is rebuilt once. Each run keeps `manifest.json` and the pre-run `observations.json` and chunk-cache files under `logs/backfill-stash/<run_id>/` (private, never pruned); raw answers of failed or cut-off calls go to `logs/extraction-debug/<domain>/<folder>/`. It refuses while the ingest worker is running. `artmind domains property-audit --domain YOUR_DOMAIN` shows which keys are worth declaring or dropping first.

---

### D. Re-run LLM extraction on an already-ingested document

Use when extraction failed mid-way. (For a schema change, use `--reextract` below.)

```bash
artmind ingest extract-kg DOCUMENT_NAME --domain YOUR_DOMAIN
```

`extract-kg` finds the note in **this machine's** registry. A note ingested on
another machine of the same vault is staged and in the graph but not in this
registry, and `extract-kg` reports `not found in registry` (it then prints the
command below). Re-extract such a note from inside the vault with:

```bash
artmind ingest sync "<vault-relative path>" --reextract
```

A re-extraction that fails, or comes back empty for an unchanged note, keeps the
note's previous extraction and marks the file failed — re-run the same command. That
re-run redoes every chunk (the failed re-extraction is discarded whole), unlike a
plain `ingest sync` / `retry-job`, which redoes only the failed chunks.

This skips chunks that already succeeded and only re-runs failed/missing ones. After it completes, write to Neo4j:

```bash
artmind ingest write-to-graph DOCUMENT_NAME --domain YOUR_DOMAIN
```

**If the document isn't registered at all** (no chunks exist), you need `sync` first (Situation A).

**After a schema/prompt change (e.g. `artmind init --force`), re-extract unchanged vault notes and converted documents (pdf, docx, pptx) with `--reextract`.**
An unchanged note otherwise takes the metadata-only fast path and an unchanged binary is a `no_op` (nothing re-extracted either way), and `ingest pending` does not list them:

```bash
artmind ingest async "$VAULT/Journal" --reextract --match '2026-10-*.md'   # queued job; `ingest sync` works too
```

The file is not edited and keeps its version; every chunk is re-extracted (an LLM
call each, so start with one file or a narrow `--match`), and its graph contribution
is replaced as for a content change. No separate `extract-kg` / `write-to-graph`
afterwards. A pdf/pptx is re-extracted from the markdown its first conversion
stored: the source is never converted again, moved or edited (to re-convert it, change
the source) -- unless that markdown was edited since its last extraction, in which case
the source is converted again first. A .docx is always converted again (no model call:
image descriptions are reused), so one converted before the current .docx conversion
gains its comments, accepted tracked changes and tidy tables; its version bumps only if
the body changed. Tables and ad-hoc files ignore `--reextract`.

A .docx converts with its tracked changes accepted (as the document reads once they
are), its Word comments as `> [!comment]` callouts quoting the words they highlight
(with replies) right after their paragraph, inside their list item, or after the table
holding them (naming the row), and its tables unpadded, without empty rows or columns,
each a top-level block. A comment whose text docling never reached (a header, footer or
text box) goes under `## Document comments` at the end.

---

### D.1 — Extraction is stuck/crawling (e.g. repeated "Connection error") — halt and resume safely

Large documents (hundreds of chunks) can hit transient LLM-provider connection errors partway through. It is **safe to kill the worker at any time** — progress is durable per chunk *and per step* (`entities`/`properties`/`relationships`) in the `kg_chunk_status` table, not just per file. Killing it does not lose completed work.

1. **Find the stuck file and job:**
   ```bash
   artmind ingest jobs --status processing
   artmind ingest job-status JOB_ID
   ```
   Look at `chunk_progress` per file — a file with `entities_done` far behind `total_chunks`, or one that hasn't advanced in a while, is the culprit.

2. **Confirm the error pattern** (optional, for diagnosis):
   ```bash
   tail -200 logs/artmind_worker.log | grep -i "connection error"
   ```

3. **Kill the worker:**
   ```bash
   ps aux | grep worker.py   # find the PID
   kill PID
   ```
   The worker's pid file lives at `.artmind/worker.pid` (beside `state.json`,
   inside the vault). Find the PID with `ps`, not by reading that file:
   liveness is the file's `flock`, not the number written in it, and the
   worker never unlinks the file on exit -- a leftover, unlocked
   `worker.pid` after a kill or crash is normal, not a bug. Never
   `kill $(cat worker.pid)`: that number can belong to an unrelated process
   the OS has since recycled it to (potentially a privileged one), so
   killing it blindly is unsafe. The file is stale-safe either way -- the
   next `_ensure_worker_running()` call (e.g. from `async` or `retry-job`)
   takes the lock and overwrites it automatically. No manual cleanup needed.

4. **Resume the specific stuck document with `extract-kg` — not `retry-job`:**
   ```bash
   artmind ingest extract-kg "DOCUMENT_NAME" --domain YOUR_DOMAIN
   ```
   This re-reads `kg_chunk_status` for the document and skips every chunk+step already marked `ok`, retrying only `failed`/not-yet-attempted ones. `extract-kg` works directly off `kg_chunk_status` and ignores the job-file status entirely, so it's the right tool for one document. To re-run the whole stalled job instead, `retry-job` (Situation E) now re-queues the file the dead worker was on as well.

5. **Large documents take hours — run it detached, not blocking:**
   ```bash
   nohup artmind ingest extract-kg "DOCUMENT_NAME" --domain YOUR_DOMAIN > /tmp/extract.log 2>&1 &
   ```
   Poll progress with `job-status` or by tailing `logs/artmind_ingestion.log`, rather than waiting on a blocking foreground call (which will time out in most shells/harnesses long before a 500+ chunk document finishes).

6. **To verify it's truly resuming (not redoing) rather than trusting the log alone:**
   ```bash
   artmind ingest job-chunks JOB_ID "DOCUMENT_NAME" --compact
   ```
   Returns one row per chunk — `{"seq": 1, "e": "ok", "p": "ok", "r": "ok"}` — where `e`/`p`/`r` are the entities/properties/relationships steps. Chunks already `ok` should stay `ok`; only chunks previously `failed` or unattempted should change.

   **Don't query the registry DB directly for this.** The live registry lives under the data dir (a vault's `.artmind/data`, else `$ARTMIND_DATA_DIR`, default `~/artmind_data`), not in the working directory — and a stale `data/document_registry.db` may well exist in a source checkout, so a relative path can read the wrong database and return confidently wrong answers at exactly the moment you are checking whether work is being redone.

   In the log itself, a genuine skip shows only the `Chunk N/743 (...)` header line with no `entities`/`properties`/`relationships` sub-lines — real work shows all three (or a silent `skipped` if the chunk legitimately had zero entities).

Once extraction finishes, write it to Neo4j as usual (Situation C).

---

### E. Retry a failed async job

```bash
artmind ingest retry-job JOB_ID
```

This re-queues files with job-file status `failed` (and `skipped` if `--includeSkipped` is passed), and starts the worker.

**A stalled job** — `job-status` shows `"stalled": true`: the job is `processing` but no worker holds the lock, because the worker died mid-job — is retried the same way. `retry-job` then also re-queues the file left at `processing`, and re-queues the job even if nothing failed (its remaining `queued` files are the retry). Chunk statuses are keyed by content hash, so a re-queued file whose content is unchanged keeps its finished chunks. While a live worker still runs the job, `retry-job` refuses: wait for it, or stop the worker first.

`--compact` prints `{job_id, domain, retried, deregistered, files, stalled, requeued}`. The admin console's dashboard and the Obsidian plugin's job card both offer **Retry** for a failed or stalled job.

To also force re-processing of files that were skipped as duplicates:
```bash
artmind ingest retry-job JOB_ID --includeSkipped
```

---

### F. Pull KG JSON from an external / team repository

Useful when another team has already run extraction and shared the JSON in a Git repo — no need to re-extract.

```bash
# 1. Pull the KG JSON (sparse git checkout — only fetches the target path)
artmind ingest pull-kg \
  --repo git@github.com:ORG/REPO.git \
  --repoPath data/kg/DOMAIN_FOLDER \
  --domain YOUR_DOMAIN

# 2. Write the pulled documents to Neo4j
artmind ingest write-to-graph --folder data/kg/YOUR_DOMAIN

# 3. Optionally propose duplicate-entity merges (Situation G) for artmind-curate to review
artmind ingest refine-graph --domain YOUR_DOMAIN --dryRun
```

**Conflict:** If a document sub-folder already exists locally, `pull-kg` aborts and lists conflicts. Resolve by renaming or deleting the local copy, then re-run.

**Auth:** Uses your existing Git credentials (SSH keys / credential helpers). Set `GITHUB_TOKEN` for HTTPS fallback.

---

### G. Propose duplicate / similar entities for curation review

After ingesting several documents, entity names may duplicate (e.g. "Holmes", "Sherlock Holmes"). This command **proposes** same-as groups; it does not merge anything itself — hand off to `/artmind-curate` to review and approve:

```bash
# Step 1 — dry-run: compute proposals, save for review
artmind ingest refine-graph --domain YOUR_DOMAIN --dryRun --output merges.json

# Step 2 — review merges.json; edit if needed

# Step 3 — write the reviewed candidates as same-as proposals
artmind ingest refine-graph --fromFile merges.json

# Step 4 — review and approve in the queue (artmind-curate's job)
artmind sameas list --status open --compact
artmind sameas approve <proposal_id> [<proposal_id> ...]   # several ids = one rebuild
```

**Focused proposing** (only specific entities):
```bash
artmind ingest refine-graph --domain YOUR_DOMAIN \
  --filter "Holmes,Watson,Moriarty" \
  --dryRun --output merges.json
```

**Backfill missing embeddings** (needed for entity-resolve queries and for
`sameas propose`'s candidate generation):
```bash
artmind ingest embed-entities --domain YOUR_DOMAIN
```

**Backfill missing chunk embeddings** (needed for vector/text search over chunks —
`write-to-graph` runs this automatically unless `--noEmbed` was passed):
```bash
artmind ingest embed-passages
```

---

### H. Remove a document from the graph

**Retire** — moves the document and everything it asserted from `latest` to `history`: an
assertion-time act with no date semantics. Its observations stay in storage and stay reachable
by asking for them (`query document-history`, or `query entity-history --name/--key` once the
entity itself is gone), but leave every index (vector/full-text search,
`chunks`, doc listings). Entities left with no `latest` observation anywhere are then removed by
the projection rebuild — not a guess, an arithmetic fact about what nothing asserts any more.
Reversible with `docs restore`:
```bash
artmind docs retire --domain YOUR_DOMAIN --documentName DOCUMENT_NAME
artmind docs restore --domain YOUR_DOMAIN --documentName DOCUMENT_NAME
```

A retirement is a vault file (`.artmind/data/curation/lifecycle/`), so it
reaches every machine through `vault sync`, and it **sticks**: re-ingesting
the document, or another machine replaying it, keeps it retired. Only `docs
restore` brings it back.

**Archive** — the only actual removal artmind has (there is deliberately no
`purge`). Bundles the document (staged KG JSON, vault markdown, original
binary if any, a manifest) under `ARTMIND_ARCHIVE_DIR`, then removes it from
BOTH the graph and the vault (deletes the file; Obsidian Git commits the
removal — artmind never commits):
```bash
artmind docs archive --domain YOUR_DOMAIN --documentName DOCUMENT_NAME
artmind docs archived --domain YOUR_DOMAIN                    # list what's archived
artmind docs restore-from-archive --id ARTMIND_ID             # lands back as history, never latest
```
`restore-from-archive` deliberately does not promote the document to
`latest` — run `docs restore` afterward if that's really wanted. Deleting the
archive bundle itself is a filesystem act outside any artmind command, on
purpose, so archiving stays undoable.

**Re-ingest in place** — replace a document with an edited version idempotently (retracts the
prior version, then re-commits under the same identity — re-ingesting a known identity is
always a replace now, there is no `--replace` flag to pass):
```bash
artmind ingest sync EDITED_FILE --domain YOUR_DOMAIN
```
A changed note is fully re-extracted on its own (content tier, version bumped) — the Obsidian
plugin's Ingest button (`ingest async --pending`) does exactly this. `--reextract` is only for
an **unchanged** note (e.g. after a schema edit); on an edited one it just re-runs the LLM.
Facts the new version no longer states stay as `:ObservationHistory`; check what changed with
`artmind query document-history --domain YOUR_DOMAIN --documentName NAME`.

**Registry gone stale or wiped** (e.g. after restoring a graph-only snapshot,
or a doubt about whether path↔id lookups are current)? Rebuild it from vault
frontmatter rather than re-ingesting:
```bash
artmind docs reindex --compact
```
Safe to run any time — the registry is never authoritative, so this always
just re-derives it from what the vault actually says. csv/xlsx can't be
rebuilt this way (their identity is path-only); re-ingest them directly to
re-register.

---

### I. A structured table's classification is stuck, or you want to re-classify it

Structured files (csv/xlsx, ingested with the same `artmind ingest sync FILE` — the domain
comes from the file's folder mapping in `.artmind/vault.yaml`, else `--domain DOMAIN`)
register as **tables**, not documents. After registration each table gets classified in three
independent steps, each tracking its own status — `pending` | `ok` | `failed`:

**A registered table already knows its domain — never ask the user for it.** Every command
that takes a TABLE (`db schema`, `db grain`, `db propose`, `db mappings`, `ingest table2graph`,
…) resolves it by name from the structured registry and uses the domain it was ingested under,
so **omit `--domain`**. Only if the command fails with "ambiguous across domains" (the same
table name registered in two domains) pass `--domain` — and take the candidates from that
error, or from `artmind db list --compact`, rather than asking. The `--domain DOMAIN` in the
examples below is that optional narrowing.

| Step | Answers | Confirm with |
|---|---|---|
| `grain` | do these rows record facts (`instance`/`lookup`) or assert rules (`normative`)? | `db grain TABLE --set` |
| `bridge` | which columns' *values* are worth searching the graph for? | (CLI-only today) |
| `mapping` | which columns denote instances of which graph entity class? | `db mappings TABLE confirm ...` |

**Check the current status:**
```bash
artmind db schema TABLE --domain DOMAIN     # includes grain_status / bridge_status / mapping_status
artmind db bridge --domain DOMAIN           # same three, for every table at once
```

**Any step `failed`, or still `pending` on an older table — re-run just what's needed:**
```bash
artmind db propose TABLE --domain DOMAIN
```
By default this retries only steps that aren't already `ok`, leaving succeeded ones alone —
the same "resume only what's broken" shape `extract-kg` has for a document's chunks
(Situation D.1). It is safe to re-run; confirmed values are never overwritten.

**Re-run one specific step** (e.g. after editing the domain schema, which only affects mapping):
```bash
artmind db propose TABLE --domain DOMAIN --step mapping
```

**Force a step that already succeeded** (a second opinion, or post-schema-edit):
```bash
artmind db propose TABLE --domain DOMAIN --step mapping --redo
```
Without `--redo` an already-`ok` step is skipped, so this is the only way to re-ask it.

**After renaming or removing a schema class**, re-run the mapping step: on success it deletes
the table's *unconfirmed* mappings to classes the schema no longer declares (reported as
`pruned_mappings`). Confirmed ones are kept and reported as `stale_confirmed_mappings` — hand
those to `/artmind-curate`.

**Diagnosing a `failed` step:** no error text is stored — by design, matching the rest of the
pipeline. Check the logs:
```bash
tail -50 logs/artmind_ingestion.log | grep -i "propose_table_semantics"
```

Common causes:
- **`mapping` fails with "no schema file (or no entity types)"** — the domain has no schema
  YAML, or it's a dotted sub-domain that hasn't been harmonized. Run `artmind domains list` to
  check; use `/artmind-create-schema` to create one, or `artmind domains harmonize`.
- **All three `failed`** — the LLM was unreachable at the time. The ingest hook is best-effort
  and only logs a warning rather than failing the load, so the table registered fine and just
  needs `db propose`.
- **All three still `pending` on a long-registered table** — it predates this pipeline. The
  migration defaults every existing table to `pending`; it cannot know whether a step had
  effectively already happened. `db propose` is the fix.

**Classify a whole domain at once:** the admin UI's *Structured data* tab has a
"Classify all unclassified" button (`artmind admin-ui`, then open `/dashboard`), which runs the
same code this command does. The three dots per table row are grain/bridge/mapping status.

**Once the steps report `ok`, the proposals still need a human.** Everything lands
*unconfirmed*. Judging whether a proposed grain or `column → entity_class` mapping is actually
*right* — and confirming or rejecting it — is `/artmind-curate`'s table review (`references/tables.md`), not this skill.
This skill gets a stuck step running again; that one adjudicates what it produced.

---

### J. Build graph entities from a structured table (`table2graph`)

A registered table's rows can become graph entities and relationships directly — no LLM —
when a **table mapping** says how: `domains/table_mappings/<name>.yaml` in the run folder (or
vault), naming which schema classes a row yields, how names and properties derive from
columns, and which relationships connect them. Authoring one is `/artmind-create-schema`'s
job (its "Table mappings" section); running it is this skill's.

```bash
artmind ingest table2graph TABLE --dryRun   # validate + counts, writes nothing
artmind ingest table2graph TABLE            # stage + commit + embed sweeps
artmind ingest table2graph TABLE --noEmbed  # big table: embed later
artmind ingest embed-entities --domain DOMAIN && artmind ingest embed-passages
```

**Which tables are waiting?** `artmind ingest table2graph --pending --compact` lists every
registered table a mapping matches whose projection on this machine is out of date, as
`[{table, domain, mapping, reason}]`: `missing` (never projected here), `table_refreshed` (the
table was re-ingested or refreshed since), `mapping_changed` (the mapping was edited since --
comments and key order do not count), or `ambiguous` (two mappings match; `table2graph`
refuses until one `table:` pattern is narrowed). Read-only; `--domain` scopes it. It compares
the registry and the mapping with the staged projection, `kg/<domain>/table__<table>/document.json`.

No `--domain` needed: the table's own registered domain is used (see Situation I). The dry-run
report's `domain` field shows which one; use that for the `embed-entities` line.

The mapping is found by its `table:` glob (`hercules_output_*` matches every dated export);
pass `--mapping FILE` to override. Several TABLEs may be given at once.

**Read the dry-run report before committing.** Per entity: `built`/`kept` and every
`skipped` reason with a count (a required column was empty, a name template lacked a value).
Per lookup (e.g. a manager column resolved to the manager's own row): `resolved`, `stubbed`,
and the distinct `unresolved_values` / `ambiguous_values` — these are the rows to check.
`warnings` lists properties or rel_types the mapping writes that the schema does not declare;
fix the schema (or the mapping) rather than ignoring them.

**Re-running replaces.** The table is one Document (`table:<domain>:<table>`), each row a
DocChunk; a re-run demotes the previous run's observations and rebuilds, exactly like
re-ingesting a document. Staged JSON lands in `data/kg/<domain>/table__<table>/`, so
`write-to-graph --folder data/kg/DOMAIN` replays it.

**Other machines.** `table__*` staging is gitignored, so another machine that pulls the vault
re-projects the table itself with `artmind vault sync` — when the table's CSV, its mapping or
its domain schema changed in git. Edit the mapping, let Obsidian Git commit it, and the other
machine follows on its next `vault sync`; remove the mapping and the table's graph document is
retracted there. A table no mapping names is restored to the structured store only.

**Where `vault sync` starts.** Each store has its own bookmark: the graph's is a node in the
graph (shared by every machine using the same AuraDB), the structured store's is in this
machine's `.artmind/state.json`. `artmind vault status` shows both and what is pending. On a
shared AuraDB a document the other machine ingested is skipped by fingerprint, so its
`vault sync` mostly just restores tables into DuckDB. A new machine on a shared graph runs
`artmind vault sync --store structured --bootstrapEmpty` once, then plain `vault sync`.

**If it fails after "observations committed".** Rows commit in one transaction, then the
projection is rebuilt in batches (a large table overruns Neo4j's per-transaction memory,
`MemoryPoolOutOfMemoryError`, in one). A failed batch leaves part of the projection stale:
re-run the same `ingest table2graph` — it is idempotent — or `artmind projection rebuild --sweep`.

**Refreshed tables.** A replace-mode table is one snapshot. For history, load every export
of the same report into ONE temporal table — the table name otherwise comes from the file
name, so `report_20260921.xlsx` and `report_20261021.xlsx` would be two unrelated tables:

```bash
# first export: seeds the SCD-2 history
artmind ingest sync report_20260921.xlsx --domain DOMAIN --tableName report --refreshMode temporal --businessKey KEY
# every later export: lands as a new version of the same table
artmind ingest sync report_20261021.xlsx --domain DOMAIN --tableName report
```

Later exports need no `--refreshMode`/`--businessKey`: an existing table keeps its recorded
ones, and a request that would discard its history (`--refreshMode replace`, a different
key) is refused. `table2graph` then projects every row version, each entity keeping its
latest version by default — so last year's segments survive this year's refresh. `--asOf
DATE` projects only the versions in force on that date. Make sure the mapping's `table:`
pattern matches the chosen name.

### K. A search-only (chunks-only) domain

A schema with `graph_extraction: false` makes its domain chunks-only: `ingest sync|async`
stops at DocChunks + embeddings, with no LLM call (no entities, properties, relationships,
or document summary). `artmind query domains-overview --compact` shows such
a domain with `"graph_extraction": false` and store `chunks`; `ingest empty-extractions`
ignores it, since empty observations are its intended result.

Switching an existing domain:

```bash
# graph -> chunks-only: set graph_extraction: false in the schema, then
artmind ingest sync "<folder>" --domain DOMAIN --reextract   # retires its entities to history
# chunks-only -> graph: remove the flag (add entity_types), then the same command re-extracts;
# embeddings are reused
```

`table2graph` does not read the flag.

### L. Prepare converted text before extraction (preprocess recipes)

A domain schema can bind a **preprocess recipe** to a source type (`preprocess: {audio: NAME}`):
every conversion of that type is then prepared (learned name corrections, prompted clean-up)
before it is versioned and extracted, and the converter's own output is kept as
`<key>_chunks/raw.md`. Use the `artmind-create-preprocess` skill to author recipes and review
name proposals.

```bash
artmind preprocess names list --domain DOMAIN --compact          # spellings awaiting a decision
artmind ingest preprocess --domain DOMAIN --dryRun --compact      # re-prepare earlier documents
```

`--reextract` never re-prepares: it re-reads the stored (prepared) markdown. `job-status` shows a
`preprocess` summary per file; a step with `fell_back` kept its input.

A binding with `output: note` (for example voice memos) writes the prepared text into the vault
as a note beside the binary, and that note is what gets ingested; the binary itself never becomes
a document. Re-runs never overwrite a note the user edited: the new text appears as
`_Inbox/<note> (regenerated).md` to merge by hand. See `docs/ingestion-paths.md`.

### Images in notes

- A vault note's embedded images (`![[x.png]]`, `![alt](x.png)`) are described and their descriptions
  join the note's indexed text. The note file is not changed.
- `ingest sync` JSON has an `images` block with counts of embeds, described and failed images. An
  image that fails keeps its embed; the next sync retries it.
- A dry run (`ingest sync --dryRun`) counts images that still need a description (`image_description`).
- To turn this off for one domain, set `describe_note_images: false` in its schema.
- For html pages whose images changed, run `ingest sync --reextract` on the page.

### M. How much did extraction drop? / Is extraction losing facts?

- `artmind extraction drops --domain <d>` — per reason, its count and share of items. A reason in
  `over_threshold` (above 5 %) needs an explanation: `undeclared_relationship` usually means the schema
  lacks a relationship the text has; `unlinked_endpoint` means an endpoint was not a mention of the
  document. `--samples 5` shows the items (names the model wrote). Only `extraction: linking` domains
  log drops.
- `artmind extraction check --domain <d> --dryRun` first: it shows the sample, the LLM calls (two per
  chunk) and the cost. Then run it without `--dryRun`. It sends sampled chunk text to the configured
  provider. Read `summary.claims`, `summary.roles`, `summary.dates` (shares recovered).
- To compare two vaults over the same notes: run `check` in the first, then in the second with
  `--sampleFrom <first run file> --compare <first run file>`.
- From a Claude Code shell, unset `ANTHROPIC_BASE_URL` for the run (`env -u ANTHROPIC_BASE_URL artmind
  extraction check ...`), as for any real LLM step.

### N. Index working folders without a vault (`index-lite`)

A folder that needs only to be *found* (statements, official papers, code projects) does not
need its own vault: `artmind index-lite` writes a searchable index of it into this vault.
Give a folder a vault when its *contents* should answer questions (entities, history,
conflicts); give it an index when "which file is about X, and where is it?" is enough.

Roots go in `.artmind/index_lite.yaml` (`mode: files` describes each file from its content,
`readme` reads existing READMEs (or a `pyproject.toml` / `package.json` description), `project` also writes a generated README block per folder).
Each root becomes `Index/<name>/index.md`; map `Index/**` to a chunks-only domain (the seeded
`index` schema) and ingest it like any note.

```bash
artmind index-lite run --dryRun --compact     # what would be read, described and written
artmind index-lite run --compact              # describes at most --maxFiles changed files per root
artmind index-lite status --compact           # roots, last run, files waiting
artmind ingest sync "Index" --compact         # make the indexes searchable
```

Re-runs are cheap: unchanged files are not read and cached descriptions are reused. File
samples and READMEs go to the configured provider; nothing is kept from the conversions.

A file that fails for a passing reason (a cloud-drive read timeout, a docling timeout, a
failed model call) is a `failed` row, counted in the result's `failed` and in `status`. The
next runs retry it, up to 3 times while it is unchanged. To retry every failed file again,
run `artmind index-lite run --retryFailed --compact`. Progress goes to stderr, one line per
file. A long run saves the index every minute, so a stopped run keeps what it read.

Old Office files (`.doc`, `.ppt`, `.xls`, `.rtf`) are read through LibreOffice when it
is installed (`brew install --cask libreoffice`). Without it they are listed by name only; the
next run after installing it reads them.

---

## Full Pipeline Reference (happy path)

```
1. artmind domains list                              # confirm domain exists
2. artmind ingest sync FOLDER --domain DOMAIN        # ingest (or async + dashboard)
3. artmind projection synthesize --domain DOMAIN     # deliberate second step of a bulk load
4. artmind ingest refine-graph --domain DOMAIN \
     --dryRun --output merges.json                  # optional: propose duplicate merges
5. artmind ingest refine-graph --fromFile merges.json  # writes proposals, doesn't merge
6. artmind sameas approve <id> [<id> ...]           # artmind-curate reviews, then approves (one call, one rebuild)
```

**Team / import workflow:**
```
1. artmind ingest pull-kg --repo ... --repoPath ... --domain DOMAIN
2. artmind ingest write-to-graph --folder data/kg/DOMAIN
3. artmind ingest refine-graph --domain DOMAIN --dryRun   # propose duplicate merges
```

**Vault workflow (what the Obsidian plugin runs):**
```
1. artmind vault sync --compact                      # apply the other laptop's commits first
2. artmind ingest pending --compact                  # what changed here
3. artmind ingest async --pending --compact          # ingest exactly that, in the background
4. artmind ingest table2graph --pending --compact    # tables waiting for the graph
5. artmind ingest table2graph TABLE --dryRun --compact, then without --dryRun
```

**Re-run / repair workflow:**
```
1. artmind ingest extract-kg DOC --domain DOMAIN     # re-run LLM extraction
2. artmind ingest write-to-graph DOC --domain DOMAIN # push to Neo4j
```

---

## Common Gotchas

| Symptom | Likely cause | Fix |
|---|---|---|
| `No document sub-folders with document.json found` | Passed a high-level folder (e.g. `data/kg`) instead of the domain folder | The CLI will now search recursively and confirm — just proceed, or pass `--folder data/kg/DOMAIN` directly |
| `Document not found in registry` | Never ingested on **this machine** — either never ingested, or ingested on another machine of the vault (then the message says it is staged) | Never ingested: `artmind ingest sync FILE`. Staged elsewhere: `artmind ingest sync "<path>" --reextract` from inside the vault |
| `No chunks found` | `sync` hasn't been run yet, or only `async` was submitted but not completed | Check with `artmind ingest jobs`; if needed run `sync` |
| File failed, `kg_error` says "schema <domain> breaks the schema-led contract (N issue(s)): ... Port it: docs/schema-port-guide.md" | The domain's schema fails the contract; ingest refuses it before any LLM call and keeps the previous staging | `artmind domains validate --domain DOMAIN --compact` lists the issues (`contract_warnings`); fix them as `docs/schema-port-guide.md` says, then re-run |
| Extraction completes in seconds with 0 entities and all chunks failed | Too many concurrent jobs — Ollama cloud rate limiter rejected requests | Run max 5 jobs at a time. The file is marked failed and its previous extraction is kept; re-run it (`extract-kg`, or `ingest sync "<path>" --reextract`) |
| A note's facts are missing from answers though its text is there | Its staged extraction is empty (an earlier bad run, before the loss guard) | `artmind ingest empty-extractions --domain DOMAIN` lists such notes; re-extract each with `artmind ingest sync "<path>" --reextract` |
| Job stuck in `processing`, or crawling with repeated `Connection error` on chunks | Worker crashed or hit transient LLM-provider connection errors on a large document | Kill the worker (safe — progress is per-chunk/per-step durable). Then either `artmind ingest retry-job JOB_ID` (the job now reads as stalled, and the stuck file is re-queued) or `artmind ingest extract-kg DOC --domain DOMAIN` for one file. See Situations D.1 and E. |
| Empty graph after Neo4j restart | Neo4j was ephemeral and lost data | Run `artmind session initiate` to restore from snapshot (it restores the graph's sync bookmark too), or `write-to-graph` if JSON exists |
| `vault sync`: "unresolved conflicts in N file(s) under .artmind/" | Obsidian Git's merge stopped on a conflict in artmind's generated files — two machines regenerated the same document folder, table or curation record | `artmind vault resolve --dryRun` to see the side each takes, then `artmind vault resolve` (one whole side per unit, staged, never committed; it refuses while the worker runs or when no merge is in progress); resolve any `reported` or `pending` notes in Obsidian, let Obsidian Git commit the merge, then `vault sync` |
| `vault sync`: "no graph/structured bookmark recorded yet" | This store has never been synced on this graph/machine (or the snapshot predates bookmarks) | `vault sync --bootstrapSynced` if the store is known-current, else `--bootstrapEmpty`; add `--store graph`/`--store structured` to do one store only |
| `vault sync`: "the graph bookmark ... is not a commit in this clone" / "not an ancestor of HEAD" | Another machine sharing the graph synced commits this clone has not pulled — or, if pulling doesn't clear it, history was rewritten | Let Obsidian Git pull (merge), then re-run `vault sync`. Still refused after pulling? Follow the message: `vault sync --store <name> --bootstrapSynced` if that store is known-current, else `--store <name> --bootstrapEmpty` |
| Duplicate entities after merging domains | Same-as review not run | Run `refine-graph --dryRun` to propose, then `sameas approve` (see Situation G) |
| A structured table shows `mapping_status`/`bridge_status`/`grain_status` = `failed`, or a long-registered table is still all `pending` | Best-effort LLM call failed at ingest time (unreachable model), or the table predates the classification pipeline | `artmind db propose TABLE --domain DOMAIN` — retries only the steps not already `ok`. See Situation I. |
| `db propose` fails on the mapping step with "no schema file" | Domain has no schema YAML, or a dotted sub-domain was never harmonized | `artmind domains harmonize`, or create one via `/artmind-create-schema`. Grain and bridge still succeed independently. |
| `table2graph`: "no table mapping matches" | No `domains/table_mappings/*.yaml` has a `table:` pattern for this table (or its `domain:` differs) | Author one with `/artmind-create-schema` (Table mappings), or pass `--mapping FILE`. See Situation J. |
| `table2graph`: "is invalid for table" | The mapping names a column the table lacks, a class the schema lacks, or a template variable nothing defines | Every problem is listed at once; fix the mapping and `--dryRun` again |

---

## Getting Help

```bash
artmind ingest --help                  # list all ingest sub-commands
artmind ingest COMMAND --help          # help for a specific command
```

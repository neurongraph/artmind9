import glob
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import warnings
import datetime as _datetime
from collections.abc import Callable
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha1, sha256
from pathlib import Path

import yaml
from loguru import logger
from neo4j import GraphDatabase

from artmind import document_context as dc
from artmind import summary_build, summary_tree
from artmind.db import _get_db, _registry_row_by_artmind_id
from artmind.document_identity import (
    canonical_path,
    compute_content_sha256,
    decide_version,
    document_key,
    is_plain_folder_name,
    KEY_SEPARATOR,
    ingest_baseline,
    markdown_path_for,
    Resolution,
    VersionDecision,
    mint_artmind_id,
    needs_stamp,
    resolve_canonical_path,
    resolve_identity,
    write_document,
)
from artmind import passage_store, passages, summary_store
from artmind.setup import _setup_neo4j
from artmind.vault_git import current_commit as _vault_current_commit
from artmind import extraction as _extraction
from artmind.extraction import (
    build_properties_prompt,
    embed_text as _embed_text,
    call_llm as _call_llm_text,
    extract_with_retry as _llm_extract_shared,
    TruncatedAnswer,
    parse_json_response as _parse_json_response,
    entities_list_text as _entities_list_text,
    ibm_ica_client_env as _ibm_ica_client_env,
    describe_image,
    image_timeout,
)
from artmind.jobs import _update_job_file_status, _update_job_status
from artmind.md_tables import (
    is_table_row as _is_table_row,
    is_table_separator_row as _is_table_separator_row,
    carry_trailing_table_headers as _carry_trailing_table_headers,
    reattach_table_headers as _reattach_table_headers,
)
from artmind.structured import STRUCTURED_EXTENSIONS
from paths import (
    ARTMIND_VAULT_DIR,
    DOMAIN_SCHEMAS_DIR,
    KG_DIR,
    LOGS_DIR,
    MARKDOWNS_DIR,
    ORIGINALS_DIR,
    PROJECT_ROOT,
)
from utils.functions import load_env, log_llm_call, resolve_llm_model, run_command

IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
}

# A standalone image is described by the image model (`ARTMIND_IMAGE_MODEL`),
# never converted by docling: docling reads an image as a one-page scanned pdf
# (layout model + OCR), and the description of its page render never reached
# the body (spec docs/superpowers/specs/2026-12-17-image-conversion-study.md).
STANDALONE_IMAGE_SUFFIXES = frozenset(IMAGE_EXTENSIONS) | frozenset({".webp"})

# Legacy Word (.doc) is converted to .docx by LibreOffice (`soffice`), then
# takes the .docx path. Without LibreOffice the file fails with a message
# naming the fix.
LEGACY_WORD_SUFFIXES = frozenset({".doc"})


# What artmind can actually ingest. `ingest_file` routes every non-`.md` file
# to docling, so without this an Obsidian vault's `.canvas` files (JSON) are
# handed to a document converter that cannot read them, and its `.png`
# attachments run through image description at full LLM cost merely for being
# present. Unknown types are skipped by a directory walk and reported by the
# caller -- never silently attempted.
#
# Derived from the sets that already define what each pipeline handles, so a
# type added there cannot silently vanish from directory walks -- which is
# exactly what happened to `.xlsm`, declared in STRUCTURED_EXTENSIONS but
# missing from a hand-maintained copy of this list.
from artmind.html_convert import HTML_SUFFIXES  # noqa: E402  (docling loads on call)

DOCLING_SUFFIXES = frozenset({".pdf", ".pptx", ".docx"}) | HTML_SUFFIXES | LEGACY_WORD_SUFFIXES
from artmind.audio_convert import AUDIO_SUFFIXES  # noqa: E402  (stdlib-only module; hex runs on call)
from artmind.vault import RELATIVE, vault_ref

SUPPORTED_SUFFIXES = (
    frozenset({".md"})                  # vault-native markdown
    | DOCLING_SUFFIXES                  # document conversion
    | AUDIO_SUFFIXES                    # hex transcription (audio_convert)
    | frozenset(STRUCTURED_EXTENSIONS)  # the structured store
    | STANDALONE_IMAGE_SUFFIXES         # images, described by the image model
)

# Directory names never walked, at any depth. `_Inbox` is a drafting area:
# moving a note OUT of it is what marks the note ready, which needs no
# configuration and no status field (docs/vault.md). `_Topics` holds generated
# topic pages (spec 2026-11-01 §3.5): ingesting them would turn LLM summaries
# into evidence, so a file under it is refused even when named.
NEVER_WALKED = frozenset({"_Inbox", "_Topics"})
NEVER_INGESTED = frozenset({"_Topics"})

# Archives are never ingested. A snapshot is a copy of the graph, so ingesting
# one would be circular; they are also excluded from git for the same reason.
ARCHIVE_SUFFIXES = frozenset({".zip", ".tar", ".gz", ".tgz", ".bz2", ".7z", ".rar"})


def is_supported(path: Path) -> bool:
    """Can artmind ingest this file type at all?"""
    return Path(path).suffix.lower() in SUPPORTED_SUFFIXES


def collect_ingest_files(path: Path) -> list[Path]:
    """Resolve a file-or-directory ingest target to the sorted list of files to ingest.

    A single file ingests as itself, whatever its type -- naming it is an
    explicit request, and the caller reports an unsupported type rather than
    the walk silently dropping it. A directory is walked recursively, skipping
    any file under a dotfile/dot-directory (``.DS_Store``, ``.git/``,
    ``.artmind/``, ``.obsidian/``), any file under a ``_Inbox/`` drafting area
    (see ``NEVER_WALKED``) at any depth, any archive (see ``ARCHIVE_SUFFIXES``),
    and any file whose type artmind cannot ingest (see ``SUPPORTED_SUFFIXES``).
    The ``_Inbox`` exclusion also applies when the walk root itself is
    ``_Inbox`` or sits somewhere inside it -- ``f.relative_to(path).parts``
    alone can never see that, since it strips the root out of the parts it
    yields. ``_Topics/`` is refused even for a named file (``NEVER_INGESTED``).
    """
    if path.is_dir():
        if any(p in NEVER_WALKED for p in path.resolve().parts):
            return []
        return sorted(
            f for f in path.rglob("*")
            if f.is_file()
            and not any(p.startswith(".") for p in f.relative_to(path).parts)
            and not any(p in NEVER_WALKED for p in f.relative_to(path).parts)
            and f.suffix.lower() not in ARCHIVE_SUFFIXES
            and is_supported(f)
        )
    # A named file is an explicit request: return it and let the caller report
    # why it cannot be ingested, rather than silently pretending it was absent.
    if any(p in NEVER_INGESTED for p in path.resolve().parts):
        return []
    return [path]


def _compute_sha256(file_path: Path) -> str:
    h = sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(4096), b""):
            h.update(chunk)
    return h.hexdigest()


# ── kg_chunk_status helpers ────────────────────────────────────────────────────


def _init_chunk_rows(doc_sha256: str, doc_id: str, chunk_count: int) -> None:
    """Insert pending rows for all chunks of a document (INSERT OR IGNORE — won't overwrite)."""
    conn = _get_db()
    try:
        now = datetime.now().isoformat()
        conn.executemany(
            "INSERT OR IGNORE INTO kg_chunk_status"
            " (doc_sha256, doc_id, chunk_seq, entities_status, properties_status,"
            "  relationships_status, updated_at)"
            " VALUES (?, ?, ?, 'pending', 'pending', 'pending', ?)",
            [(doc_sha256, doc_id, seq, now) for seq in range(1, chunk_count + 1)],
        )
        conn.commit()
    finally:
        conn.close()


_CHUNK_STATUS_COLUMNS = (
    "doc_sha256, doc_id, chunk_seq, entities_status, properties_status,"
    " relationships_status, updated_at"
)


def _reset_extraction_cache(chunk_data_dir: Path, doc_sha256: str) -> dict:
    """Set a note's resumable extraction aside so `extract_kg` runs every LLM
    step again. Both caches are keyed by the hash of the (unchanged) file, so without
    this a requested re-extraction would resume as "all steps already ok" and
    re-read the old answers. The embedding sidecar is kept: a vector depends on
    the chunk text, not the schema.

    Moved, not deleted: returns the stash `_restore_extraction_cache` puts back
    when the re-extraction fails, so a failed `--reextract` never costs the
    previous answers (spec 2026-10-18-extraction-loss-guard-design.md §3.1).
    The stash lives under LOGS_DIR -- the staging folder is committed by
    Obsidian Git's timer and must never hold it."""
    conn = _get_db()
    try:
        rows = [tuple(r) for r in conn.execute(
            f"SELECT {_CHUNK_STATUS_COLUMNS} FROM kg_chunk_status WHERE doc_sha256 = ?"
            " ORDER BY chunk_seq",
            (doc_sha256,),
        )]
        conn.execute("DELETE FROM kg_chunk_status WHERE doc_sha256 = ?", (doc_sha256,))
        conn.commit()
    finally:
        conn.close()
    stashed: Path | None = None
    if chunk_data_dir.exists():
        stashed = LOGS_DIR / "reextract-stash" / f"{doc_sha256}-{uuid.uuid4().hex}"
        stashed.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(chunk_data_dir), str(stashed))
    return {"dir": stashed, "rows": rows}


def _restore_extraction_cache(stash: dict | None, chunk_data_dir: Path, doc_sha256: str) -> None:
    """Undo `_reset_extraction_cache` after a re-extraction that must not be
    staged: whatever the failed run wrote is replaced by the stashed cache and
    rows. No-op without a stash (no `--reextract`)."""
    if stash is None:
        return
    shutil.rmtree(chunk_data_dir, ignore_errors=True)
    if stash["dir"] is not None and Path(stash["dir"]).exists():
        chunk_data_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(stash["dir"]), str(chunk_data_dir))
    conn = _get_db()
    try:
        conn.execute("DELETE FROM kg_chunk_status WHERE doc_sha256 = ?", (doc_sha256,))
        conn.executemany(
            f"INSERT INTO kg_chunk_status ({_CHUNK_STATUS_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
            stash["rows"],
        )
        conn.commit()
    finally:
        conn.close()


def _drop_extraction_stash(stash: dict | None) -> None:
    """Delete the set-aside cache once the re-extraction is staged."""
    if stash is not None and stash["dir"] is not None:
        shutil.rmtree(stash["dir"], ignore_errors=True)


def _get_chunk_statuses(doc_sha256: str) -> dict[int, dict]:
    """Return {chunk_seq: {doc_id, entities_status, properties_status, relationships_status}}."""
    conn = _get_db()
    try:
        rows = conn.execute(
            "SELECT chunk_seq, doc_id, entities_status, properties_status, relationships_status"
            " FROM kg_chunk_status WHERE doc_sha256 = ? ORDER BY chunk_seq",
            (doc_sha256,),
        ).fetchall()
        return {
            row[0]: {
                "doc_id": row[1],
                "entities_status": row[2],
                "properties_status": row[3],
                "relationships_status": row[4],
            }
            for row in rows
        }
    finally:
        conn.close()


def _incomplete_chunks(statuses: dict[int, dict]) -> list[int]:
    """Chunk numbers with a step still `failed` -- or still `pending` once a
    pass has run over them, which only a crash between the LLM call and the
    chunk JSON can leave (and which used to be merged as if done)."""
    return sorted(
        seq for seq, s in statuses.items()
        if {"failed", "pending"} & {s["entities_status"], s["properties_status"], s["relationships_status"]}
    )


def _update_chunk_step(doc_sha256: str, chunk_seq: int, step: str, status: str) -> None:
    """Update one step's status for a chunk (step: 'entities'|'properties'|'relationships')."""
    conn = _get_db()
    try:
        conn.execute(
            f"UPDATE kg_chunk_status SET {step}_status = ?, updated_at = ?"
            " WHERE doc_sha256 = ? AND chunk_seq = ?",
            (status, datetime.now().isoformat(), doc_sha256, chunk_seq),
        )
        conn.commit()
    finally:
        conn.close()


#: A binary conversion's record of its source, next to its chunks (see
#: `_ingest_binary_derived`); what `_build_file_result_from_db` reads back.
CONVERSION_SIDECAR = "conversion.json"
_CONVERSION_KEYS = ("source_sha256", "source_type", "source_path")
_MOVED_SOURCE_FIELDS = {"_source_sha256": "source_sha256", "_source_type": "source_type", "_source_path": "source_path"}


def _write_sidecar(chunks_dir: Path, record: dict) -> None:
    """Write `chunks_dir/conversion.json` atomically: a temp file beside it,
    then one rename. The file is the only record of which source a keyed name
    belongs to (`_converted_owner`), so a run killed mid-write must leave the
    previous file whole, not a truncated one. The temp file is gone after
    success and after failure."""
    chunks_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".conversion-", suffix=".tmp", dir=chunks_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(record, indent=2, ensure_ascii=False))
        os.replace(tmp, chunks_dir / CONVERSION_SIDECAR)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _is_derived_markdown(path: Path) -> bool:
    """A conversion artmind owns (`MARKDOWNS_DIR`), not a note a human wrote:
    its source is the binary it was converted from, never itself."""
    try:
        return Path(path).resolve().is_relative_to(Path(MARKDOWNS_DIR).resolve())
    except OSError:
        return False


class AmbiguousDocumentName(ValueError):
    """A document name that fits several registered documents: a prefix of
    several keyed names, or the exact file name of notes in different
    folders. `candidates` are the registered file names (prefix) or the
    canonical vault-relative paths (exact name); a path given as the name
    selects one of them."""

    def __init__(self, name: str, candidates: list[str]):
        self.name, self.candidates = name, candidates
        shown = ", ".join(candidates[:10]) + (f", ... ({len(candidates) - 10} more)" if len(candidates) > 10 else "")
        super().__init__(f"'{name}' matches {len(candidates)} documents; give the full name or path: {shown}")


def _build_file_result_from_db(document_name: str, domain: str | None) -> dict | None:
    """Reconstruct file_result from the registry for CLI retry commands.

    Phase 5 dropped the registry's `filename` column (docs/redesign-phase-
    plan.md, "E") -- it was never anything but `Path(path).name`. Matched in
    Python rather than SQL (no portable basename function in plain sqlite3),
    against every row in the domain -- registries are small enough that this
    doesn't matter.

    `domain=None` scans every domain instead of filtering to one. A manifest-
    driven batch (`ingest async` over a directory, docs/vault.md) resolves
    each file's domain individually from vault.yaml; the *job's own* stored
    domain is only ever a fallback for files nothing maps, which for a fully-
    mapped batch means it names no real domain any file actually landed
    under. A caller that only has the job's domain in hand (job-chunks, the
    admin console's per-file progress view) must not filter on it -- doing so
    made every file in a mapped batch "not found" (regardless of the fix,
    same-named documents genuinely living in two domains remain ambiguous
    either way; this is a progress-inspection lookup, not a write path).
    """
    conn = _get_db()
    try:
        if domain is None:
            rows = conn.execute(
                "SELECT path, content_sha256, artmind_id, domain FROM documents"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT path, content_sha256, artmind_id, domain FROM documents WHERE domain = ?",
                (domain,),
            ).fetchall()
    finally:
        conn.close()
    target = document_name.upper()
    # The registry's own path (vault-relative for a note): what an
    # ambiguity message lists, so it is also what settles one.
    matches = [r for r in rows if r[0] == document_name]
    if not matches:
        matches = [r for r in rows if Path(r[0]).name.upper() == target]
        # Two notes with one file name in different folders: a question too.
        paths_named = sorted({r[0] for r in matches})
        if len(paths_named) > 1:
            raise AmbiguousDocumentName(document_name, paths_named)
    if not matches:
        # Prefix match (user may omit extension)
        matches = [r for r in rows if Path(r[0]).name.upper().startswith(target)]
        # Keyed documents share a stem (`Summary~<hex>.md`): a prefix that
        # fits several is a question, not a coin toss.
        names = sorted({Path(r[0]).name for r in matches})
        if len(names) > 1:
            raise AmbiguousDocumentName(document_name, names)
    if not matches:
        return None
    registered_path_str, doc_sha256, artmind_id, row_domain = matches[0]
    # `canonical_path()` (document_identity.py) stores a *vault-relative*
    # string for anything inside the configured vault -- true of every
    # vault-native document, by definition of `_is_vault_native_markdown`.
    # Every other producer of `file_result["registered_path"]` in this module
    # (`_ingest_vault_native`, `_ingest_binary_derived`) hands back an
    # already-absolute path; resolve here too so this is the same shape,
    # not a value that only happens to work when cwd is the vault root.
    try:
        registered_path = resolve_canonical_path(registered_path_str)
    except ValueError:
        registered_path = Path(registered_path_str)
    chunks_dir = _chunks_dir(_chunks_key(row_domain, registered_path, artmind_id or ""))
    chunk_count = len(sorted(chunks_dir.glob("chunk_*.md"))) if chunks_dir.exists() else 0
    result = {
        "status": "ok",
        "filename": registered_path.name,
        # The extraction key, not the registry's: every ingest path keys
        # `extract_kg`'s chunk cache and `kg_chunk_status` rows by the hash of
        # the registered FILE, while the registry stores the body-only
        # `content_sha256` for a note or conversion. Handing that to
        # `extract_kg` missed the cache and re-ran every LLM step.
        "sha256": _compute_sha256(registered_path) if registered_path.is_file() else doc_sha256,
        "registered_path": str(registered_path),
        "domain": domain,
        "chunks_dir": str(chunks_dir),
        "chunk_count": chunk_count,
    }
    if artmind_id:
        result["artmind_id"] = artmind_id
        # extract_kg (ingest.py) branches on "artmind_id" in file_result to
        # treat this as a vault-native markdown doc and reads file_result["version"]
        # unconditionally -- unlike _ingest_vault_native, this retry path never ran
        # decide_version(), so the registry alone can't supply it (the `documents`
        # table has no version column, docs/redesign-phase-plan.md "E"). Decide it
        # again, against the same baseline ingest used (the staging folder's
        # document.json, legacy frontmatter as a fallback -- spec 2026-09-26 R6):
        # a failed extraction recorded nothing, so the retry lands on the version
        # the failed run chose. Falls back to 1 the same way the binary no_op path
        # does if the markdown is missing or unreadable.
        version = 1
        try:
            meta, body = _parse_md_frontmatter(registered_path.read_text(encoding="utf-8"))
            found = _locate_staged(
                artmind_id, [registered_path.stem], [meta.get("_domain"), domain], search=True,
            )
            staged = found[1] if found else {}
            if found:
                result["baseline_folder"] = str(found[0])
            from artmind.note_view import note_view

            view = note_view(body, registered_path, meta.get("_domain") or domain)
            decision = decide_version(body, ingest_baseline(staged, meta), view.content_sha256)
            version = decision.version
            if _is_vault_native_markdown(registered_path):
                result["sha256"] = _note_extraction_sha(registered_path, view, view.extraction_body())
            # Which source this is a version of. A note's is itself, where it
            # is now. A conversion's is its binary -- never the derived
            # markdown the registry points at: what its own conversion
            # recorded (a failed extraction staged nothing), else what was
            # last staged, else a pre-R6 frontmatter's. Unknown stays
            # unknown: no source_sha256 is not "md".
            if _is_derived_markdown(registered_path):
                sidecar = {}
                try:
                    sidecar = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                legacy = {new: meta.get(old) for old, new in _MOVED_SOURCE_FIELDS.items()}
                provenance = {}
                for key in _CONVERSION_KEYS:
                    value = sidecar.get(key) or staged.get(key) or legacy.get(key)
                    if value:
                        provenance[key] = value
            elif _is_vault_native_markdown(registered_path):
                provenance = {"source_path": canonical_path(registered_path), "source_type": "md"}
            else:
                provenance = {k: staged[k] for k in _CONVERSION_KEYS if staged.get(k)}
            provenance.update(
                content_sha256=decision.content_sha256,
                source_commit=_vault_current_commit(),
                ingested_at=datetime.now(_datetime.timezone.utc).isoformat(),
            )
            result["provenance"] = provenance
        except Exception as e:
            logger.warning(
                "Could not decide the version of {}: {} (defaulting to 1)",
                registered_path, e,
            )
        result["version"] = version
    return result


def _find_staged(
    domain: str | None, stems: list[str], artmind_id: str | None, *, search: bool = False
) -> tuple[Path, dict] | None:
    """`(folder, document.json)` of `artmind_id`'s staging folder in `domain`,
    or None.

    Looked up at `kg/<domain>/<stem>/` for each of `stems` (where extraction
    wrote it: the note's name now, and before a move), then, with `search`,
    across every folder in the domain (an id-matched scan: it reads every
    `document.json` there). A folder whose `document.json` names another id
    is never taken."""
    if not domain or not artmind_id:
        return None
    domain_dir = KG_DIR / domain
    candidates = [domain_dir / stem / "document.json" for stem in dict.fromkeys(stems)]
    if search and domain_dir.is_dir():
        candidates += [
            p for p in sorted(domain_dir.glob("*/document.json"))
            if p not in candidates and not p.parent.name.endswith((".artmind-tmp", ".artmind-old"))
        ]
    for path in candidates:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(document, dict) and document.get("id") == artmind_id:
            return path.parent, document
    return None


def staged_document(
    domain: str | None, stems: list[str], artmind_id: str | None, *, search: bool = False
) -> dict | None:
    """`artmind_id`'s staging `document.json` in `domain`, or None -- the
    versioning baseline since spec 2026-09-26 R6 (what the last successful
    extraction recorded; `document_identity.ingest_baseline`). See
    `_find_staged` for where it is looked for."""
    found = _find_staged(domain, stems, artmind_id, search=search)
    return found[1] if found else None


def _locate_staged(
    artmind_id: str, stems: list[str], domains: list[str | None], *, search: bool = False
) -> tuple[Path, dict] | None:
    """Where `artmind_id`'s staging folder actually lives, wherever the note
    or its folder has since gone.

    The cheap direct lookup first (`kg/<domain>/<stem>/`, for each of `stems`
    and each of `domains`); only on a MISS an id-matched scan of every folder
    in those domains, plus the domain the registry still has for the id (a
    hand-edited `_domain` leaves the note naming only the new one). A
    `git mv` is `metadata_only`, so its folder keeps the OLD name and the
    next ingest -- verdict `reingest`, no prior path to name it -- would
    otherwise find nothing and reset the note to version 1. A note that was
    never extracted also misses and pays for one scan per ingest. The caller
    never asks for a `new` note: no baseline can exist for a fresh id.

    Deviates from the plan's Decision 10 (scan only for `adopt`/`heal`) by
    scanning on any miss; `search=True` scans from the start."""
    domains = list(dict.fromkeys(d for d in domains if d))
    for scan in dict.fromkeys((search, True)):
        if scan:
            row = _registry_row_by_artmind_id(artmind_id)
            domains = list(dict.fromkeys([*domains, *([row["domain"]] if row and row.get("domain") else [])]))
        for domain in domains:
            found = _find_staged(domain, stems, artmind_id, search=scan)
            if found:
                return found
    return None


def _read_staged_document(folder: Path | str | None, artmind_id: str) -> dict | None:
    """`folder`'s `document.json` if it exists and names `artmind_id`."""
    if not folder:
        return None
    try:
        document = json.loads((Path(folder) / "document.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) and document.get("id") == artmind_id else None


def _repoint_staged_document(folder: Path, document: dict, source: Path) -> None:
    """After a `git mv` (a `metadata_only` ingest: nothing is re-extracted),
    point the staged `document.json` at the note's new place -- only
    `source_path`, `path` and `name`, in one atomic write. That changes the
    folder's staging fingerprint, which is right: the next `vault sync`
    replays it and the `:Document` follows the note.

    The folder itself keeps its OLD name (`kg/<domain>/<old stem>/`): renaming
    it is a second step this does not take, so `write-to-graph <name>` still
    misses it until a content change re-extracts under the new name (which
    then removes the old folder, `extract_kg`); `_locate_staged` finds it by
    id in the meantime. Never fatal: a note that moved is not worth a failed
    ingest."""
    patch = {"source_path": canonical_path(source), "path": canonical_path(source), "name": source.name}
    if all(document.get(k) == v for k, v in patch.items()):
        return
    try:
        write_staging(folder, {"document.json": {**document, **patch}})
    except OSError as e:
        logger.warning("Could not repoint {} at {}: {}", folder, source.name, e)


def _remove_superseded_staging(baseline_folder: Path | str | None, doc_kg_dir: Path, artmind_id: str) -> None:
    """Remove the staging folder the baseline came from when this extraction
    wrote the same document elsewhere -- a note that moved (`git mv`) or
    changed domain before its content changed. Left in place, two folders
    would carry one `id` and a rebuild from staging would replay the stale
    one over the new (`vault sync` tolerates the removal: a folder that only
    changed name is not retracted while another still carries its id in the
    same domain, a folder gone from the old domain is).

    The new folder is fully written first (`write_staging`), so a crash
    between the two steps leaves both, never neither. Only ever a folder under
    `KG_DIR` whose `document.json` names this id."""
    if not baseline_folder:
        return
    old = Path(baseline_folder)
    try:
        if old.resolve() == Path(doc_kg_dir).resolve() or not old.resolve().is_relative_to(Path(KG_DIR).resolve()):
            return
    except OSError:
        return
    if _read_staged_document(old, artmind_id) is None:
        return
    shutil.rmtree(old, ignore_errors=True)
    logger.info("Removed the superseded staging folder {} (now {})", old, doc_kg_dir)


def _stamp_note(source: Path, artmind_id: str, domain: str) -> None:
    """Write the note's identity (`_artmind_id`, `_domain`) into its
    frontmatter, changing no other byte (`artmind.frontmatter`) -- the only
    write artmind makes to a human note (spec 2026-09-26 R6). The temp file
    goes to the vault's `.artmind/data/`, which `.gitignore` covers."""
    from artmind import frontmatter

    raw = frontmatter.read_note(source)
    new = frontmatter.set_fields(raw, {"_artmind_id": artmind_id, "_domain": domain})
    if new == raw:
        return
    from artmind.vault import note_scratch_dir

    frontmatter.write_note(source, new, scratch_dir=note_scratch_dir(ARTMIND_VAULT_DIR))


def _canonical_key(source: Path, domain: str) -> str:
    """The stable identity key for a document, feeding ``_logical_id``.

    Prefer the source path *relative to the configured Vault root*
    (``ARTMIND_VAULT_DIR``) so a file keeps one identity across edits and
    re-ingest regardless of where a working copy sits. Fall back to the
    casefolded basename when no vault is configured or the file lives outside
    it — stable enough for ad-hoc single-file ingests. Case-folded so a rename
    that only changes case is still the same document on case-insensitive
    filesystems.
    """
    try:
        resolved = source.resolve()
    except Exception:
        resolved = source
    if ARTMIND_VAULT_DIR is not None:
        try:
            return resolved.relative_to(ARTMIND_VAULT_DIR).as_posix().casefold()
        except ValueError:
            pass
    return resolved.name.casefold()


def _logical_id(domain: str, canonical_key: str) -> str:
    """Deterministic, path-based document identity.

    ``sha1(domain \\x00 canonical_key)``. Unlike the physical ``Document.id``
    (a random uuid reused across versions), this is reproducible from the file's
    location, so re-ingesting an edited file resolves to the *same* document
    instead of minting a duplicate. Pure — same inputs always yield the same id.
    """
    return sha1(f"{domain}\x00{canonical_key}".encode("utf-8")).hexdigest()


def _resolve_doc_identity(
    domain: str, logical_id: str, resumed_doc_id: str | None = None
) -> tuple[str, int]:
    """Resolve the physical ``doc_id`` + ``version`` for a logical document.

    A document already in the graph (matched by ``logical_id`` + ``domain``)
    keeps its physical id and bumps ``version`` — this is how idempotent
    re-ingest (A1d) recognises an edited file as the same node. Otherwise mint a
    fresh identity at version 1, preferring a ``resumed_doc_id`` handed in from a
    prior partial extraction (chunk-status rows) so a resumed run keeps its id.
    A lookup failure (Neo4j unreachable) degrades to a fresh identity rather than
    aborting the extraction.
    """
    from artmind.graph_query import neo4j_session

    rec = None
    try:
        with neo4j_session() as session:
            rec = session.run(
                "MATCH (d:Document {logical_id: $lid, _domain: $domain}) "
                "RETURN d.id AS id, d.version AS version "
                "ORDER BY coalesce(d.version, 1) DESC LIMIT 1",
                lid=logical_id,
                domain=domain,
            ).single()
    except Exception as e:
        logger.warning("logical_id lookup failed ({}); minting fresh identity", e)
        rec = None

    if rec and rec.get("id"):
        return rec["id"], int(rec.get("version") or 1) + 1
    return (resumed_doc_id or uuid.uuid4().hex), 1


def _register_document(
    domain: str,
    file_path: Path,
    artmind_id: str | None = None,
    *,
    content_sha256: str | None = None,
) -> str:
    """Record a document in the path <-> id cache; return the resolved path.

    Phase 2 (docs/document-identity.md): the registry is bookkeeping, not
    identity. For a plain binary/tabular source (``artmind_id=None``) real
    identity continuity still runs entirely through Neo4j's `logical_id`
    lookup (`_resolve_doc_identity`) — this row exists only so `retry-job`
    has something to look up by path. For a vault-native source, or a
    binary's converted markdown (`_ingest_binary_derived`, which registers
    the converted markdown at `MARKDOWNS_DIR / f"{stem}.md"`, not the
    original binary), ``artmind_id`` is the real identity and this row *is*
    the path <-> id cache the resolution table reads.

    ``content_sha256``, when given, is the caller's already-computed
    body-only hash (`decide_version`'s `_content_sha256`, for both a
    vault-native document and a binary's converted markdown) — the registry
    stores exactly that number, not a second, disagreeing one. Omitted (a
    plain binary/tabular source with no separable body), this falls back to
    a whole-file hash.

    No duplicate guard: re-ingesting a known identity is always a replace
    now (`--replace`/`--force` are gone), and a copied template with an
    unedited body is a legitimate new document, not an error.
    """
    resolved_content_sha256 = content_sha256 if content_sha256 is not None else _compute_sha256(file_path)
    # `canonical_path`, not a raw `.resolve()` -- this MUST match exactly what
    # `resolve_identity`'s registry lookups key on (vault-relative when the
    # file is vault-native), or a `move`/`refuse` decision compares apples to
    # oranges (an absolute path stored here against a vault-relative path
    # looked up there) and every re-ingest of a known identity misreads as a
    # brand-new file at a colliding id.
    resolved_path = canonical_path(file_path)
    now = datetime.now().isoformat()
    conn = _get_db()
    try:
        if artmind_id is not None:
            conn.execute(
                """
                INSERT INTO documents (artmind_id, domain, path, content_sha256, last_ingested_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(artmind_id) DO UPDATE SET
                    domain = excluded.domain,
                    path = excluded.path,
                    content_sha256 = excluded.content_sha256,
                    last_ingested_at = excluded.last_ingested_at
                """,
                (artmind_id, domain, resolved_path, resolved_content_sha256, now),
            )
        else:
            # No `artmind_id` to `ON CONFLICT` against (a path-only row is a
            # plain binary original or a csv/xlsx — there's no UNIQUE(path)
            # either, since a vault-native path and a data-dir original path
            # live in disjoint namespaces and could otherwise collide under
            # one constraint). Delete-then-insert keeps re-ingesting an
            # unchanged file from accumulating a fresh duplicate row on every
            # run.
            #
            # Deliberately NOT scoped by `domain`: a path is already a
            # natural unique key (one file, one row) independent of which
            # domain it's currently tagged with — re-registering it under a
            # *different* domain (a re-home) must update that same row, not
            # leave a stale duplicate behind under the old domain.
            conn.execute(
                "DELETE FROM documents WHERE artmind_id IS NULL AND path = ?",
                (resolved_path,),
            )
            conn.execute(
                "INSERT INTO documents (artmind_id, domain, path, content_sha256, last_ingested_at)"
                " VALUES (NULL, ?, ?, ?, ?)",
                (domain, resolved_path, resolved_content_sha256, now),
            )
        conn.commit()
        return resolved_path
    finally:
        conn.close()


# ── ingest helpers ─────────────────────────────────────────────────────────────

_DESCRIBE_PROMPTS = [
    "If the picture is a logo or an icon, just reply logo or icon. "
    "If the picture is a table, reproduce it as a GitHub-flavored markdown table, "
    "preserving every row and column exactly as shown — do not summarize or paraphrase "
    "any values. Otherwise, describe what's in the picture ensuring all the words detected "
    "in the picture are included in your description",
    "Describe this image in detail. Include any visible text. If it contains a table, "
    "reproduce it as a markdown table preserving all rows and columns exactly.",
]


def _describe_image(image: Path, model: str) -> str | None:
    env = load_env()
    timeout = image_timeout(env)
    logger.debug(
        "Describing image: {} (model={}, timeout={}s)", image.name, model, timeout
    )
    t0 = time.monotonic()
    for attempt, prompt in enumerate(_DESCRIBE_PROMPTS, start=1):
        logger.debug(
            "LLM PROMPT (image description, attempt {}):\n{}\nImage: {}",
            attempt,
            prompt,
            image.name,
        )
        try:
            description = describe_image(image, model, prompt, timeout, env)
            log_llm_call("chat", model, f"[IMAGE: {image.name}]\n{prompt}", description)
            logger.debug(
                "LLM RESPONSE (image description, attempt {}):\n{}",
                attempt,
                description,
            )
            if description:
                elapsed = time.monotonic() - t0
                logger.info(
                    "Image described in {:.1f}s (attempt {}): {} → {!r:.80}",
                    elapsed,
                    attempt,
                    image.name,
                    description,
                )
                return description
            logger.warning(
                "Empty response for {} on attempt {}, retrying...", image.name, attempt
            )
        except Exception as e:
            elapsed = time.monotonic() - t0
            logger.error(
                "Image description failed for {} in {:.1f}s (attempt {}): {}",
                image.name,
                elapsed,
                attempt,
                e,
            )
            return None
    elapsed = time.monotonic() - t0
    logger.error(
        "Image description empty after {} attempts in {:.1f}s: {}",
        len(_DESCRIBE_PROMPTS),
        elapsed,
        image.name,
    )
    return None


def _image_workers(env: dict, image_count: int) -> int:
    """Image-model calls in flight at once: ARTMIND_IMAGE_WORKERS (default 1,
    the sequential behaviour), never more than there are images."""
    raw = env.get("ARTMIND_IMAGE_WORKERS")
    workers = 1
    if raw is not None and str(raw).strip():
        try:
            workers = int(raw)
        except ValueError:
            logger.warning("Invalid ARTMIND_IMAGE_WORKERS={!r}; using 1", raw)
    return max(1, min(workers, image_count)) if image_count > 0 else 1


def _describe_images(
    images: list[Path], image_model: str, *, reuse_stored: bool = False,
) -> dict[Path, str | None]:
    """The description of each image, `None` where none could be produced.

    A stored `<image>_desc.md` is used instead of a model call when
    `reuse_stored` is set. The calls that remain run up to
    ARTMIND_IMAGE_WORKERS at a time. Each one only reads its own image and
    writes its own `_desc.md`; the caller puts the descriptions into the
    markdown afterwards, in image order, so the result does not depend on
    which call finishes first.
    """
    total = len(images)
    results: dict[Path, str | None] = {}
    pending: list[tuple[int, Path]] = []
    for idx, image in enumerate(images, start=1):
        desc_file = image.with_name(image.name + "_desc.md")
        if reuse_stored and desc_file.exists():
            stored = desc_file.read_text(encoding="utf-8")
            if stored.strip():
                logger.info("Image [{}/{}]: {}", idx, total, image.name)
                logger.debug("Reusing the stored description of {}", image.name)
                results[image] = stored
                continue
        pending.append((idx, image))

    def describe_one(idx: int, image: Path) -> str | None:
        logger.info("Image [{}/{}]: {}", idx, total, image.name)
        try:
            from artmind import image_descriptions

            description = image_descriptions.describe(image, image_model)
            if description:
                image.with_name(image.name + "_desc.md").write_text(description, encoding="utf-8")
            return description
        except Exception as exc:
            logger.error("Image description failed for {}: {}", image.name, exc)
            return None

    workers = _image_workers(load_env(), len(pending))
    if workers > 1:
        logger.info("Describing {} image(s) with {} workers", len(pending), workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {image: pool.submit(describe_one, idx, image) for idx, image in pending}
        for image, future in futures.items():
            results[image] = future.result()
    else:
        for idx, image in pending:
            results[image] = describe_one(idx, image)
    return results


#: docling's whole-page renders (`page_000001_<hash>.png`), written whenever the
#: JSON is exported in referenced mode. The body never links them, so a
#: description of one was made and thrown away: one wasted image call per pdf
#: page. Page repair renders its own pages (`page_repair.render_page`).
_PAGE_RENDER = re.compile(r"^page_\d+_[0-9a-f]+\.")


def _describable_artifacts(artifacts_dir: Path) -> list[Path]:
    """The images docling exported that the body can link: picture crops and
    embedded images, never page renders."""
    images = sorted(
        f for f in artifacts_dir.iterdir()
        if f.suffix.lower() in IMAGE_EXTENSIONS and not _PAGE_RENDER.match(f.name)
    )
    return images


def _replace_image_ref(md_content: str, image_name: str, description: str) -> str:
    pattern = re.compile(r"!\[[^\]]*\]\([^)]*" + re.escape(image_name) + r"[^)]*\)")
    return pattern.sub(lambda _: description, md_content)


def _is_inside_vault(source: Path, vault_dir: "Path | None") -> bool:
    """Does `source` already live in the vault? Decides whether artmind needs
    to keep its own copy (docs/vault.md, "Where a document lands") — a
    vault-resident source is never copied, since the vault copy IS the source
    and git already versions it.
    """
    if vault_dir is None:
        return False
    try:
        Path(source).resolve().relative_to(Path(vault_dir).resolve())
    except (OSError, ValueError):
        return False
    return True


def _is_vault_native_markdown(source: Path) -> bool:
    """A vault-native markdown source: authored in the vault, identified by
    frontmatter, never copied (Q96 — docs/stores-and-repos.md)."""
    return source.suffix.lower() == ".md" and _is_inside_vault(source, ARTMIND_VAULT_DIR)


def _is_binary_source(source: Path) -> bool:
    """A true binary source (pdf/pptx/docx, ...) with a vault configured —
    routed to `_ingest_binary_derived`, which converts it and commits the
    result into `.artmind/` (docs/vault.md, "The ownership rule"). An ad-hoc
    `.md` outside the vault is already markdown, not something to convert, so
    it stays on the pre-Phase-2 path-keyed flow (`_ingest_binary_or_adhoc`).
    Without a vault configured there's no `.artmind/` to commit a conversion
    into either, so binaries fall back to that same pre-Phase-2 flow in that
    case too.
    """
    return source.suffix.lower() != ".md" and ARTMIND_VAULT_DIR is not None


def external_copy_path(source: Path, vault_dir: Path) -> Path:
    """Where a source from outside the vault is copied to.

    Identity is the SOURCE PATH, not the filename: two different decks both
    called `deck.pptx` are different documents, and same-path-changed-bytes is
    a new version of one. Name-based identity is exactly the problem
    `_artmind_id` was introduced to solve (docs/document-identity.md) and must
    not creep back in here.

    The path is hashed rather than mirrored so the destination is short, stable
    and free of the source's directory structure — which may be absolute,
    machine-specific, or contain characters the vault should not inherit.

    Truncated to 12 hex chars (48 bits): a vault's external-source count is
    realistically in the hundreds to low thousands, not billions, and at that
    scale a 2**48-bucket space keeps collision odds negligible — nowhere near
    the full 256-bit digest a security context would need.
    """
    digest = sha256(str(Path(source).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(vault_dir) / "_external_docs" / digest / Path(source).name


def ingest_file(
    source: Path,
    image_model: str,
    domain: str | None = "general",
    job_id: str | None = None,
    chunk_size: int = 6000,
    *,
    set_domain: str | None = None,
    fork: bool = False,
    adopt: bool = False,
    reextract: bool = False,
    reprepare: bool = False,
):
    """Ingest one file. Dispatches on source type (docs/document-identity.md):

    - vault-native markdown: identity is `_artmind_id`, resolved via the
      six-row resolution table; no copy into originals/markdowns.
    - everything else (binary, or an ad-hoc .md outside the vault): the
      pre-Phase-2 path-keyed flow, unchanged except `--force`/`--replace`
      are gone — re-ingesting a known identity is now always a replace, and
      a copied template with an unedited body is a legitimate new document
      rather than something to guard against.

    `reextract` re-runs the LLM extraction of a note whose body is unchanged,
    under the schema as it stands now: the note takes the `content` tier
    instead of the `metadata_only` fast path (see `NotePlan.tier`). A
    converted binary (pdf, docx, pptx, ...) does the same instead of the
    `no_op` of an unchanged source: it reads the markdown already stored,
    without converting the source again (`_ingest_binary_derived`). Ad-hoc
    files ignore it.

    `reprepare` (`artmind ingest preprocess`, spec 2026-12-05 §8.2) runs a converted binary's
    preprocess recipe again over its kept raw text, without converting; other files ignore it.
    """
    if source.suffix.lower() == ".md" and (refused := _note_output_guard(source)) is not None:
        return refused
    if _is_vault_native_markdown(source):
        return _ingest_vault_native(
            source, domain=domain, job_id=job_id, chunk_size=chunk_size,
            set_domain=set_domain, fork=fork, adopt=adopt, reextract=reextract,
        )
    if _is_binary_source(source):
        # `reprepare` only when asked: the ordinary call is unchanged.
        return _ingest_binary_derived(
            source, image_model, domain or "general", job_id, chunk_size,
            set_domain=set_domain, reextract=reextract, **({"reprepare": True} if reprepare else {}),
        )
    if reextract:
        logger.warning(
            "--reextract applies to vault notes and converted documents (pdf, docx, pptx, ...) only;"
            " {} is ingested as usual", source.name,
        )
    return _ingest_binary_or_adhoc(source, image_model, domain or "general", job_id, chunk_size)


def _note_output_guard(source: Path) -> dict | None:
    """Path 3 (spec 2026-12-05 §13.6) on a markdown file: a regenerated candidate in `_Inbox/`
    is never ingested, even when named (a skipped result); a note whose candidate the user has
    deleted loses its `_regenerated` pointer (frontmatter only). None: ingest as usual."""
    from artmind.preprocess import note_output

    try:
        meta, _, _ = note_output.split_note(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if note_output.is_candidate(meta):
        reason = (f"{source.name} is a regenerated candidate for {meta.get(note_output.REGENERATED_FOR_KEY)}; "
                  "merge it into that note and delete it -- it is never ingested")
        logger.info(reason)
        return {"filename": source.name, "status": "skipped", "error": reason}
    if note_output.REGENERATED_KEY in meta and ARTMIND_VAULT_DIR is not None:
        try:
            note_output.clear_stale_pointer(Path(ARTMIND_VAULT_DIR), source)
        except Exception as e:  # a pointer left in place costs nothing
            logger.warning("{}: could not clear its _regenerated pointer: {}", source.name, e)
    return None


class NotePlanError(ValueError):
    """A vault-native note that cannot be ingested as it stands: its
    `_domain` (or `--setDomain`) is not a plain folder name, or it has no
    domain at all. The message is the one `ingest` reports for the file."""


@dataclass(frozen=True)
class NotePlan:
    """What ingesting a vault-native note would do, decided without writing
    anything. `_ingest_vault_native` acts on it; `ingest pending` (spec
    2026-09-30 §6 X2) only reports it -- one decision, so the two can never
    disagree about whether a note has changed.

    `existing_meta`/`body` are the note as the ingest hashes it: after the
    identity stamp when one is due (`stamp`), exactly as `_stamp_note` would
    leave it."""

    existing_meta: dict
    body: str
    prior_domain: str | None
    effective_domain: str
    domain_changed: bool
    resolution: Resolution
    stamp: bool
    staged_folder: Path | None
    staged: dict | None
    baseline: dict
    version: VersionDecision
    reextract: bool = False
    view: "object | None" = None  # note_view.NoteView of `body`
    images_retry: bool = False  # the last extraction left images undescribed (`images_failed`)

    @property
    def tier(self) -> str:
        """`content` (extract) or `metadata_only` (nothing to extract). A
        `_domain` change is always `content`: the note moves to another
        schema's extraction. So is a requested re-extraction (`reextract`):
        the body is unchanged but the schema it is read under may not be.
        Neither bumps the version -- `version` is still `decide_version`'s,
        which only counts a changed body."""
        return "content" if self.domain_changed or self.reextract or self.images_retry else self.version.tier

    @property
    def is_new(self) -> bool:
        """No ingest of this note ever left a baseline -- no staged
        extraction and no legacy frontmatter hash or version."""
        return not self.baseline.get("_content_sha256") and not self.baseline.get("_version")


def _stamped_view(source: Path, artmind_id: str, domain: str) -> tuple[dict, str]:
    """The note's `(frontmatter, body)` as `_stamp_note` would leave it and
    `source.read_text()` would read it back -- computed, not written.
    `read_text` decodes with universal newlines, hence the two replaces.
    Raises `FrontmatterEditError` for a note that cannot be stamped."""
    from artmind import frontmatter

    text = frontmatter.set_fields(
        frontmatter.read_note(source), {"_artmind_id": artmind_id, "_domain": domain}
    )
    return _parse_md_frontmatter(text.replace("\r\n", "\n").replace("\r", "\n"))


def plan_vault_native(
    source: Path,
    *,
    domain: str | None,
    set_domain: str | None = None,
    fork: bool = False,
    adopt: bool = False,
    reextract: bool = False,
) -> NotePlan:
    """Decide, reading only, what ingesting `source` would do. `reextract`
    makes a note whose body is unchanged take the `content` tier anyway.

    Raises `NotePlanError` for a bad or missing domain, whatever
    `resolve_identity` raises (`IdentityConflict`, most likely), and
    `FrontmatterEditError` when the identity stamp could not be written."""
    raw_text = source.read_text(encoding="utf-8")
    existing_meta, body = _parse_md_frontmatter(raw_text)

    prior_domain = existing_meta.get("_domain")
    effective_domain = set_domain or prior_domain or domain
    # `_domain` (and --setDomain) becomes `kg/<domain>/`: one plain folder name.
    for label, value in (("_domain in frontmatter", prior_domain), ("--setDomain", set_domain)):
        if value is not None and not is_plain_folder_name(value):
            raise NotePlanError(
                f"{source}: {label} {value!r} is not a plain folder name "
                "(no '/', '\\', '..', leading '.', and not empty)"
            )
    if not effective_domain:
        raise NotePlanError(f"{source}: no '_domain' in frontmatter and no --domain given")
    domain_changed = prior_domain is not None and prior_domain != effective_domain

    resolution = resolve_identity(source, existing_meta.get("_artmind_id"), fork=fork, adopt=adopt)

    # The note is written only to stamp its identity -- first ingest, heal,
    # fork, or a genuine `_domain` change (spec 2026-09-26 R6). The body
    # hashed below is the body as it will stand after that stamp.
    stamp = needs_stamp(existing_meta, resolution.artmind_id, effective_domain)
    if stamp:
        existing_meta, body = _stamped_view(source, resolution.artmind_id, effective_domain)

    # The baseline is what the last successful extraction staged
    # (document.json), with a pre-R6 note's own frontmatter as the fallback.
    # A domain change looks in the old domain's folder too; a folder that is
    # nowhere near where the note now points (a `git mv` left it under the
    # old name, a hand-edited `_domain`) is found by `_locate_staged`'s
    # fallback scan, so the version carries on.
    staged = None
    staged_folder = None
    if resolution.verdict != "new":
        stems = [source.stem, document_key(canonical_path(source))] + (
            [Path(resolution.prior_path).stem, document_key(resolution.prior_path)] if resolution.prior_path else []
        )
        found = _locate_staged(
            resolution.artmind_id, stems, [effective_domain, prior_domain],
            search=resolution.verdict in ("adopt", "heal"),
        )
        if found:
            staged_folder, staged = found
    baseline = ingest_baseline(staged, existing_meta)
    from artmind.note_view import note_view

    view = note_view(body, source, effective_domain)
    return NotePlan(
        existing_meta=existing_meta,
        body=body,
        prior_domain=prior_domain,
        effective_domain=effective_domain,
        domain_changed=domain_changed,
        resolution=resolution,
        stamp=stamp,
        staged_folder=staged_folder,
        staged=staged,
        baseline=baseline,
        version=decide_version(body, baseline, view.content_sha256),
        reextract=reextract,
        view=view,
        images_retry=bool((staged or {}).get("images_failed")) and view.model is not None,
    )


def _ingest_vault_native(
    source: Path,
    *,
    domain: str | None,
    job_id: str | None,
    chunk_size: int,
    set_domain: str | None,
    fork: bool,
    adopt: bool,
    reextract: bool = False,
) -> dict:
    from artmind.frontmatter import FrontmatterEditError

    file_result = {"filename": source.name, "status": "failed"}
    t_file_start = time.monotonic()

    try:
        plan = plan_vault_native(
            source, domain=domain, set_domain=set_domain, fork=fork, adopt=adopt,
            reextract=reextract,
        )
    except NotePlanError as e:
        file_result["error"] = str(e)
        logger.error(file_result["error"])
        return file_result
    except FrontmatterEditError as e:
        file_result["error"] = f"{source}: cannot stamp identity into its frontmatter: {e}"
        logger.error(file_result["error"])
        return file_result
    except Exception as e:  # IdentityConflict, most likely
        file_result["error"] = str(e)
        logger.error("Identity resolution failed for {}: {}", source, e)
        return file_result
    resolution = plan.resolution
    effective_domain = plan.effective_domain
    existing_meta = plan.existing_meta
    logger.info("Identity resolution for {}: {}", source.name, resolution.verdict)

    # Every per-ingest field lives in the staging folder's document.json,
    # written by the extraction, so re-ingesting an unchanged note writes
    # nothing to it and gives Obsidian Git nothing to commit or conflict on.
    # Stamped line by line (`artmind.frontmatter`): the body, the user's own
    # keys, their order and the line endings are kept.
    stamped = plan.stamp
    if stamped:
        try:
            _stamp_note(source, resolution.artmind_id, effective_domain)
        except FrontmatterEditError as e:
            file_result["error"] = f"{source}: cannot stamp identity into its frontmatter: {e}"
            logger.error(file_result["error"])
            return file_result

    staged = plan.staged
    staged_folder = plan.staged_folder
    version_decision = plan.version
    tier = plan.tier
    body = plan.body
    if (
        tier == "content" and plan.images_retry and plan.version.tier != "content"
        and not plan.domain_changed and not plan.reextract and plan.view is not None
    ):
        # Content only because the last run left images undescribed: ask again (one call per
        # image, cached on success), and extract again only if one of them now has a description.
        _, retry_stats = plan.view.describe()
        still_failed = set(retry_stats.get("failed_shas", []))
        if set((plan.staged or {}).get("images_failed") or []) <= still_failed:
            tier = "metadata_only"

    ingested_at = datetime.now(_datetime.timezone.utc).isoformat()

    if stamped or tier == "content" or resolution.verdict != "reingest":
        _register_document(
            effective_domain, source, resolution.artmind_id,
            content_sha256=version_decision.content_sha256,
        )

    if job_id:
        _update_job_file_status(
            job_id, str(source.resolve()), status="processing",
            current_step="ingest_file", started_at=ingested_at,
        )

    file_result.update({
        "status": "ok",
        "domain": effective_domain,
        "sha256": _compute_sha256(source),
        "artmind_id": resolution.artmind_id,
        "version": version_decision.version,
        "content_sha256": version_decision.content_sha256,
        "registered_path": str(source.resolve()),
        "resolution_verdict": resolution.verdict,
        "tier": tier,
        "reextract": plan.reextract,
        # What extract_kg records in document.json (spec R6) -- the next
        # ingest's baseline, and this version's provenance.
        "provenance": {
            "content_sha256": version_decision.content_sha256,
            "source_commit": _vault_current_commit(),
            "ingested_at": ingested_at,
            "source_path": canonical_path(source),
            "source_type": "md",
        },
    })
    if stamped:
        file_result["touched_path"] = source
    if staged_folder is not None:
        # Where the baseline was found: `extract_kg` removes it if the
        # extraction writes the document under another name or domain.
        file_result["baseline_folder"] = str(staged_folder)

    if tier == "metadata_only":
        if resolution.verdict == "move" and staged_folder is not None:
            _repoint_staged_document(staged_folder, staged, source)
        if resolution.verdict == "move":
            # The graph's own node follows the note too: without this the
            # machine that ran the ingest keeps the old path (a machine that
            # replays the repointed staging folder already gets the new one).
            try:
                from artmind.delta import apply_move

                apply_move(
                    doc_id=resolution.artmind_id,
                    path=canonical_path(source),
                    source_path=canonical_path(source),
                    name=source.name,
                )
            except Exception as e:
                logger.warning("graph path update skipped for moved note {}: {}", source.name, e)
        try:
            from artmind.delta import apply_metadata_only

            apply_metadata_only(
                doc_id=resolution.artmind_id,
                domain=effective_domain,
                metadata={
                    k: existing_meta.get(k)
                    for k in ("title", "project", "area", "tags", "created_on", "modified_on")
                    if existing_meta.get(k)
                },
            )
        except Exception as e:
            logger.warning("metadata-only graph update skipped for {}: {}", source.name, e)
        file_result["chunk_count"] = 0
        logger.info(
            "── Ingest done in {:.1f}s: {} (metadata_only, v{}{})",
            time.monotonic() - t_file_start, source.name, version_decision.version,
            "" if stamped else ", note unchanged",
        )
        return file_result

    if plan.view is not None and plan.view.images:
        body, image_stats = plan.view.describe()
        failed = image_stats.pop("failed_shas", [])
        file_result["images"] = image_stats
        if failed:
            file_result["provenance"]["images_failed"] = failed
        # The chunk cache and its status rows are keyed by this: it must move with the images.
        file_result["sha256"] = _note_extraction_sha(source, plan.view, body)
    elif plan.view is not None and plan.view.resolved:
        file_result["images"] = plan.view.describe()[1]
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(_chunks_key(effective_domain, source, resolution.artmind_id))
    _persist_chunks(chunks, chunks_dir, body=body)
    file_result["chunks_dir"] = str(chunks_dir)
    file_result["chunk_count"] = len(chunks)

    logger.info(
        "── Ingest done in {:.1f}s: {} ({}, v{}) — {} chunk(s)",
        time.monotonic() - t_file_start, source.name, tier, version_decision.version, len(chunks),
    )
    return file_result


def _relativise_image_links(markdown: str, base_dir: Path) -> str:
    """`markdown` with links into `base_dir` made relative to it. docling writes
    an image reference as the absolute path of its exported file
    (`![Image](/Users/<name>/<vault>/.artmind/data/documents/markdowns/<stem>_artifacts/...)`):
    the converted markdown is committed with the vault and its chunks go to the
    LLM, so that path would publish a home directory and break on every other
    machine. The markdown sits in `base_dir`, so the relative link resolves the same."""
    prefixes = {str(base_dir), str(Path(base_dir).resolve())}
    for prefix in sorted(prefixes, key=len, reverse=True):
        markdown = re.sub(r"(\]\(<?)" + re.escape(prefix.rstrip("/") + "/"), r"\1", markdown)
    return markdown


def _convert_docx_in_process(dest_path: Path, md_file: Path, record: dict) -> tuple[int, str, str]:
    """`docx_convert.convert_docx` with `run_command`'s return shape, so a
    failure is reported as a failed docling run; what it did goes into
    `record`. The prepared copy of the .docx is written under `LOGS_DIR`,
    never beside the vault's files."""
    from artmind.docx_convert import convert_docx

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        record.update(convert_docx(dest_path, md_file, work_dir=LOGS_DIR) or {})
    except Exception as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"
    record["page_check"] = "skipped"
    record["why"] = "a .docx has no pages"
    return 0, "", ""


def _convert_html_in_process(
    dest_path: Path, md_file: Path, record: dict, *, images: bool = True,
) -> tuple[int, str, str]:
    """`html_convert.convert_html` with `run_command`'s return shape, so a
    failure is reported as a failed docling run."""
    from artmind.html_convert import convert_html

    try:
        record.update(convert_html(dest_path, md_file, images=images) or {})
    except Exception as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"
    record["page_check"] = "skipped"
    record["why"] = "an html page has no pages"
    return 0, "", ""


#: Bumped when the body a standalone image becomes changes shape.
IMAGE_CONVERT_VERSION = 1


def _convert_image_direct(
    dest_path: Path, md_file: Path, image_model: str, *, key: str, record: dict,
    reuse_stored: bool = False,
) -> tuple[str | None, dict]:
    """A standalone image's body: its description by the image model, one call.

    No docling, no OCR: the model reads the words in the picture itself
    (`_DESCRIBE_PROMPTS` asks for every visible word, and a table as a markdown
    table). The image is copied into the document's artifacts folder so the
    description is stored beside it (`<image>_desc.md`) and reused on a
    re-conversion like any other image. A failed description fails the file;
    there is no OCR fallback."""
    from artmind.docling_render import normalise_tables, strip_table_padding

    record.update(
        converter="image-model", image_convert_version=IMAGE_CONVERT_VERSION,
        model=image_model, page_check="skipped", why="an image has no text layer",
    )
    logger.info("Describing image with the image model: {}", dest_path.name)
    t0 = time.monotonic()
    artifacts = _artifacts_dir(key)
    artifacts.mkdir(parents=True, exist_ok=True)
    image = artifacts / f"image{dest_path.suffix.lower()}"
    if not image.exists() or image.read_bytes() != dest_path.read_bytes():
        shutil.copyfile(dest_path, image)
        image.with_name(image.name + "_desc.md").unlink(missing_ok=True)
    description = _describe_images([image], image_model, reuse_stored=reuse_stored).get(image)
    if not description or not description.strip():
        logger.error("No description produced for image: {}", dest_path.name)
        return None, {"status": "failed", "error": "Image description failed"}
    body = normalise_tables(strip_table_padding(description.strip())) + "\n"
    md_file.parent.mkdir(parents=True, exist_ok=True)
    md_file.write_text(body, encoding="utf-8")
    logger.info("Image described in {:.1f}s: {}", time.monotonic() - t0, dest_path.name)
    return body, {"conversion": record}


def _soffice() -> str | None:
    """LibreOffice's command, looked up as docling and `vault doctor` do:
    `DOCLING_LIBREOFFICE_CMD`, then PATH, then the macOS app."""
    from artmind.vault_doctor import _MACOS_SOFFICE

    return (
        os.environ.get("DOCLING_LIBREOFFICE_CMD")
        or shutil.which("soffice") or shutil.which("libreoffice")
        or (_MACOS_SOFFICE if os.path.isfile(_MACOS_SOFFICE) else None)
    )


def _convert_doc_via_libreoffice(dest_path: Path, md_file: Path, record: dict) -> tuple[int, str, str]:
    """A legacy Word .doc: LibreOffice converts it to .docx in a scratch
    folder under `LOGS_DIR`, which then takes the .docx path
    (`_convert_docx_in_process`: tracked changes, comments, tables). The .doc
    itself is never changed."""
    soffice = _soffice()
    if not soffice:
        return 1, "", (
            "a .doc needs LibreOffice to convert: brew install --cask libreoffice "
            "(or set DOCLING_LIBREOFFICE_CMD)"
        )
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOGS_DIR) as work:
        work_dir = Path(work)
        # Its own profile, so a running LibreOffice (or a stale lock) does not
        # make the headless conversion exit without writing anything.
        profile = (work_dir / "profile").as_uri()
        code, out, err = run_command(
            [soffice, f"-env:UserInstallation={profile}", "--headless",
             "--convert-to", "docx", "--outdir", str(work_dir), str(dest_path)],
            timeout=300,
        )
        docx = work_dir / f"{dest_path.stem}.docx"
        if code != 0 or not docx.exists():
            return 1, out, err or f"LibreOffice did not convert {dest_path.name}"
        code, out, err = _convert_docx_in_process(docx, md_file, record)
    record["converted_from"] = "doc"
    record["converter"] = "libreoffice+docx"
    record["why"] = "a .doc has no pages"
    return code, out, err


def _convert_audio_in_process(dest_path: Path, md_file: Path, record: dict) -> tuple[int, str, str]:
    """`audio_convert.convert_audio` with `run_command`'s return shape; what it
    did (engine, model, sentence counts, quality flags) goes into `record`. A failure's
    reason goes into `record["error"]`, which the caller puts in the file result."""
    from artmind.audio_convert import TranscriptionError, convert_audio

    try:
        record.update(convert_audio(dest_path, md_file, env=load_env()))
    except TranscriptionError as exc:
        record["error"] = str(exc)
        return 1, "", str(exc)
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
        return 1, "", record["error"]
    record["page_check"] = "skipped"
    record["why"] = "audio has no pages"
    return 0, "", ""


def _docling_command(dest_path: Path) -> str:
    """The docling CLI for a pdf, pptx or other non-.docx source: markdown (the
    fallback body) and JSON (what the body is rendered from), from one
    conversion, written into MARKDOWNS_DIR. A subprocess keeps docling's
    layout models out of this process."""
    return (
        f'uv run docling --to md --to json --image-export-mode referenced '
        f'--output "{MARKDOWNS_DIR}" "{dest_path}"'
    )


def _check_and_repair_pages(dest_path: Path, doc, mode: str, record: dict) -> dict[int, str]:
    """The page check (`page_check`) of `doc` against `dest_path`'s own text,
    recorded in `record` with one warning line when pages are flagged; in
    `repair` mode the flagged pdf pages' verified transcriptions
    (`page_repair`), by page."""
    from artmind import page_check, page_repair

    check = page_check.check_document(dest_path, doc)
    if check.status == "skipped":
        record.update(page_check="skipped", why=check.why)
        logger.info("Page check skipped for {}: {}", dest_path.name, check.why)
        return {}
    flagged = [f.page for f in check.findings]
    record.update(pages=check.pages, flagged=[f.record() for f in check.findings], repaired=[], unrepaired=flagged)
    if not flagged:
        return {}
    logger.warning(
        "{}: {} of {} page(s) lack source text docling should have kept: {}",
        dest_path.name, len(flagged), check.pages,
        ", ".join(f"{f.page} ({f.coverage:.2f})" for f in check.findings),
    )
    if mode != "repair" or dest_path.suffix.lower() != ".pdf":
        return {}
    env = load_env()
    model = env.get("ARTMIND_IMAGE_MODEL", "gemma4:e4b")
    with tempfile.TemporaryDirectory(dir=_work_dir()) as work:
        result = page_repair.repair_pages(dest_path, flagged, check.source, model, env, Path(work))
    record.update(
        repaired=sorted(result.repaired), unrepaired=result.unrepaired,
        model=model, prompt_version=page_repair.PROMPT_VERSION,
    )
    return result.repaired


def _work_dir() -> Path:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    return LOGS_DIR


def _render_from_docling_json(dest_path: Path, md_file: Path, json_file: Path, record: dict) -> None:
    """Rewrite `md_file` from the docling JSON beside it (`docling_render`:
    tables tidied, a pptx slide's speaker notes, repaired pages), after the
    page check `ARTMIND_PAGE_REPAIR` asks for, and remove the JSON. The JSON
    is an enhancement, never a way to fail a conversion: when it cannot be
    used, docling's markdown stays, its tables unpadded and laid out."""
    from artmind import docling_render, page_check

    suffix = dest_path.suffix.lower()
    mode = page_check.page_repair_mode(load_env())
    record["page_check"] = mode
    try:
        from docling_core.types.doc import DoclingDocument

        with warnings.catch_warnings():
            # docling clamps a slide shape's box to the page itself; one warning per shape is noise.
            warnings.filterwarnings("ignore", message="Provenance bbox coordinate", category=UserWarning)
            doc = DoclingDocument.load_from_json(json_file)
        docling_render.tidy_tables(doc)
        replacements = {}
        if mode == "off":
            pass
        elif suffix in page_check.SUPPORTED_SUFFIXES:
            replacements = _check_and_repair_pages(dest_path, doc, mode, record)
        else:
            record.update(page_check="skipped", why="no page text for this type")
        body = docling_render.render_body(doc, notes=suffix == ".pptx", replacements=replacements)
        if replacements:
            # Repaired only if its transcription made it into the body (the
            # whole export is used when docling's pages do not join).
            placed = sorted(p for p, text in replacements.items() if text.strip("\n") in body)
            record["repaired"] = placed
            record["unrepaired"] = [f["page"] for f in record["flagged"] if f["page"] not in placed]
    except Exception as exc:
        logger.warning("Could not render {} from docling's JSON ({}); using its markdown", dest_path.name, exc)
        record.update(page_check="skipped", why="docling JSON unusable")
        body = docling_render.normalise_tables(docling_render.strip_table_padding(md_file.read_text(encoding="utf-8")))
    finally:
        json_file.unlink(missing_ok=True)
    md_file.write_text(body, encoding="utf-8")


@contextmanager
def _docling_input_named(dest_path: Path, key: str):
    """`dest_path` under the name `<key><ext>`, for the docling CLI, which
    names its outputs after its input: a hard link in a scratch folder under
    `LOGS_DIR` (a copy where linking fails), removed afterwards."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="docling-input-", dir=LOGS_DIR))
    named = scratch / f"{key}{dest_path.suffix}"
    try:
        try:
            named.hardlink_to(dest_path)
        except OSError:
            shutil.copy2(dest_path, named)
        yield named
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _convert_binary_via_docling(
    dest_path: Path, image_model: str, *, key: str, reuse_image_descriptions: bool = False,
    describe_images: bool = True,
) -> tuple[str | None, dict]:
    """Run docling on `dest_path` (already copied into `documents/originals/`),
    describe any extracted images, and return the resulting markdown body.

    A .docx is converted in-process by `docx_convert` (tracked changes
    accepted, Word comments inline, tables tidied), an .html/.htm page by
    `html_convert`, audio by `audio_convert` (the hex CLI); every other format runs the
    docling CLI.

    `reuse_image_descriptions` takes an image's description from the
    `<image>_desc.md` a previous conversion wrote beside it instead of asking
    the model again (the image file name carries its content hash), so a
    re-conversion of an unchanged source costs no image calls and gives back
    the same descriptions.

    Writes the final body to `_markdown_path(key)` as a
    side effect of the docling invocation itself, and also returns it
    directly — the one caller that matters, `_ingest_binary_derived`, wants
    that same body in hand so it can immediately overwrite that exact path
    again with frontmatter attached (`write_document`), rather than write
    once and re-read. There is no separate vault-vs-data-dir copy to keep in
    sync: `registered_path` in `_ingest_binary_derived` IS this function's
    `md_file`.

    Returns `(body, {"conversion": record})` on success -- the record
    (rendering version, page check, comments) goes into conversion.json -- or
    `(None, {"status": ..., "error": ...})` on failure, which the caller
    merges into its own `file_result`.
    """
    from artmind.docling_render import RENDER_VERSION

    dest_filename = dest_path.name
    md_file = _markdown_path(key)
    json_file = MARKDOWNS_DIR / f"{key}.json"
    record: dict = {"render_version": RENDER_VERSION}

    suffix = dest_path.suffix.lower()
    if suffix in STANDALONE_IMAGE_SUFFIXES:
        return _convert_image_direct(
            dest_path, md_file, image_model, key=key, record=record,
            reuse_stored=reuse_image_descriptions,
        )

    logger.info("Converting to markdown via docling: {}", dest_filename)
    t0 = time.monotonic()
    if suffix in LEGACY_WORD_SUFFIXES:
        returncode, stdout, stderr = _convert_doc_via_libreoffice(dest_path, md_file, record)
    elif suffix == ".docx":
        returncode, stdout, stderr = _convert_docx_in_process(dest_path, md_file, record)
    elif suffix in HTML_SUFFIXES:
        returncode, stdout, stderr = _convert_html_in_process(
            dest_path, md_file, record, images=describe_images,
        )
    elif suffix in AUDIO_SUFFIXES:
        returncode, stdout, stderr = _convert_audio_in_process(dest_path, md_file, record)
    else:
        json_file.unlink(missing_ok=True)  # a stale one is not this conversion's
        from artmind import docling_models

        offline = docling_models.offline_env(load_env())
        record["models_offline"] = bool(offline)
        with _docling_input_named(dest_path, key) as docling_input:
            if offline:
                returncode, stdout, stderr = run_command(
                    _docling_command(docling_input), cwd=PROJECT_ROOT, extra_env=offline,
                )
            else:
                returncode, stdout, stderr = run_command(_docling_command(docling_input), cwd=PROJECT_ROOT)
    elapsed = time.monotonic() - t0
    if returncode != 0:
        combined = (stderr or "") + (stdout or "")
        if "exceeds size limit" in combined or "max_image_decoded_size" in combined:
            logger.warning(
                "Skipping {} — docling rejected oversized image (file too large to convert)",
                dest_filename,
            )
            return None, {"status": "skipped", "error": "Oversized image: docling size limit exceeded"}
        if suffix in AUDIO_SUFFIXES:
            logger.error("Transcription failed for {} in {:.1f}s: {}", dest_filename, elapsed, stderr or stdout)
            return None, {"status": "failed", "error": f"Audio transcription failed: {record.get('error') or stderr}"}
        logger.error(
            "Docling failed for {} in {:.1f}s: {}",
            dest_filename, elapsed, stderr or stdout,
        )
        return None, {"status": "failed", "error": "Docling conversion failed"}

    if not md_file.exists():
        logger.error("Expected markdown not created: {}", md_file)
        return None, {"status": "failed", "error": "Markdown file not created"}

    if suffix not in {".docx"} | LEGACY_WORD_SUFFIXES | HTML_SUFFIXES | AUDIO_SUFFIXES:
        _render_from_docling_json(dest_path, md_file, json_file, record)
    md_size_kb = md_file.stat().st_size / 1024
    logger.info(
        "Docling conversion done in {:.1f}s — markdown: {:.1f} KB", elapsed, md_size_kb,
    )

    md_content = md_file.read_text(encoding="utf-8")
    relative = _relativise_image_links(md_content, MARKDOWNS_DIR)
    if relative != md_content:
        md_content = relative
        md_file.write_text(md_content, encoding="utf-8")
    artifacts_dir = _artifacts_dir(key)
    if artifacts_dir.exists():
        images = _describable_artifacts(artifacts_dir)
        if images:
            logger.info("Found {} image(s) to describe in artifacts", len(images))
            descriptions = _describe_images(
                images, image_model, reuse_stored=reuse_image_descriptions,
            )
            for image in images:
                description = descriptions.get(image)
                if description:
                    md_content = _replace_image_ref(md_content, image.name, description)
                else:
                    logger.error("No description produced for image: {}", image.name)
            # A description of a pictured table is itself a markdown table, put
            # where the image link was, after the body's tables were laid out:
            # without this it is glued to the line before it and no markdown
            # reader takes it as a table.
            from artmind.docling_render import normalise_tables, strip_table_padding

            md_content = normalise_tables(strip_table_padding(md_content))
            md_file.write_text(md_content, encoding="utf-8")
            logger.debug("Markdown updated with {} image description(s)", len(images))
        else:
            logger.debug("Artifacts dir exists but contains no images")
    else:
        logger.debug("No artifacts directory for {}", dest_filename)

    return md_content, {"conversion": record}


def _ingest_binary_or_adhoc(
    source: Path,
    image_model: str,
    domain: str,
    job_id: str | None,
    chunk_size: int,
):
    file_size_kb = source.stat().st_size / 1024
    logger.info(
        "── Ingest start: {} ({:.1f} KB, domain={})", source.name, file_size_kb, domain
    )
    file_result = {"filename": source.name, "status": "failed"}
    t_file_start = time.monotonic()

    logger.debug("SHA256: {}", _compute_sha256(source))

    # Stable path-based logical identity (A1c). Computed from the *source* path
    # (not the data-dir copy) so re-ingesting an edited file at the same Vault
    # path resolves to the same document. This is unaffected by Phase 2 —
    # binaries can't carry frontmatter, so they stay path-keyed
    # (docs/document-identity.md, "sources that cannot carry frontmatter").
    # Real identity continuity for this path runs through Neo4j's `logical_id`
    # lookup (`_resolve_doc_identity`); the SQLite row _register_document
    # writes below is bookkeeping, not identity.
    logical_id = _logical_id(domain, _canonical_key(source, domain))

    if _is_inside_vault(source, ARTMIND_VAULT_DIR):
        # The vault copy IS the source, and git already versions it. In
        # practice this function never actually sees a vault-resident source
        # -- `ingest_file`'s dispatch routes a vault-native `.md` to
        # `_ingest_vault_native` and a binary with a vault configured to
        # `_ingest_binary_derived` before this function is ever reached (see
        # `_is_vault_native_markdown`/`_is_binary_source`) -- but the
        # guard costs nothing and keeps this function correct on its own if
        # that dispatch ever changes.
        #
        # Resolved to an absolute path, not left as whatever `source` was
        # handed in as (often relative, e.g. from `ingest sync .`'s
        # directory walk): `_convert_binary_via_docling` always runs docling
        # with `cwd=PROJECT_ROOT`, a fixed directory unrelated to the vault,
        # so a relative `dest_path` would resolve against the wrong base and
        # docling would report the file as missing.
        dest_path = source.resolve()
    elif ARTMIND_VAULT_DIR is not None:
        # A vault exists but this source lives outside it -- the only way to
        # reach this function with a vault configured is an ad-hoc `.md`
        # (see `_is_binary_source`). Land it under the vault's
        # `_external_docs/`, under path identity (docs/vault.md, "Where a
        # document lands").
        dest_path = external_copy_path(source, ARTMIND_VAULT_DIR)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest_path)
        logger.debug("Copied original to: {}", dest_path)
    else:
        # No vault configured at all -- there is nowhere to put
        # `_external_docs/`. Preserve the pre-vault flow: a plain data-dir
        # copy, keyed by filename as it always was.
        ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
        dest_path = ORIGINALS_DIR / source.name
        shutil.copy2(source, dest_path)
        logger.debug("Copied original to: {}", dest_path)

    MARKDOWNS_DIR.mkdir(parents=True, exist_ok=True)
    if job_id:
        _update_job_file_status(
            job_id,
            str(source.resolve()),
            status="processing",
            current_step="ingest_file",
            started_at=datetime.now().isoformat(),
        )

    md_file = _markdown_path(dest_path.stem)

    if dest_path.suffix.lower() == ".md":
        shutil.copy2(dest_path, md_file)
        logger.info("Source is markdown — skipping docling conversion")
    else:
        body, err = _convert_binary_via_docling(dest_path, image_model, key=dest_path.stem)
        if body is None:
            file_result.update(err)
            return file_result

    registered_path = _register_document(domain, dest_path)
    elapsed_total = time.monotonic() - t_file_start
    logger.info(
        "── Ingest done in {:.1f}s: {} registered in domain '{}'",
        elapsed_total,
        dest_path.name,
        domain,
    )

    # Split markdown into chunks and persist each chunk to disk
    raw_text = md_file.read_text(encoding="utf-8")
    _, body = _parse_md_frontmatter(raw_text)
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(dest_path.stem)
    _persist_chunks(chunks, chunks_dir, body=body)
    logger.info("Saved {} chunk(s) to {}_chunks/", len(chunks), dest_path.stem)

    file_result["status"] = "ok"
    file_result["domain"] = domain
    file_result["sha256"] = _compute_sha256(dest_path)
    file_result["logical_id"] = logical_id
    file_result["registered_path"] = str(registered_path)
    file_result["chunks_dir"] = str(chunks_dir)
    file_result["chunk_count"] = len(chunks)
    return file_result


# ── derived-file names (spec 2026-10-31 document-key-collisions) ───────────
# Every converted markdown, its artifacts and chunks, and every staging folder
# is named by a document key (`document_identity.document_key`), or, for a
# document ingested before keys, by its bare stem. Build them here only.


def _markdown_path(key: str) -> Path:
    return MARKDOWNS_DIR / f"{key}.md"


def _artifacts_dir(key: str) -> Path:
    return MARKDOWNS_DIR / f"{key}_artifacts"


def _chunks_dir(key: str) -> Path:
    return MARKDOWNS_DIR / f"{key}_chunks"


def _staging_dir(domain: str, key: str) -> Path:
    return KG_DIR / domain / key


def _note_key(domain: str, note: Path, artmind_id: str) -> str:
    """The name a vault note's staging folder AND chunks are filed under -- one
    rule for both: its bare stem when that staging folder already holds this
    note (a note ingested before keys, no migration), else its document key --
    or the full-digest key when another document holds that (the collision
    guard).

    An empty `artmind_id` (a caller that has not minted one) never matches a
    bare folder and never trips the guard: ownership cannot be judged, so the
    result is the plain key."""
    if artmind_id and _read_staged_document(_staging_dir(domain, note.stem), artmind_id) is not None:
        return note.stem
    rel = canonical_path(note)
    key = document_key(rel)
    folder = _staging_dir(domain, key)
    if artmind_id and (folder / "document.json").exists() and _read_staged_document(folder, artmind_id) is None:
        full = document_key(rel, full=True)
        logger.warning("{}: staging folder {} belongs to another document; using {}", rel, key, full)
        return full
    return key


def _note_staging_dir(domain: str, note: Path, artmind_id: str) -> Path:
    """Where a vault note's extraction is staged (`_note_key`)."""
    return _staging_dir(domain, _note_key(domain, note, artmind_id))


def _chunks_key(domain: str, registered_path: Path, artmind_id: str) -> str:
    """The name a registered document's chunks are filed under: a converted
    binary's markdown already carries its key in its name; a note's is
    `_note_key`, the same as its staging folder's."""
    path = Path(registered_path)
    if _is_derived_markdown(path):
        return path.stem
    return _note_key(domain, path, artmind_id)


def _document_staging_dir(domain: str, registered_path: Path, artmind_id: str) -> Path:
    """`extract_kg`'s staging folder for a registered document: a converted
    binary's is named by its key (its markdown's stem); a note's by
    `_note_staging_dir`."""
    if _is_derived_markdown(registered_path):
        return _staging_dir(domain, Path(registered_path).stem)
    return _note_staging_dir(domain, Path(registered_path), artmind_id)


def _converted_owner(key: str, domain: str) -> tuple[str, str | None] | None:
    """`(source_path, source_sha256)` of the source whose conversion holds the
    name `key`, or None when no conversion of that name records one. Read
    from the conversion sidecar (written by every conversion, committed,
    domain-free), else the staging `document.json` in `domain`, else the
    converted markdown's pre-R6 frontmatter."""
    candidates = [
        _chunks_dir(key) / CONVERSION_SIDECAR,
        _staging_dir(domain, key) / "document.json",
    ]
    for path in candidates:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("source_path"):
            return str(record["source_path"]), record.get("source_sha256")
    md = _markdown_path(key)
    if md.exists():
        meta, _ = _parse_md_frontmatter(md.read_text(encoding="utf-8"))
        if meta.get("_source_path"):
            return str(meta["_source_path"]), meta.get("_source_sha256")
    return None


@dataclass(frozen=True)
class BinaryPlan:
    """Whether ingesting a binary source (pdf/pptx/docx, an image) would
    convert it, decided without writing anything. `_ingest_binary_derived`
    acts on it; `ingest pending` (spec 2026-09-30 §6 X2) only reports it."""

    registered_path: Path
    existing_meta: dict
    baseline: dict
    source_sha256: str
    #: The source path the name's last conversion recorded; differs from this
    #: source's own path exactly when the binary moved (`_record_binary_move`).
    recorded_source_path: str | None = None
    #: The staging folder the baseline came from, in whatever domain it is.
    staged_folder: Path | None = None
    effective_domain: str | None = None
    #: Path 3 (spec 2026-12-05 §13): the note this binary's last run wrote -- its
    #: conversion record (`output: note`) -- read only when the domain binds this
    #: type with `output: note`.
    note_record: dict | None = None

    @property
    def note_unchanged(self) -> bool:
        """Path 3: the source is the one the note was prepared from, and the note is there."""
        rec = self.note_record or {}
        return (
            rec.get("source_sha256") == self.source_sha256 and rec.get("note_action") != "refused"
            and bool(rec.get("note")) and ARTMIND_VAULT_DIR is not None
            and (Path(ARTMIND_VAULT_DIR) / rec["note"]).exists()
        )

    @property
    def domain_changed(self) -> bool:
        """The last extraction staged this document under another domain: the
        folder mapping (or `--setDomain`) now gives it a different one."""
        return (
            self.staged_folder is not None and self.effective_domain is not None
            and self.staged_folder.parent.name != self.effective_domain
        )

    @property
    def source_unchanged(self) -> bool:
        """Converted before, and the source's bytes are the ones the last
        extraction recorded, in whichever domain."""
        return bool(self.existing_meta) and self.baseline.get("_source_sha256") == self.source_sha256

    @property
    def unchanged(self) -> bool:
        """`source_unchanged` in the same domain: the ingest is a `no_op`. A path-3 binary is
        unchanged when its note was prepared from these bytes (it is never staged itself)."""
        if self.note_record is not None:
            return self.note_unchanged
        return self.source_unchanged and not self.domain_changed

    @property
    def is_new(self) -> bool:
        """Never converted: no markdown of it exists yet."""
        return not self.existing_meta


def _resolve_binary_key(dest_path: Path, source_sha256: str, domain: str) -> str:
    """The name `dest_path`'s derived files take, chosen once and then found
    again (spec 2026-10-31 document-key-collisions §2):

    1. its own bare-stem conversion (a document from before keys), or a
       bare-stem conversion that records no source (pre-R6, kept as it was);
    2. its own key;
    3. a same-stem conversion of these exact bytes whose recorded source is
       gone from the vault: a moved binary keeps its name;
    4. a new key -- or, when that key is held by another source, the
       full-digest key (the collision guard; never overwrite an occupant)."""
    rel = canonical_path(dest_path)
    stem = dest_path.stem
    key = document_key(rel)
    bare_owner = _converted_owner(stem, domain)
    if _markdown_path(stem).exists() and (bare_owner is None or bare_owner[0] == rel):
        if bare_owner is None:
            logger.warning("{}: taking the bare-stem conversion {}, which records no source", rel, stem)
        return stem
    key_owner = _converted_owner(key, domain)
    if key_owner is not None and key_owner[0] == rel:
        return key
    for md in sorted(MARKDOWNS_DIR.glob(f"{glob.escape(stem)}*.md")):
        name = md.stem
        if name != stem and not name.startswith(stem + KEY_SEPARATOR):
            continue
        owner = _converted_owner(name, domain)
        if (
            owner is not None and owner[0] != rel and owner[1] == source_sha256
            and ARTMIND_VAULT_DIR is not None and not (Path(ARTMIND_VAULT_DIR) / owner[0]).exists()
        ):
            logger.info("{}: moved from {}; keeps the name {}", rel, owner[0], name)
            return name
    # Taken only when a recorded owner names another source: a markdown at this
    # source's own path-hash name with no owner is its interrupted conversion
    # (docling writes the markdown long before the sidecar), found again.
    if key_owner is not None:
        full = document_key(rel, full=True)
        logger.warning("{}: the name {} belongs to {}; using {}", rel, key, key_owner[0], full)
        return full
    return key


def plan_binary(source: Path, effective_domain: str) -> BinaryPlan:
    """Read, never write: the converted markdown this binary maps to and the
    baseline its last extraction left (spec 2026-09-26 R6: the staging
    folder's document.json, with a pre-R6 conversion's own frontmatter as
    the fallback -- a binary whose extraction failed is never mistaken for
    converted and extracted). The markdown is named by the binary's document
    key (`_resolve_binary_key`), never by its bare stem alone: two binaries
    sharing a filename are two documents."""
    if ARTMIND_VAULT_DIR is None:
        dest_path = source.resolve()
    elif _is_inside_vault(source, ARTMIND_VAULT_DIR):
        dest_path = source.resolve()
    else:
        dest_path = external_copy_path(source, ARTMIND_VAULT_DIR)
    source_sha256 = _compute_sha256(source)
    key = _resolve_binary_key(dest_path, source_sha256, effective_domain)
    registered_path = _markdown_path(key)
    existing_meta: dict = {}
    if registered_path.exists():
        existing_meta, _ = _parse_md_frontmatter(
            registered_path.read_text(encoding="utf-8")
        )
    # The domain the converted markdown records is searched too: a binary
    # whose folder mapping now names another domain carries on from the
    # extraction it had there (its version, and `domain_changed`), rather
    # than reading as never extracted.
    found = None
    if existing_meta.get("_artmind_id"):
        found = _locate_staged(
            existing_meta["_artmind_id"], [key], [effective_domain, existing_meta.get("_domain")], search=True,
        )
    staged_folder, staged = found if found else (None, None)
    owner = _converted_owner(key, effective_domain)
    return BinaryPlan(
        registered_path=registered_path,
        existing_meta=existing_meta,
        baseline=ingest_baseline(staged, existing_meta),
        source_sha256=source_sha256,
        recorded_source_path=owner[0] if owner else None,
        staged_folder=staged_folder,
        effective_domain=effective_domain,
        note_record=_note_record(key, source, effective_domain),
    )


def _note_record(key: str, source: Path, domain: str) -> dict | None:
    """Path 3's conversion record for `key` when `domain` binds `source`'s type with
    `output: note` ({} when it does but nothing was written yet); None otherwise, so a binary
    of any other binding is planned exactly as before."""
    from artmind.schema_validate import domain_preprocess_binding

    binding = domain_preprocess_binding(domain, source.suffix.lstrip(".").lower())
    if binding is None or not binding.writes_note:
        return None
    try:
        record = json.loads((_chunks_dir(key) / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) and record.get("output") == "note" else {}


def _record_binary_move(plan: BinaryPlan, domain: str, new_path: str) -> None:
    """A moved binary keeps its name (`_resolve_binary_key`), so the old path
    would keep the claim and a different file later added there would
    overwrite this document. Rewrite the recorded `source_path` in the
    conversion sidecar and the staged `document.json`; nothing else -- the
    staged `path`/`name` are the converted markdown's and do not move. Never
    fatal."""
    key = plan.registered_path.stem
    logger.info("{}: recording the move from {}", new_path, plan.recorded_source_path)
    try:
        sidecar_path = _chunks_dir(key) / CONVERSION_SIDECAR
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            sidecar = {"source_sha256": plan.source_sha256, "source_type": Path(new_path).suffix.lstrip(".").lower()}
        sidecar["source_path"] = new_path
        _write_sidecar(sidecar_path.parent, sidecar)
        found = _locate_staged(plan.existing_meta.get("_artmind_id") or "", [key], [domain], search=True)
        folder = found[0] if found else None
        if folder is None and (_staging_dir(domain, key) / "document.json").exists():
            folder = _staging_dir(domain, key)
        if folder is not None:
            document = json.loads((folder / "document.json").read_text(encoding="utf-8"))
            if isinstance(document, dict) and document.get("source_path") != new_path:
                write_staging(folder, {"document.json": {**document, "source_path": new_path}})
    except (OSError, ValueError) as e:
        logger.warning("Could not record the move of {}: {}", new_path, e)


def _claim_binary_key(key: str, source_sha256: str, source: Path, source_path: str) -> None:
    """Record, before conversion starts, which source holds the name `key`.

    Only a name nobody records yet, or one recorded for a different source
    (a move or a namesake taking over), needs the claim. A sidecar that
    already names this `source_path` is the record of the markdown and
    chunks on disk -- the previous conversion's hash and `conversion` entry --
    and stays as it is: a conversion that then fails must not leave the old
    body filed under the new source's hash, for an `extract-kg` retry to
    stage and the next ingest to call unchanged."""
    chunks_dir = _chunks_dir(key)
    chunks_dir.mkdir(parents=True, exist_ok=True)
    try:
        existing = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = None
    if isinstance(existing, dict) and existing.get("source_path") == source_path:
        return
    claim = {
        "source_sha256": source_sha256,
        "source_type": source.suffix.lstrip(".").lower(),
        "source_path": source_path,
    }
    _write_sidecar(chunks_dir, claim)


def _ingest_binary_derived(
    source: Path,
    image_model: str,
    domain: str,
    job_id: str | None,
    chunk_size: int,
    *,
    set_domain: str | None = None,
    reextract: bool = False,
    reprepare: bool = False,
) -> dict:
    """Ingest a true binary source (pdf/pptx/docx): convert it via docling and
    store the result permanently at `.artmind`'s own markdown store (docs/
    vault.md, "The ownership rule"). Extends `_artmind_id` to binary sources:
    the converted document IS the graph's `Document.id` from here on
    (`file_result["artmind_id"]`, read by the extraction entry point the same
    way a vault-native document already is) — one identity, not the old
    two-tier logical_id/physical-id scheme `_ingest_binary_or_adhoc` still
    uses for an ad-hoc `.md` or a vault-less install.

    Under the ownership rule nobody edits `.artmind/`, so there is no
    promotion, no `_derived/` folder, and no markdown-edit detection: the
    converted markdown lives at ONE location for its whole life,
    `MARKDOWNS_DIR / f"{stem}.md"` — the same flat, non-domain-scoped
    convention `_ingest_binary_or_adhoc` already uses for its own markdown
    writes. The only decision left is `no_op` vs `convert`: the incoming
    binary's hash (`_compute_sha256(source)`) is compared against the
    `source_sha256` the last extraction recorded in the staging folder's
    `document.json` (spec 2026-09-26 R6; a pre-R6 conversion's own
    `_source_sha256` frontmatter is the fallback). Whether the resulting
    document body actually changed (and therefore whether the version bumps)
    is decided the usual way, by `decide_version` against the same baseline
    -- the same mechanism `_ingest_vault_native` uses.

    Matched by domain+filename, unchanged in spirit from Phase 2's
    `_canonical_key` — a binary source stays path-keyed, per docs/document-
    identity.md's "sources that cannot carry frontmatter" table. A binary
    whose folder mapping (or `--setDomain`) now names another domain finds
    its last extraction in the domain its converted markdown records
    (`plan_binary`): the stored markdown is re-extracted under the new domain,
    with the same id and version and no conversion, and `extract_kg` removes
    the old domain's staging folder.

    `reextract` turns the `no_op` of an unchanged, already-extracted binary into
    a re-extraction under the schema as it stands now: the stored markdown is
    chunked again and handed to `extract_kg` (tier `content`, `reextract`), with
    no conversion, no write to the markdown, no version bump and the source
    untouched. Without a stored markdown or a previous extraction there is
    nothing to re-run, and the ingest is the ordinary one. A .docx is the
    exception: it is converted again (no model call; image descriptions are
    reused), so a conversion made before the current .docx conversion
    (`docx_convert`) gains its comments and tidy tables, and the version
    bumps only if the body changed.
    """
    file_size_kb = source.stat().st_size / 1024
    logger.info(
        "── Ingest start: {} ({:.1f} KB, domain={})", source.name, file_size_kb, domain
    )
    file_result = {"filename": source.name, "status": "failed"}
    t_file_start = time.monotonic()

    effective_domain = set_domain or domain
    source_is_vault_resident = _is_inside_vault(source, ARTMIND_VAULT_DIR)

    if job_id:
        _update_job_file_status(
            job_id, str(source.resolve()), status="processing",
            current_step="ingest_file", started_at=datetime.now().isoformat(),
        )

    if source_is_vault_resident:
        # The vault copy IS the source, and git already versions it.
        #
        # Resolved to an absolute path, not left as whatever `source` was
        # handed in as (often relative, e.g. from `ingest sync .`'s
        # directory walk): `_convert_binary_via_docling` always runs docling
        # with `cwd=PROJECT_ROOT`, a fixed directory unrelated to the vault,
        # so a relative `dest_path` would resolve against the wrong base and
        # docling would report the file as missing.
        dest_path = source.resolve()
    else:
        dest_path = external_copy_path(source, ARTMIND_VAULT_DIR)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest_path)
        logger.debug("Copied original to: {}", dest_path)

    orig_registry_path = canonical_path(dest_path)
    plan = plan_binary(source, effective_domain)
    source_sha256 = plan.source_sha256
    registered_path = plan.registered_path
    existing_meta = plan.existing_meta
    baseline = plan.baseline
    if plan.recorded_source_path and plan.recorded_source_path != orig_registry_path:
        _record_binary_move(plan, effective_domain, orig_registry_path)
    if plan.staged_folder is not None:
        # Where the baseline was found: `extract_kg` removes it if the
        # extraction writes the document under another domain.
        file_result["baseline_folder"] = str(plan.staged_folder)
    if plan.domain_changed:
        logger.info(
            "{}: domain {} -> {}; re-extracting under the new domain",
            source.name, plan.staged_folder.parent.name, effective_domain,
        )
    if plan.note_record is not None:
        return _ingest_binary_to_note(
            source, dest_path, plan, file_result, effective_domain, image_model, chunk_size,
            orig_registry_path, reprepare=reprepare,
        )
    if reprepare:
        return _reprepare_converted_binary(
            source, plan, file_result, effective_domain, chunk_size, orig_registry_path, t_file_start,
        )

    # A .docx is converted again on --reextract: its conversion runs no model
    # (image descriptions are reused below), and a markdown converted before
    # the current .docx conversion (`docx_convert`) gains its comments,
    # accepted tracked changes and tidy tables. A domain change alone re-uses
    # the stored markdown, whatever the source type.
    reconvert_docx = plan.source_unchanged and reextract and source.suffix.lower() == ".docx"
    # A standalone image converted by docling (OCR text, before the image
    # model path) is converted again on --reextract, so its body becomes the
    # image model's description; one converted by the image model reuses its
    # stored body like any other binary.
    reconvert_image = (
        plan.source_unchanged and reextract
        and source.suffix.lower() in STANDALONE_IMAGE_SUFFIXES
        and _stored_converter(registered_path) != "image-model"
    )
    if reconvert_docx or reconvert_image:
        logger.info("{}: re-extraction of a {} converts it again", source.name, source.suffix.lower())
        file_result["reextract"] = True
    elif plan.source_unchanged and (reextract or plan.domain_changed) and registered_path.exists():
        reextracted = _reextract_converted_binary(
            source, plan, file_result, effective_domain, chunk_size, orig_registry_path, t_file_start,
        )
        if reextracted is not None:
            return reextracted
        logger.warning(
            "{}: the stored markdown is not the body last extracted; converting the source again",
            source.name,
        )
        # Still a re-extraction: the conversion may give back the body the last
        # extraction recorded, whose chunk cache would otherwise resume as done.
        file_result["reextract"] = True

    if plan.unchanged and not file_result.get("reextract"):
        file_result["status"] = "ok"
        file_result["domain"] = effective_domain
        file_result["artmind_id"] = existing_meta.get("_artmind_id")
        file_result["version"] = int(baseline.get("_version") or 1)
        file_result["registered_path"] = str(registered_path)
        file_result["tier"] = "no_op"
        file_result["chunk_count"] = 0
        logger.info(
            "── Ingest done in {:.1f}s: {} (no_op — binary unchanged)",
            time.monotonic() - t_file_start, source.name,
        )
        return file_result

    # Claim the name before the slow conversion: an interrupted run then finds
    # its own files again (`_converted_owner` reads this sidecar) instead of
    # forking a second document. Overwritten by the conversion record below.
    key = registered_path.stem
    _claim_binary_key(key, source_sha256, source, orig_registry_path)
    from artmind.schema_validate import domain_describe_note_images

    body, err = _convert_binary_via_docling(
        dest_path, image_model, key=key,
        reuse_image_descriptions=bool(file_result.get("reextract")),
        describe_images=domain_describe_note_images(effective_domain),
    )
    if body is None:
        file_result.update(err)
        return file_result
    # The preprocess stage (spec 2026-12-05 §3): None, and nothing written, when the domain binds
    # no recipe to this source type.
    prep = _preprocess_body(body, source, effective_domain, key)
    if prep is not None:
        body = prep.body

    artmind_id = existing_meta.get("_artmind_id") or mint_artmind_id()
    version_decision = decide_version(body, baseline)

    MARKDOWNS_DIR.mkdir(parents=True, exist_ok=True)
    # Identity only, like a human note (spec R6): the per-conversion fields go
    # to document.json with the extraction (`provenance` below).
    write_document(registered_path, {"_artmind_id": artmind_id, "_domain": effective_domain}, body)

    _register_document(
        effective_domain, registered_path, artmind_id,
        content_sha256=version_decision.content_sha256,
    )

    elapsed_total = time.monotonic() - t_file_start
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(key)
    # Stamp the body as the file now holds it (what `extract_kg` re-reads to
    # check the cache), not the string handed to `write_document`.
    _persist_chunks(chunks, chunks_dir, body=_parse_md_frontmatter(registered_path.read_text(encoding="utf-8"))[1])
    logger.info("Saved {} chunk(s) to {}_chunks/", len(chunks), key)

    file_result["status"] = "ok"
    file_result["domain"] = effective_domain
    file_result["artmind_id"] = artmind_id
    file_result["version"] = version_decision.version
    file_result["sha256"] = _compute_sha256(registered_path)
    file_result["registered_path"] = str(registered_path)
    file_result["chunks_dir"] = str(chunks_dir)
    file_result["chunk_count"] = len(chunks)
    file_result["provenance"] = {
        "content_sha256": version_decision.content_sha256,
        "source_sha256": source_sha256,
        "source_commit": _vault_current_commit(),
        "ingested_at": datetime.now(_datetime.timezone.utc).isoformat(),
        "source_path": orig_registry_path,
        "source_type": source.suffix.lstrip(".").lower(),
    }
    # The registry only knows the derived markdown, so an `extract-kg` retry
    # after a failed extraction (nothing staged yet) could not tell which
    # binary this came from. Kept beside the chunks -- the retry's input --
    # and rewritten by every conversion, so it is always the one whose
    # extraction is pending. Machine-independent: hash, extension, vault path.
    # `conversion` is what the conversion did (rendering version, page check,
    # comments): read by people and `job-status`, never by the retry.
    sidecar = {k: file_result["provenance"][k] for k in _CONVERSION_KEYS}
    if record := err.get("conversion"):
        sidecar["conversion"] = record
        if record.get("flagged"):
            file_result["page_check"] = {
                "flagged": len(record["flagged"]),
                "repaired": len(record.get("repaired") or []),
                "unrepaired": len(record.get("unrepaired") or []),
            }
    if prep is not None:
        from artmind.preprocess.run import summary as _prep_summary

        sidecar["preprocess"] = prep.record
        file_result["preprocess"] = _prep_summary(prep.record)
    _write_sidecar(chunks_dir, sidecar)

    logger.info(
        "── Ingest done in {:.1f}s: {} (convert, v{}) — {} chunk(s)",
        elapsed_total, source.name, version_decision.version, len(chunks),
    )
    return file_result


def _write_text_atomic(path: Path, text: str) -> None:
    """Write `path` through a temp file beside it and one rename (as `_write_sidecar`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _preprocess_body(raw: str, source: Path, domain: str, key: str):
    """Run the recipe `domain` binds to `source`'s type over the converter's body (spec
    2026-12-05 §3): `PrepResult` (`.body` is what gets versioned, hashed and chunked), or None
    -- with nothing read beyond the schema and nothing written -- when no recipe is bound.

    Bound: the raw body is kept as `<key>_chunks/raw.md` (committed with the vault, so a changed
    recipe or an approved correction re-prepares without converting again), and the corrections
    and proposals go to `<key>_chunks/preprocess.json` (offsets and spellings, private like the
    text). Never fails the file: a bound recipe that is missing or invalid leaves the raw body and
    an `error` in the record."""
    from artmind.preprocess import run as prep
    from artmind.preprocess.model import RecipeError
    from artmind.schema_validate import domain_preprocess_recipe

    source_type = source.suffix.lstrip(".").lower()
    name = domain_preprocess_recipe(domain, source_type)
    if name is None:
        return None
    chunks_dir = _chunks_dir(key)
    _write_text_atomic(chunks_dir / prep.RAW_FILE, raw)
    try:
        recipe = prep.recipe_for(domain, source_type)
    except RecipeError as e:
        logger.warning("{}: preprocess recipe {!r} unusable, keeping the converted text: {}", source.name, name, e)
        record = {"recipe": name, "error": str(e), "steps": [],
                  "raw_sha256": sha256(raw.encode("utf-8")).hexdigest()}
        return prep.PrepResult(body=raw, record=record, details={})
    from artmind.temporal import load_schema

    logger.info("{}: preprocessing with recipe {!r} v{}", source.name, recipe.spec.name, recipe.spec.version)
    result = prep.run_recipe(raw, recipe, domain=domain, schema=load_schema(domain, schemas_dir=DOMAIN_SCHEMAS_DIR))
    details = {"recipe": recipe.spec.name, "version": recipe.spec.version,
               "corrections": result.details.get("corrections", []),
               "proposals": result.details.get("proposals", [])}
    _write_text_atomic(chunks_dir / prep.DETAILS_FILE, json.dumps(details, indent=2, ensure_ascii=False))
    return result


def _raw_for_reprepare(key: str, stored_body: str) -> tuple[str | None, str | None]:
    """`(raw text, None)` to prepare again, or `(None, why not)`. `raw.md` when kept; else, for a
    document that was never preprocessed (its conversion record has no `preprocess` block), the
    stored body itself, which is still the converter's output (plan amendment A4)."""
    from artmind.preprocess.run import RAW_FILE

    chunks_dir = _chunks_dir(key)
    try:
        return (chunks_dir / RAW_FILE).read_text(encoding="utf-8"), None
    except FileNotFoundError:
        pass
    except (OSError, UnicodeDecodeError) as e:
        return None, f"{RAW_FILE} cannot be read: {e}"
    try:
        sidecar = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sidecar = {}
    if isinstance(sidecar, dict) and isinstance(sidecar.get("preprocess"), dict):
        return None, f"{RAW_FILE} is missing although the document was preprocessed; convert the source again"
    return stored_body, None


def _reprepare_converted_binary(
    source: Path,
    plan: BinaryPlan,
    file_result: dict,
    effective_domain: str,
    chunk_size: int,
    orig_registry_path: str,
    t_file_start: float,
) -> dict:
    """`ingest preprocess` for one converted binary (spec 2026-12-05 §8.2): run the domain's
    recipe again over the kept raw text, with no conversion. An unchanged prepared body is a
    `no_op` (only the preprocess records are refreshed); a changed one is stored, versioned
    (`decide_version`: the version bumps, as for any content change) and chunked like a fresh
    conversion, ready for `extract_kg`. A source that changed since its conversion, one never
    converted, an unbound domain and a missing raw text are `skipped` with a reason."""
    from artmind.preprocess.run import summary as prep_summary
    from artmind.schema_validate import domain_preprocess_recipe

    registered_path = plan.registered_path
    source_type = source.suffix.lstrip(".").lower()

    def _skip(reason: str) -> dict:
        logger.info("{}: not re-prepared: {}", source.name, reason)
        file_result.update({"status": "skipped", "error": reason, "domain": effective_domain})
        return file_result

    if not registered_path.exists():
        return _skip("never converted; run `artmind ingest sync` on it")
    if not plan.source_unchanged:
        return _skip("the source changed since its conversion; run `artmind ingest sync` on it")
    if domain_preprocess_recipe(effective_domain, source_type) is None:
        return _skip(f"domain {effective_domain!r} binds no preprocess recipe to {source_type!r}")
    key = registered_path.stem
    _, stored_body = _parse_md_frontmatter(registered_path.read_text(encoding="utf-8"))
    raw, why = _raw_for_reprepare(key, stored_body)
    if raw is None:
        return _skip(why)
    prep = _preprocess_body(raw, source, effective_domain, key)
    chunks_dir = _chunks_dir(key)
    try:
        stored = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    stored = stored if isinstance(stored, dict) else {}
    artmind_id = plan.existing_meta.get("_artmind_id") or mint_artmind_id()
    file_result["preprocess"] = prep_summary(prep.record)
    file_result["reprepared"] = True

    if prep.body == stored_body:
        _write_sidecar(chunks_dir, {**stored, "preprocess": prep.record})
        file_result.update({
            "status": "ok", "domain": effective_domain, "artmind_id": artmind_id,
            "version": int(plan.baseline.get("_version") or 1), "registered_path": str(registered_path),
            "tier": "no_op", "chunk_count": 0,
        })
        logger.info("── Re-prepared {}: body unchanged (no_op)", source.name)
        return file_result

    version_decision = decide_version(prep.body, plan.baseline)
    write_document(registered_path, {"_artmind_id": artmind_id, "_domain": effective_domain}, prep.body)
    _register_document(
        effective_domain, registered_path, artmind_id, content_sha256=version_decision.content_sha256,
    )
    chunks = _split_markdown(prep.body, chunk_size)
    _persist_chunks(chunks, chunks_dir, body=_parse_md_frontmatter(registered_path.read_text(encoding="utf-8"))[1])
    provenance = {
        "content_sha256": version_decision.content_sha256,
        "source_sha256": plan.source_sha256,
        "source_commit": _vault_current_commit(),
        "ingested_at": datetime.now(_datetime.timezone.utc).isoformat(),
        "source_path": orig_registry_path,
        "source_type": source_type,
    }
    sidecar = {k: provenance[k] for k in _CONVERSION_KEYS}
    if isinstance(stored.get("conversion"), dict):
        sidecar["conversion"] = stored["conversion"]  # no conversion ran
    sidecar["preprocess"] = prep.record
    _write_sidecar(chunks_dir, sidecar)
    file_result.update({
        "status": "ok", "domain": effective_domain, "artmind_id": artmind_id,
        "version": version_decision.version, "sha256": _compute_sha256(registered_path),
        "registered_path": str(registered_path), "chunks_dir": str(chunks_dir),
        "chunk_count": len(chunks), "provenance": provenance,
    })
    logger.info(
        "── Re-prepared {} in {:.1f}s: v{} — {} chunk(s)",
        source.name, time.monotonic() - t_file_start, version_decision.version, len(chunks),
    )
    return file_result


def _ingest_binary_to_note(
    source: Path,
    dest_path: Path,
    plan: "BinaryPlan",
    file_result: dict,
    effective_domain: str,
    image_model: str,
    chunk_size: int,
    orig_registry_path: str,
    *,
    reprepare: bool = False,
) -> dict:
    """Path 3 (spec 2026-12-05 §13): convert, prepare, and write the prepared text into the vault
    as a note, which is then ingested as a note (path 1). The binary itself is never versioned,
    chunked or extracted; its raw text, records and proposals stay under its key in `.artmind`.

    `reprepare` (`ingest preprocess`) starts from the kept `raw.md` instead of converting.
    Never writes unprepared text into a note: a recipe that cannot be loaded fails the file."""
    from artmind.preprocess import note_output
    from artmind.preprocess.run import RAW_FILE, summary as prep_summary
    from artmind.schema_validate import domain_preprocess_binding

    source_type = source.suffix.lstrip(".").lower()
    binding = domain_preprocess_binding(effective_domain, source_type)
    key = plan.registered_path.stem
    chunks_dir = _chunks_dir(key)
    file_result.update({"domain": effective_domain, "output": "note"})

    def _done(status: str, **extra) -> dict:
        file_result.update({"status": status, "tier": "no_op", "chunk_count": 0, **extra})
        return file_result

    if ARTMIND_VAULT_DIR is None or not _is_inside_vault(source, ARTMIND_VAULT_DIR):
        return _done("skipped", error=(
            f"{source.name}: a binary whose domain writes notes (`output: note`) must sit in a mapped "
            "folder of the vault; move it there and ingest it again"))
    vault = Path(ARTMIND_VAULT_DIR)
    record = plan.note_record or {}
    if plan.note_unchanged and not reprepare:
        note_output.clear_stale_pointer(vault, vault / record["note"])
        logger.info("── {}: unchanged; its note {} is current (no_op)", source.name, record["note"])
        return _done("ok", note=record["note"], note_action="unchanged")

    conversion = record.get("conversion")
    if reprepare:
        # A note written before (record), or a document whose binding moved to notes (§13.7):
        # either way the source must be the one the kept text came from.
        if record and record.get("source_sha256") != plan.source_sha256:
            return _done("skipped", error=f"{source.name} changed since its note was written; ingest it again")
        if not record and not plan.source_unchanged:
            return _done("skipped", error=f"{source.name} changed since it was converted; ingest it again")
        stored_body = ""
        if not record and plan.registered_path.exists():
            _, stored_body = _parse_md_frontmatter(plan.registered_path.read_text(encoding="utf-8"))
            try:
                conversion = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8")).get("conversion")
            except (OSError, ValueError, AttributeError):
                conversion = None
        raw, why = _raw_for_reprepare(key, stored_body) if not record else (None, None)
        if record:
            try:
                raw = (chunks_dir / RAW_FILE).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raw, why = None, f"no kept {RAW_FILE}"
        if raw is None:
            return _done("skipped", error=f"{source.name}: {why}; ingest it again")
    else:
        _claim_binary_key(key, plan.source_sha256, source, orig_registry_path)
        from artmind.schema_validate import domain_describe_note_images

        raw, err = _convert_binary_via_docling(
            dest_path, image_model, key=key,
            describe_images=domain_describe_note_images(effective_domain),
        )
        if raw is None:
            file_result.update(err)
            return file_result
        conversion = err.get("conversion")
        # The converter's own copy is kept as raw.md; the markdown store holds no document for
        # a binary that writes a note.
        _markdown_path(key).unlink(missing_ok=True)
    prep = _preprocess_body(raw, source, effective_domain, key)
    if prep is None or prep.record.get("error"):
        reason = (prep.record.get("error") if prep else "no recipe is bound") or "recipe unusable"
        return _done("failed", error=f"{source.name}: not written as a note: {reason}")

    recipe_label = f"{prep.record['recipe']}@{prep.record['version']}"
    try:
        outcome = note_output.write_note_output(
            vault, source_rel=orig_registry_path, source_sha256=plan.source_sha256,
            recipe_label=recipe_label, prepared=prep.body, template=binding.to,
        )
    except Exception as e:  # FrontmatterEditError, a bad template, an unwritable folder
        return _done("failed", error=f"{source.name}: could not write its note: {e}")
    sidecar = {"source_sha256": plan.source_sha256, "source_type": source_type,
               "source_path": orig_registry_path}
    if isinstance(conversion, dict):
        sidecar["conversion"] = conversion
    sidecar.update({"preprocess": prep.record, "output": "note", "domain": effective_domain,
                    "note": outcome.note, "note_action": outcome.action})
    _write_sidecar(chunks_dir, sidecar)
    file_result["preprocess"] = prep_summary(prep.record)
    file_result.update(outcome.to_json())
    logger.info("── {}: note {} ({})", source.name, outcome.note, outcome.action)

    if outcome.action == "refused":
        return _done("skipped", error=outcome.reason)
    retired = _retire_replaced_document(plan, effective_domain)
    if retired:
        file_result["retired_document"] = retired
        plan.registered_path.unlink(missing_ok=True)  # the retired document's text; its staging keeps it
    if outcome.action not in ("written", "regenerated"):
        return _done("ok")
    note = vault / outcome.note
    note_result = _ingest_vault_native(
        note, domain=effective_domain, job_id=None, chunk_size=chunk_size,
        set_domain=None, fork=False, adopt=False,
    )
    keep = {k: file_result[k] for k in ("output", "note", "note_action", "candidate", "preprocess",
                                         "retired_document", "numbered_from") if k in file_result}
    return {**note_result, **keep, "filename": source.name, "binary": orig_registry_path}


def _retire_replaced_document(plan: "BinaryPlan", domain: str) -> str | None:
    """A binary ingested as a document before its binding changed to `output: note` (§13.7):
    retire that document so the graph never holds both. Its id, or None when there was none or
    the retirement failed (logged; a later `docs retire` finishes it)."""
    doc_id = plan.existing_meta.get("_artmind_id") if plan.staged_folder is not None else None
    if not doc_id:
        return None
    try:
        from artmind.lifecycle import retire_document

        retire_document(doc_id, domain)
    except Exception as e:
        logger.warning("Could not retire {} after its binding moved to notes: {}; "
                       "run `artmind docs retire` for it", doc_id, e)
        return None
    return doc_id


def _stored_converter(registered_path: Path) -> str | None:
    """The `converter` the last conversion of this document recorded in its
    conversion sidecar, None when there is none (docling, or never converted)."""
    try:
        stored = json.loads((_chunks_dir(registered_path.stem) / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    conversion = stored.get("conversion") if isinstance(stored, dict) else None
    return conversion.get("converter") if isinstance(conversion, dict) else None


def _reextract_converted_binary(
    source: Path,
    plan: BinaryPlan,
    file_result: dict,
    effective_domain: str,
    chunk_size: int,
    orig_registry_path: str,
    t_file_start: float,
) -> dict | None:
    """`--reextract` of an unchanged binary: chunk the markdown the last
    conversion stored and return the file result `extract_kg` needs, as a
    conversion would -- but never call docling and never write the markdown,
    the registry or the source. The version stays (`decide_version` only counts
    a changed body) and so does the identity, so the commit replaces this
    document's graph contribution exactly as for a changed one.

    None when the stored body is not the one the last extraction recorded
    (edited by hand, or a baseline with no hash): re-extracting it would bump
    the version without registering the new body, so the caller converts the
    unchanged source again instead, as for a missing markdown."""
    registered_path = plan.registered_path
    _, body = _parse_md_frontmatter(registered_path.read_text(encoding="utf-8"))
    version_decision = decide_version(body, plan.baseline)
    if version_decision.tier != "metadata_only":
        return None
    if plan.domain_changed:
        # The identity stamp follows the domain, as a note's does; the body
        # (and so the version) stays.
        write_document(registered_path, {**plan.existing_meta, "_domain": effective_domain}, body)
        _register_document(
            effective_domain, registered_path, plan.existing_meta.get("_artmind_id"),
            content_sha256=version_decision.content_sha256,
        )
    chunks = _split_markdown(body, chunk_size)
    chunks_dir = _chunks_dir(registered_path.stem)
    _persist_chunks(chunks, chunks_dir, body=body)
    provenance = {
        "content_sha256": version_decision.content_sha256,
        "source_sha256": plan.source_sha256,
        "source_commit": _vault_current_commit(),
        "ingested_at": datetime.now(_datetime.timezone.utc).isoformat(),
        "source_path": orig_registry_path,
        "source_type": source.suffix.lstrip(".").lower(),
    }
    # No conversion ran, so the record of the one that made this body stays -- and so does the
    # record of the preprocessing that prepared it (no stage runs on a re-extraction).
    try:
        stored = json.loads((chunks_dir / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    stored = stored if isinstance(stored, dict) else {}
    sidecar = {k: provenance[k] for k in _CONVERSION_KEYS}
    for carried in ("conversion", "preprocess"):
        if isinstance(stored.get(carried), dict):
            sidecar[carried] = stored[carried]
    _write_sidecar(chunks_dir, sidecar)
    file_result.update({
        "status": "ok",
        "domain": effective_domain,
        "artmind_id": plan.existing_meta.get("_artmind_id"),
        "version": version_decision.version,
        "sha256": _compute_sha256(registered_path),
        "registered_path": str(registered_path),
        "chunks_dir": str(chunks_dir),
        "chunk_count": len(chunks),
        "tier": "content",
        "reextract": True,
        "provenance": provenance,
    })
    logger.info(
        "── Ingest done in {:.1f}s: {} (re-extract from the stored markdown, v{}) — {} chunk(s)",
        time.monotonic() - t_file_start, source.name, version_decision.version, len(chunks),
    )
    return file_result


# ── knowledge graph helpers ────────────────────────────────────────────────────


def _parse_md_frontmatter(text: str) -> tuple[dict, str]:
    """Return (metadata dict, body text). Metadata is empty if no YAML frontmatter."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    try:
        meta = yaml.safe_load(text[3:end]) or {}
    except Exception:
        meta = {}
    return meta, text[end + 4 :].lstrip("\n")


def _header_path(metadata: dict) -> str:
    """Breadcrumb of the h1–h4 headers the splitter attached to a chunk, e.g.
    'Overview > Fees > Monthly'. Empty when the chunk sits under no heading."""
    parts = [metadata[k] for k in ("h1", "h2", "h3", "h4") if metadata.get(k)]
    return " > ".join(parts)


def _locate_chunk(text: str, piece: str, cursor: int) -> tuple[int, int, int]:
    """Locate a chunk's source span in `text`, at or after `cursor`.

    The markdown header splitter reformats whitespace (it appends trailing
    spaces to headings and collapses blank lines), so a chunk is *not* a verbatim
    substring of the source. We anchor instead on the chunk's first and last
    non-blank lines — which survive that reformatting — and return the span
    running from the first line's start to the last line's end. Returns
    (char_start, char_end, next_cursor); (-1, -1, cursor) when the anchor can't
    be found (e.g. a reattached table header)."""
    lines = [ln.strip() for ln in piece.split("\n") if ln.strip()]
    if not lines:
        return -1, -1, cursor
    first, last = lines[0], lines[-1]
    start = text.find(first, cursor)
    if start == -1:
        start = text.find(first)
    if start == -1:
        return -1, -1, cursor
    end_anchor = text.find(last, start)
    end = end_anchor + len(last) if end_anchor != -1 else start + len(first)
    return start, end, end


def _verbatim_span(text: str, piece: str, cursor: int) -> tuple[str, int]:
    """`piece` as it stands in `text` -- the source span `_locate_chunk` finds,
    when it holds the same characters once whitespace is ignored; `piece`
    itself otherwise (an anchor not found, or found in the wrong place) --
    and the cursor to search on from."""
    start, end, next_cursor = _locate_chunk(text, piece, cursor)
    if start == -1:
        return piece, next_cursor
    span = text[start:end]
    squash = lambda s: re.sub(r"\s+", "", s)
    return (span if squash(span) == squash(piece) else piece), next_cursor


def _split_markdown(text: str, chunk_size: int) -> list[dict]:
    """Split markdown into chunks carrying block-level provenance.

    Returns dicts ``{text, char_start, char_end, header_path, block_hash}``.
    ``char_start``/``char_end`` mark the chunk's span in the source body,
    anchored on its first and last non-blank lines (see ``_locate_chunk``). A
    chunk's text is that span verbatim -- blank lines and indentation kept --
    plus a reattached table header (``_verbatim_span``; the header splitter's
    own whitespace-rewritten text only where the span cannot be matched).
    ``block_hash`` is a content hash over the final chunk text, stable across
    re-ingest — the key A4's delta classifier keys on.
    """
    # Imported lazily: langchain-text-splitters ships only in the optional
    # `[ingest]` extra, so a core-only install can still import artmind.ingest.
    from langchain_text_splitters import (
        MarkdownHeaderTextSplitter,
        RecursiveCharacterTextSplitter,
    )

    header_splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=[
            ("#", "h1"),
            ("##", "h2"),
            ("###", "h3"),
            ("####", "h4"),
        ],
        strip_headers=False,
    )
    char_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=0,
        separators=["\n\n", "\n", " "],
    )
    chunks: list[dict] = []

    def _emit(pieces: list[str], header_path: str, cursor: int) -> int:
        # The splitters rewrite whitespace (blank lines become "  \n", lines
        # lose their indentation), which glues a table to the line before it
        # and unnests a list item's callout. Each piece is replaced by its
        # span in `text`, verbatim, then table headers are carried and
        # reattached on those, and the final pieces located again for their
        # offsets (reattachment only prepends to `text`).
        start_cursor = cursor
        verbatim = []
        for piece in pieces:
            span, cursor = _verbatim_span(text, piece, cursor)
            verbatim.append(span)
        pieces = _carry_trailing_table_headers(verbatim)
        cursor = start_cursor
        located = [(0, 0)] * len(pieces)
        for i, piece in enumerate(pieces):
            start, end, cursor = _locate_chunk(text, piece, cursor)
            located[i] = (start, end)
        for (start, end), final_text in zip(located, _reattach_table_headers(pieces)):
            chunks.append(
                {
                    "text": final_text,
                    "char_start": start,
                    "char_end": end,
                    "header_path": header_path,
                    "block_hash": sha1(final_text.encode("utf-8")).hexdigest(),
                }
            )
        return cursor

    header_docs = header_splitter.split_text(text)
    cursor = 0
    # Consecutive sections are packed into one chunk while they fit `chunk_size`:
    # a contract or deck has a heading every few lines, and one chunk per heading
    # gave chunks of a lone heading -- three LLM calls each, with nothing to
    # extract and no neighbouring text to name things by. A packed chunk carries
    # the breadcrumb of the section it starts in. A section larger than
    # `chunk_size` is split on its own, as before.
    packed: list[str] = []
    packed_path = ""

    def _flush(cursor: int) -> int:
        nonlocal packed
        if packed:
            cursor = _emit(["\n\n".join(packed)], packed_path, cursor)
            packed = []
        return cursor

    for doc in header_docs:
        content = doc.page_content.strip()
        if not content:
            continue
        header_path = _header_path(doc.metadata)
        if len(content) > chunk_size:
            cursor = _flush(cursor)
            pieces = [c.strip() for c in char_splitter.split_text(content) if c.strip()]
            cursor = _emit(pieces, header_path, cursor)
            continue
        if packed and len("\n\n".join([*packed, content])) > chunk_size:
            cursor = _flush(cursor)
        if not packed:
            packed_path = header_path
        packed.append(content)
    cursor = _flush(cursor)
    if not chunks:
        pieces = [c.strip() for c in char_splitter.split_text(text) if c.strip()]
        _emit(pieces, "", 0)
    return chunks


#: Key in `chunks_meta.json` naming the note body the cache was split from
#: (`compute_content_sha256`). Every other key is a zero-padded sequence.
CHUNK_CACHE_BODY_KEY = "_body_sha256"


def _persist_chunks(chunks: list[dict], chunks_dir: Path, body: str | None = None) -> None:
    """Write each chunk's text to ``chunk_NNN.md`` and a parallel
    ``chunks_meta.json`` sidecar holding block-level provenance (source offsets,
    header breadcrumb, content hash) keyed by zero-padded sequence.

    `body`, the markdown body the chunks were split from, is recorded as
    ``_body_sha256`` so `extract_kg` can tell a cache that no longer matches
    its note (a merge took the note from one side and this folder from the
    other) from a current one."""
    chunks_dir.mkdir(parents=True, exist_ok=True)
    for stale in chunks_dir.glob("chunk_*.md"):
        stale.unlink()
    meta: dict = {}
    if body is not None:
        meta[CHUNK_CACHE_BODY_KEY] = compute_content_sha256(body)
    for i, chunk in enumerate(chunks, start=1):
        (chunks_dir / f"chunk_{i:03d}.md").write_text(chunk["text"], encoding="utf-8")
        meta[f"{i:03d}"] = {
            "char_start": chunk["char_start"],
            "char_end": chunk["char_end"],
            "header_path": chunk["header_path"],
            "block_hash": chunk["block_hash"],
        }
    (chunks_dir / "chunks_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _note_extraction_sha(source: Path, view, body: str) -> str:
    """The key of `extract_kg`'s chunk cache and `kg_chunk_status` rows for a vault note. A note with
    no resolved image: its file hash. Otherwise the file hash, the view's hash (the images) and the
    extraction body's hash, so a changed or newly described image starts a fresh extraction."""
    file_sha = _compute_sha256(source)
    if view is None or not view.images:
        return file_sha
    body_sha = sha256(body.encode("utf-8")).hexdigest()
    return sha256(f"{file_sha}:{view.content_sha256}:{body_sha}".encode("utf-8")).hexdigest()


def _note_extraction_body(md_file: Path, domain: str | None) -> str:
    """The body extraction reads for `md_file`: a vault note's body with its embedded images'
    cached descriptions spliced in (`note_view`), else the plain body. Never calls a model."""
    _, body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
    if not _is_vault_native_markdown(md_file):
        return body
    from artmind.note_view import note_view

    return note_view(body, md_file, domain).extraction_body()


def _chunk_cache_matches(chunks_dir: Path, body: str, chunk_size: int) -> bool:
    """Whether the chunk cache in `chunks_dir` was split from `body`.

    A cache stamped with `_body_sha256` is judged by that stamp and by having
    every chunk file it lists. An unstamped one (written before the stamp) is
    judged by splitting `body` again and comparing chunk for chunk."""
    try:
        meta = json.loads((chunks_dir / "chunks_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    on_disk = sorted(chunks_dir.glob("chunk_*.md"))
    if not on_disk:
        return False
    if isinstance(meta, dict) and CHUNK_CACHE_BODY_KEY in meta:
        listed = sorted(k for k in meta if k != CHUNK_CACHE_BODY_KEY)
        return (
            meta[CHUNK_CACHE_BODY_KEY] == compute_content_sha256(body)
            and listed == [f.stem.removeprefix("chunk_") for f in on_disk]
        )
    fresh = _split_markdown(body, chunk_size)
    if len(fresh) != len(on_disk):
        return False
    try:
        return all(
            (chunks_dir / f"chunk_{i:03d}.md").read_text(encoding="utf-8") == chunk["text"]
            for i, chunk in enumerate(fresh, start=1)
        )
    except OSError:
        return False


def _llm_extract(step_name: str, model: str, prompt: str, debug_dir: Path) -> tuple[list, bool]:
    """One LLM step. An answer still cut off after the retry with more output
    room raises `TruncatedAnswer`, which `_process_chunk` answers by splitting
    the chunk (`_extract_splitting`)."""
    return _llm_extract_shared(step_name, model, prompt, debug_dir=debug_dir, raise_on_truncation=True)


def _summary_llm(step: str, model: str, prompt: str, debug_dir: Path):
    """One summary-tree call (spec 2026-11-01 §1.2): the parsed JSON answer, or None.
    Never raises for a provider error -- a summary is a retrieval aid, not a fact,
    and never fails the file. The seam tests stub (conftest `_stub_summary_llm`)."""
    try:
        answer, ok = _llm_extract_shared(step, model, prompt, debug_dir=debug_dir)
    except Exception as e:
        logger.warning("Summary call {} failed: {}", step, e)
        return None
    return answer if ok else None


def _read_summaries(doc_kg_dir: Path) -> dict | None:
    path = Path(doc_kg_dir) / summary_tree.SUMMARIES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _summarise_chunks(chunks: list[dict], *, schema: dict, title: str | None, model: str,
                      prior: dict | None, debug_dir: Path, max_workers: int | None,
                      location: str | None = None) -> tuple[dict, list[str]]:
    """The summary tree for one document's staged chunks (`chunks.json` rows). A
    `summaries: false` schema makes no call (spec 2026-12-19 §3)."""
    from artmind.schema_validate import summaries_enabled

    if not summaries_enabled(schema):
        return summary_build.disabled(), []
    return summary_build.build(
        [{"id": c["id"], "text": c.get("text") or "", "header_path": c.get("header_path")} for c in chunks],
        schema=schema, title=title, model=model, prior=prior,
        ask=lambda step, prompt: _summary_llm(step, model, prompt, debug_dir),
        workers=_resolve_ingest_workers(max(len(chunks), 1), max_workers),
        location=location,
    )


# ── document context: one summary per document (spec 2026-10-25) ───────────

#: The staging sidecar that holds the document's summary and its cache key.
DOCUMENT_CONTEXT_FILE = "document_context.json"


def _read_document_context(doc_kg_dir: Path) -> dict | None:
    """The staged summary sidecar, or None when absent or unreadable.

    The sidecar is committed, so it may have been written by hand or by another
    machine: its summary and identifiers go through the same normalisation as a
    fresh answer (`dc.parse_summary`: one line each, capped) before any prompt
    sees them, so a newline in it cannot add a line to the context block."""
    try:
        data = json.loads((doc_kg_dir / DOCUMENT_CONTEXT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _has_context_shape(data):
        return data if isinstance(data, dict) else None
    summary, identifiers = dc.parse_summary(data)
    return {**data, "summary": summary, "identifiers": identifiers}


def _has_context_shape(data: object) -> bool:
    """Whether `data` has a usable sidecar's shape, whatever its key: a non-empty
    string summary and a list of string identifiers."""
    return (
        isinstance(data, dict)
        and isinstance(data.get("summary"), str) and bool(data["summary"].strip())
        and isinstance(data.get("identifiers"), list)
        and all(isinstance(i, str) for i in data["identifiers"])
    )


def _valid_context(data: object, key: str) -> bool:
    """Whether `data` is a usable sidecar for `key`: right key and the right shape.
    Anything else is regenerated."""
    return isinstance(data, dict) and data.get("key") == key and _has_context_shape(data)


def with_document_context(block: str, text: str) -> str:
    """`text` as the prompt builders take it: the context block in front, if any."""
    return f"{block}\n\n{text}" if block else text


def _summarise_document(
    *,
    doc_kg_dir: Path,
    key: str,
    schema: dict,
    sample: Callable[[], str],
    focus: str,
    model: str,
    debug_dir: Path,
    persist: bool = True,
) -> dict | None:
    """The document's summary, from the sidecar when its key matches, else one
    call. Returns {"key", "summary",
    "identifiers"} or None when the call fails or answers something unusable; a
    failure is logged and never fails the file (spec §4): the chunks then extract
    with metadata and outline only. With `persist=False` a new summary is not
    written: `extract_kg` writes it with the staging swap, so a refused
    extraction leaves the folder as it was."""
    cached = _read_document_context(doc_kg_dir)
    if _valid_context(cached, key):
        return cached
    prompt = dc.summary_prompt(schema, sample(), focus=focus)
    parsed = None
    for _attempt in range(2):
        try:
            answer, ok = _llm_extract("document_summary", model, prompt, debug_dir)
        except Exception as e:  # a TruncatedAnswer or a provider error
            logger.warning(
                "Document summary unavailable for {} ({}); chunks extract with metadata and outline only",
                doc_kg_dir.name, e,
            )
            return None
        parsed = dc.parse_summary(answer) if ok else None
        if parsed is not None and parsed[0]:
            break
        parsed = None
    if parsed is None:
        logger.warning(
            "Document summary unusable for {}; chunks extract with metadata and outline only", doc_kg_dir.name,
        )
        return None
    summary, identifiers = parsed
    data = {"key": key, "summary": summary, "identifiers": identifiers}
    logger.debug("Document summary for {}: {}", doc_kg_dir.name, summary)
    if not persist:
        return data
    try:
        write_staging(doc_kg_dir, {DOCUMENT_CONTEXT_FILE: data}, default=None)
    except OSError as e:  # the chunks still get the summary; only the cache is lost
        logger.warning("Could not cache the document summary for {} ({})", doc_kg_dir.name, e)
    return data


def _llm_debug_dir(doc_kg_dir: Path) -> Path:
    """Where a failed or cut-off step's raw answer (`debug_<step>.txt`) goes for
    the document staged at `doc_kg_dir`: under LOGS_DIR, mirroring its
    `<domain>/<folder>`. Never the staging folder itself -- Obsidian Git commits
    that, and a raw answer is neither staging nor something to version."""
    path = LOGS_DIR / "extraction-debug" / doc_kg_dir.parent.name / doc_kg_dir.name
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:  # a debug copy is never a reason to stop
        logger.debug("No debug folder for {}: {}", doc_kg_dir.name, e)
    return path


def _save_debug(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    logger.debug("Raw LLM response saved for debugging: {}", path.name)


#: What an extracted entity must carry for the later steps and the graph to use
#: it. An item missing one is dropped (and logged), never allowed to fail the
#: chunk. `type` is not here: the graph stores it only when present
#: (`observations.build_observation`), so an entity without one is still a fact.
REQUIRED_ENTITY_FIELDS = ("id", "name", "entity_class")


def _filter_valid_items(
    items: list, seq: int, step_name: str, required_key: str | tuple[str, ...] | None = None
) -> list:
    """Drop what an LLM occasionally mixes into otherwise-valid JSON output:
    non-dict items, and items lacking `required_key` (one name or several; a
    missing, null or blank value counts as lacking)."""
    required = (required_key,) if isinstance(required_key, str) else tuple(required_key or ())

    def missing(item) -> list[str]:
        return [
            k for k in required
            if item.get(k) is None or (isinstance(item.get(k), str) and not item[k].strip())
        ]

    valid, lacking = [], {}
    for item in items:
        if not isinstance(item, dict):
            lacking.setdefault("(not an object)", 0)
            lacking["(not an object)"] += 1
            continue
        absent = missing(item)
        if absent:
            for key in absent:
                lacking[key] = lacking.get(key, 0) + 1
            continue
        valid.append(item)
    dropped = len(items) - len(valid)
    if dropped:
        logger.warning(
            "  Chunk {} — dropped {} malformed {} item(s) from LLM output (missing: {})",
            seq, dropped, step_name, ", ".join(f"{k} x{n}" for k, n in sorted(lacking.items())),
        )
    return valid


def _normalised(text: str) -> str:
    return " ".join(text.split()).casefold()


def _drop_context_echo(items: list, block: str, passage: str, seq: int, step_name: str) -> int:
    """Remove a `context` quote (an item's own, or one inside its `properties`)
    that the model copied from the document-context block: found in `block` but
    not in `passage`. The block is there for naming only; a quote is evidence,
    and evidence must come from the chunk's own text. Mutates `items`; returns
    how many quotes it removed."""
    if not block:
        return 0
    in_block, in_passage = _normalised(block), _normalised(passage)
    removed = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        for holder in (item, item.get("properties")):
            if not isinstance(holder, dict) or not isinstance(holder.get("context"), str):
                continue
            quote = _normalised(holder["context"])[:120]
            if quote and quote in in_block and quote not in in_passage:
                del holder["context"]
                removed += 1
    if removed:
        logger.warning(
            "  Chunk {} — dropped {} {} context quote(s) copied from the document context, not the passage",
            seq, removed, step_name,
        )
    return removed


#: A chunk under this many characters is not split further after a cut-off answer.
_MIN_SPLIT_CHARS = 400
#: How many times a chunk may be halved (up to 2**depth pieces).
_MAX_SPLIT_DEPTH = 3


def _split_chunk_text(text: str) -> list[str]:
    """Halve `text` for a step whose answer was cut off: `[first, second]`, or
    `[]` when it is too small to split. Prefers a paragraph boundary near the
    middle, else a line boundary (a table splits between rows, and the second
    half gets the table's header and separator rows repeated), else a space --
    each first within the middle half, so a halving does halve; only text with
    no boundary there at all is cut at the nearest boundary further out."""
    if len(text) < _MIN_SPLIT_CHARS:
        return []
    middle = len(text) / 2

    def nearest(sep: str, lo: float, hi: float) -> int | None:
        hits = [
            m.start() for m in re.finditer(re.escape(sep), text)
            if lo * len(text) <= m.start() <= hi * len(text)
        ]
        return min(hits, key=lambda h: abs(h - middle)) if hits else None

    for sep, lo, hi in (
        ("\n\n", 0.25, 0.75), ("\n", 0.25, 0.75), (" ", 0.25, 0.75),
        ("\n", 0.0, 1.0), (" ", 0.0, 1.0),
    ):
        at = nearest(sep, lo, hi)
        if at is not None:
            first, second = text[:at].rstrip("\n"), text[at + len(sep):].lstrip("\n")
            if first.strip() and second.strip():
                return _reattach_table_headers([first, second])
    return []


def _extract_splitting(label: str, text: str, run, merge, depth: int = 0) -> tuple[list, bool]:
    """`run(text, label)` for one LLM step; if its answer is cut off even after
    the retry with more output room, halve `text` and run each half (recursively,
    up to `_MAX_SPLIT_DEPTH`), then `merge([(piece_no, items), ...])`. A half
    that still fails fails the step."""
    try:
        return run(text, label)
    except TruncatedAnswer:
        pieces = _split_chunk_text(text) if depth < _MAX_SPLIT_DEPTH else []
        if not pieces:
            logger.error("  {} answer cut off and the text cannot be split further", label)
            return [], False
        logger.warning("  {} answer cut off -- splitting the text into {} pieces", label, len(pieces))
        parts = []
        for number, piece in enumerate(pieces, start=1):
            items, ok = _extract_splitting(f"{label}_p{number}", piece, run, merge, depth + 1)
            if not ok:
                return [], False
            parts.append((number, items))
        return merge(parts), True


def _merge_property_pieces(parts: list[tuple[int, list]]) -> list:
    """One entry per entity id, its `properties` objects combined across pieces."""
    merged: dict = {}
    loose: list = []
    for _, items in parts:
        for item in items:
            if not isinstance(item, dict) or "id" not in item:
                loose.append(item)
                continue
            into = merged.setdefault(item["id"], {**item, "properties": {}})
            if isinstance(item.get("properties"), dict):
                into["properties"].update(item["properties"])
    return [*merged.values(), *loose]


def _rewrite_entity_ids(
    entities: list[dict], chunk_id: str
) -> tuple[list[dict], dict[str, str]]:
    """Prefix every entity id with chunk_id; return (rewritten_entities, old→new id map)."""
    id_map: dict[str, str] = {}
    rewritten = []
    for e in entities:
        old_id = e["id"]
        new_id = f"{chunk_id}_{old_id}"
        id_map[old_id] = new_id
        rewritten.append({**e, "id": new_id})
    return rewritten, id_map


def _rewrite_ref_ids(
    items: list[dict], id_map: dict[str, str], *fields: str
) -> list[dict]:
    """Rewrite id fields in a list of dicts using the given id_map."""
    result = []
    for item in items:
        item = dict(item)
        for field in fields:
            if field in item:
                item[field] = id_map.get(item[field], item[field])
        result.append(item)
    return result


# ── neo4j helpers ─────────────────────────────────────────────────────────────


def _sanitize_label(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", s.strip()).upper() or "UNKNOWN"


# The rel_types an extractor may never mint (SUPERSEDES, EXTRACTED_FROM, PRIOR_STATE,
# RELATES_TO, ASSERTS_RELATION, AGGREGATES) and why PART_OF is not among them are
# documented where the list lives, `schema_validate.RESERVED_REL_TYPES`: a schema
# that asks the model for one is warned about at `domains validate` and at the start
# of an extraction, and the write loop below drops the edge.
from artmind.schema_validate import (  # noqa: E402
    RESERVED_REL_TYPES, graph_extraction_enabled, reserved_relationship_warnings,
)


def _neo4j_value(key, value):
    """Convert a value to a Neo4j-compatible type, or `None` to drop it.

    Nested objects are **dropped with a warning** rather than JSON-encoded —
    the dict->JSON branch this used to have is gone (Phase 4): it survived
    only for the old per-type relationship properties, which carried
    arbitrary extracted fields; `ASSERTS_RELATION`/`RELATES_TO` now carry a
    fixed, known-scalar property set (`rel_type`/`doc_id`/`chunk_id` and the
    aggregate's own `observation_count`/`chunk_ids`/`doc_ids`), so nothing
    left needs it. Same discipline as `observations.flatten_domain_props`:
    properties flatten or they don't exist, everywhere, not just on
    observations. A JSON blob is unqueryable, unmergeable by shape, and
    invisible to the property-key hygiene the scorecard tracks.
    """
    if isinstance(value, dict):
        from artmind.observations import measure_value

        measure = measure_value(value)
        if measure is not None:
            logger.debug("Neo4j: flattened measure object for {!r} to {!r}", key, measure)
            return measure
        logger.warning("Neo4j: dropped nested-object property {!r} (JSON blobs are forbidden)", key)
        return None
    if isinstance(value, list):
        flat = [v for v in value if not isinstance(v, (dict, list))]
        if len(flat) != len(value):
            logger.warning(
                "Neo4j: dropped {} nested item(s) from list property {!r}",
                len(value) - len(flat), key,
            )
        return flat
    return value


def _flatten_props(props: dict) -> dict:
    """Flatten a props dict to Neo4j-compatible types, dropping empty values."""
    result = {}
    for k, v in props.items():
        if v is None or v == "" or v == []:
            continue
        flattened = _neo4j_value(k, v)
        if flattened is None or flattened == []:
            continue
        result[k] = flattened
    return result


def strip_embeddings(chunk: dict) -> dict:
    """A copy of `chunk` with its vector removed, for persisting to disk.

    An embedding is a pure function of (text, embedding model) -- derived,
    deterministic, and free to recompute locally. KG staging is committed to
    git (docs/vault.md), and a vector changes completely when one word of its
    text changes, so it cannot be delta-compressed: ten versions of one
    chunks.json cost 60 KB of git objects with embeddings and 20 KB without.

    Returns a copy so the in-memory chunk keeps its vector -- the same run
    still writes it to the graph.
    """
    if "embedding" not in chunk:
        return chunk
    return {k: v for k, v in chunk.items() if k != "embedding"}


def write_staging(doc_kg_dir: Path, documents: dict[str, object], *, default=None) -> None:
    """Write a staging folder's JSON files as one atomic swap (spec
    2026-09-26 §5 R2), so an Obsidian Git auto-commit can never capture a
    new document.json beside an old observations.json. Other entries in the
    folder (chunk cache, sidecar) are carried over unchanged.

    Format is exactly the historical one -- `indent=2, ensure_ascii=False`,
    no trailing newline -- because `vault sync` compares chunks.json bytes."""
    from artmind.atomic_dir import write_dir_atomic

    write_dir_atomic(
        doc_kg_dir,
        {
            name: json.dumps(obj, indent=2, ensure_ascii=False, default=default)
            for name, obj in documents.items()
        },
    )






# Properties never tracked in the per-document provenance ledger (A1e): fixed
# identity keys and internal machinery. Everything else an ingest asserts
# (description, type, aliases, context, and domain properties) is accretive and
# therefore attributable to the document(s) that contributed it.
_UNTRACKED_PROP_KEYS = frozenset(
    {"name", "entity_class", "domain", "id", "embedding", "name_embedding", "_prop_sources"}
)
# Ledger key for a value that predates the ledger (or has no known source): its
# contribution can never be attributed to a document, so purge must never drop
# it. Seeded once, on the first ledgered touch of a pre-A1e entity.
_LEGACY_SOURCE = "__legacy__"








def _ensure_neo4j_schema(session, embedding_dim: int = 768) -> None:
    _setup_neo4j(session, embedding_dim)




def entity_embedding_text(name: str, description: str | None) -> str:
    """Text embedded for an entity — name plus description when available."""
    return f"{name}: {description}" if description else name


def embed_missing_entity_embeddings(
    session, domain: str, embed_model: str, keys: list | None = None
) -> int:
    """The post-commit embed sweep.

    Matches on ``embedding IS NULL OR embedding_stale`` or an ``_embed_key``
    that is missing or differs from the current model/prefix key, and clears
    the flag and records the key as it writes. Runs **after** the commit, outside any transaction, because it
    calls the embedding service — which is exactly why the rebuild cannot do
    this itself and marks `embedding_stale` instead.

    **It never nulls an embedding.** A null embedding is absent from the
    `entity_embedding` vector index, which makes the entity invisible to
    `entity-resolve`'s vector leg rather than merely less accurate. A stale
    embedding still finds the entity; a null one deletes it from semantic
    search. So a failure here skips that entity and leaves the flag set for
    the next sweep.

    Scoped to `keys` when given — an incremental ingest sweeps only what it
    dirtied, not the whole domain.
    """
    scope = ""
    params: dict = {"domain": domain, "embed_key": _extraction.embed_key(embed_model)}
    if keys:
        scope = " AND e.key IN $keys"
        params["keys"] = [k if isinstance(k, str) else "|".join(k) for k in keys]

    # Two vectors per entity: `embedding` (name + description) and
    # `name_embedding` (name + short aliases, for the per-name lookup). Each is
    # selected on its own staleness; `_name_embed_key` = embed key + ':' +
    # `_name_src`, so a changed alias list or model re-embeds the name.
    rows = session.run(
        f"""
        MATCH (e:Entity)
        WHERE (e._domain = $domain OR e._domain STARTS WITH ($domain + '.'))
          AND e.name IS NOT NULL
          AND (e.embedding IS NULL OR e.embedding_stale OR e._embed_key IS NULL OR e._embed_key <> $embed_key
               OR e.name_embedding IS NULL OR e._name_embed_key IS NULL
               OR e._name_embed_key <> ($embed_key + ':' + coalesce(e._name_src, ''))){scope}
        RETURN e._id AS id, e.name AS name, e.description AS description, e.aliases AS aliases,
               e._name_src AS name_src,
               (e.embedding IS NULL OR e.embedding_stale OR e._embed_key IS NULL
                OR e._embed_key <> $embed_key) AS needs_main
        """,
        **params,
    ).data()

    # One embedding call per vector, sequentially -- for a full-vault ingest's
    # sweep (hundreds of entities after a full_rebuild) that's the other half
    # of the "went silent for minutes" symptom the projection rebuild's own
    # progress log now covers (projection.rebuild): this loop had exactly the
    # same gap, just calling an embedding service instead of running Cypher.
    # Same threshold, same reasoning -- skip it entirely for a sweep small
    # enough to finish before a progress line would be worth anything.
    total = len(rows)
    log_every = 50
    t0 = time.monotonic()
    cache = _entity_embedding_cache()
    embed = lambda text: _extraction.embed_document(embed_model, text)  # noqa: E731

    count, failed = 0, 0
    for i, row in enumerate(rows, start=1):
        if row.get("needs_main", True):
            try:
                embedding = embed(entity_embedding_text(row["name"], row.get("description")))
            except Exception as e:
                failed += 1
                logger.warning("Entity embedding failed for {!r}: {}", row["name"], e)
                continue
            # Written together with clearing the flag, so an entity is never left
            # claiming to be fresh while holding an old vector.
            session.run(
                "MATCH (e:Entity {_id: $id}) SET e.embedding = $embedding, "
                "e.embedding_stale = false, e._embed_key = $embed_key",
                id=row["id"],
                embedding=embedding,
                embed_key=params["embed_key"],
            )
            count += 1
        _embed_entity_name(session, row, params["embed_key"], cache, embed)

        if total >= log_every and i % log_every == 0 and i < total:
            elapsed = time.monotonic() - t0
            rate = i / elapsed if elapsed > 0 else 0
            remaining = (total - i) / rate if rate > 0 else None
            eta = f", ~{remaining:.0f}s left" if remaining is not None else ""
            logger.info(
                "Embed sweep: {}/{} entity node(s) ({:.0f}%) in {:.0f}s{}",
                i, total, 100 * i / total, elapsed, eta,
            )
    if cache is not None:
        cache.close()
    if count or failed:
        logger.info(
            "Embed sweep: {} entity node(s) embedded, {} skipped (still marked stale)",
            count, failed,
        )
    return count


def _entity_embedding_cache():
    """The machine's embedding cache, or None when it cannot be opened."""
    try:
        from artmind.embedding_cache import EmbeddingCache

        return EmbeddingCache()
    except Exception:
        return None


def _embed_entity_name(session, row: dict, embed_key: str, cache, embed) -> bool:
    """Write `name_embedding` for one sweep row. A failure is logged and skipped:
    the entity keeps its old name vector (or none) and the next sweep retries."""
    from artmind.embedding_cache import cached_embed
    from artmind.projection import name_embedding_text, name_source

    name_src = row.get("name_src") or name_source(row["name"], row.get("aliases"))
    text = name_embedding_text(row["name"], row.get("aliases"))
    try:
        vector = cached_embed(cache, embed_key, text, embed)
    except Exception as e:
        logger.warning("Entity name embedding failed for {!r}: {}", row["name"], e)
        return False
    if not vector:
        return False
    session.run(
        "MATCH (e:Entity {_id: $id}) SET e.name_embedding = $vector, e._name_embed_key = $name_key",
        id=row["id"], vector=vector, name_key=f"{embed_key}:{name_src}",
    )
    return True


def embed_entities_backfill(domain: str) -> dict:
    """Backfill embeddings for all entities in a domain that lack one or are stale."""
    from artmind.graph_query import neo4j_session

    env = load_env()
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
    with neo4j_session() as session:
        embedded = embed_missing_entity_embeddings(session, domain, embed_model)
    return {"domain": domain, "entities_embedded": embedded}


def _summary_calls_needed(chunks: list[dict], prior: dict | None, model: str) -> int:
    """How many calls `_summarise_chunks` would make (a reduce counts as one)."""
    prior_keys = {c.get("chunk_id"): c.get("key") for c in (prior or {}).get("chunks") or [] if isinstance(c, dict)}
    work = [c for c in chunks if str(c.get("text") or "").strip()]
    keys = [summary_tree.chunk_key(model, c["text"]) for c in work]
    calls = sum(1 for c, k in zip(work, keys) if prior_keys.get(c["id"]) != k)
    doc = (prior or {}).get("document") or {}
    if len(work) > 1 and doc.get("key") != summary_tree.document_key(model, keys):
        calls += 1
    return calls


def summarise_staged(domain: str | None = None, match: str | None = None, dry_run: bool = False,
                     max_workers: int | None = None) -> dict:
    """`ingest summarise` (spec 2026-11-01 §1.3): build missing or outdated
    summaries for already-staged documents, write `summaries.json`, commit each
    changed folder and let the commit's sweep embed them. Resumable."""
    import fnmatch

    from artmind.temporal import load_schema

    model = resolve_llm_model(load_env())
    out = {"documents": 0, "calls": 0, "summarised": 0, "up_to_date": 0, "failed_chunks": 0,
           "dry_run": dry_run, "domains": {}}
    pending: list[dict] = []  # documents with summary work: {"id", "name", "domain"}
    domains = [domain] if domain else sorted(p.name for p in Path(KG_DIR).iterdir() if p.is_dir()) \
        if Path(KG_DIR).exists() else []
    for name in domains:
        root = Path(KG_DIR) / name
        if not root.is_dir():
            continue
        schema = load_schema(name, schemas_dir=DOMAIN_SCHEMAS_DIR)
        per = {"documents": 0, "calls": 0}
        from artmind.schema_validate import summaries_enabled

        if not summaries_enabled(schema):
            per["skipped"] = "summaries: false"
            out["domains"][name] = per
            continue
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            if folder.name.startswith("table__") or (match and not fnmatch.fnmatch(folder.name, match)):
                continue
            try:
                chunks = json.loads((folder / "chunks.json").read_text(encoding="utf-8"))
                document = json.loads((folder / "document.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not chunks or not isinstance(document, dict):
                continue
            prior = _read_summaries(folder)
            calls = _summary_calls_needed(chunks, prior, model)
            out["documents"] += 1
            per["documents"] += 1
            if calls == 0:
                out["up_to_date"] += 1
                continue
            out["calls"] += calls
            per["calls"] += calls
            pending.append({"id": document.get("id"), "name": document.get("name") or folder.name,
                            "domain": name, "calls": calls})
            if dry_run:
                continue
            source_path = document.get("source_path")
            doc_location = str(Path(source_path).parent) if source_path else None
            data, failed = _summarise_chunks(
                chunks, schema=schema, title=document.get("title") or document.get("name"), model=model,
                prior=prior, debug_dir=_llm_debug_dir(folder), max_workers=max_workers,
                location=doc_location,
            )
            write_staging(folder, {summary_tree.SUMMARIES_FILE: data})
            out["failed_chunks"] += len(failed)
            if commit_to_graph(folder, name):
                out["summarised"] += 1
        out["domains"][name] = per
    out["effect"] = _summarise_effect(pending, model)
    return out


def _summarise_effect(pending: list[dict], model: str) -> dict:
    """The `effect` of summarising the `pending` documents (those with work to do).

    It comes from the call count taken before any call, so a dry run and the real
    run report the same plan; a chunk that later fails is in `failed_chunks`.
    """
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching

    calls = sum(p["calls"] for p in pending)
    domains = sorted({p["domain"] for p in pending})
    return Effect(
        summary=(f"Summarise {len(pending)} staged document(s) ({calls} LLM call(s)); "
                 "every chunk's text goes to the configured provider once."),
        changes=[Change("summary_write", len(pending), [p["name"] for p in pending])] if pending else [],
        stale_topics=topics_touching(doc_ids=[p["id"] for p in pending if p["id"]],
                                     doc_names=[p["name"] for p in pending]),
        llm_calls=calls,
        llm_model=model if calls else None,
        reversible=False,
        travels=True,
        records=[vault_ref(RELATIVE.kg_dir / d) for d in domains],
    ).to_json()


def _retract_prior_version(
    tx, domain: str, doc_id: str, *, retired_by: str, retired_at: str | None = None,
) -> dict:
    """Move everything the previous version of ``doc_id`` asserted out of
    ``latest`` — the version/status transition that replaces the old
    hard-retraction.

    Assertion-time only, and carried entirely by a **label swap**
    (`:Observation` -> `:ObservationHistory`, `:DocChunk` -> `:DocChunkHistory`)
    rather than a status property: a demoted node keeps the valid-time window
    it always had, stays queryable by asking for it (see `entity_history`), and
    the label swap is what structurally drops it out of `passage_text_ft` /
    `passage_embedding` / every projection query — no predicate to forget, no
    index to filter. Nothing is deleted, so provenance survives a re-ingest.
    Chunks used to be `DETACH DELETE`d here; they are relabelled instead.

    **No entity GC happens here.** Which entities should now disappear is the
    projection's business, decided by the zero-latest-observations rule over
    the affected keys. Doing it here is how the old code ended up with three
    competing, silently-failing GC mechanisms.

    **No edge retraction happens here either.** `RELATES_TO` aggregate edges
    are entirely derived from `ASSERTS_RELATION` observation edges, which
    themselves live on `:Observation` nodes — relabelling a document's
    observations to `:ObservationHistory` makes their `ASSERTS_RELATION` edges
    structurally invisible to the next rebuild's aggregation query, and the
    affected-key rebuild (which already includes every key this document's
    observations touch) recomputes the aggregate edges from scratch. Nothing
    here has to know an edge existed.

    Record time (spec 2026-11-15 §6.1): every node moved gets `_retired_at`
    (`retired_at`, UTC; default now) and `_retired_by` -- `version:<n>` from a
    commit of version n, `removed` from `retract_document`. A node the commit
    writes again is revived and loses both (`_merge_relabeled`).

    Runs inside the caller's transaction.
    """
    result = {"observations_demoted": 0, "chunks": 0, "passages": 0}
    stamp = {"now": retired_at or _record_now(), "by": retired_by}

    rec = tx.run(
        """
        MATCH (o:Observation {doc_id: $doc_id})
        REMOVE o:Observation SET o:ObservationHistory, o._retired_at = $now, o._retired_by = $by
        RETURN count(o) AS n
        """,
        doc_id=doc_id, **stamp,
    ).single()
    result["observations_demoted"] = int(rec["n"]) if rec else 0

    rec = tx.run(
        """
        MATCH (c:DocChunk {doc_id: $doc_id})
        REMOVE c:DocChunk SET c:DocChunkHistory, c._retired_at = $now, c._retired_by = $by
        RETURN count(c) AS n
        """,
        doc_id=doc_id, **stamp,
    ).single()
    result["chunks"] = int(rec["n"]) if rec else 0

    rec = tx.run(
        """
        MATCH (p:DocPassage {doc_id: $doc_id})
        REMOVE p:DocPassage SET p:DocPassageHistory, p._retired_at = $now, p._retired_by = $by
        RETURN count(p) AS n
        """,
        doc_id=doc_id, **stamp,
    ).single()
    result["passages"] = int(rec["n"]) if rec else 0

    rec = tx.run(
        """
        MATCH (s:DocSummary {doc_id: $doc_id})
        REMOVE s:DocSummary SET s:DocSummaryHistory, s._retired_at = $now, s._retired_by = $by
        RETURN count(s) AS n
        """,
        doc_id=doc_id, **stamp,
    ).single()
    result["summaries"] = int(rec["n"]) if rec else 0
    return result


def retract_document(doc_id: str, domain: str) -> dict:
    """Demote one document's own `:Document`/`:DocChunk`/`:Observation` nodes
    to their History labels, and nothing else -- the standalone entry point
    `_retract_prior_version` never had, for a document whose KG-staging
    folder disappeared with no replacement version to write (`vault sync`'s
    retraction path).

    Reuses `_retract_prior_version`'s exact relabeling for observations/chunks
    -- the same primitive `_commit_document_tx` calls before writing a new
    version -- plus one more relabel for the `:Document` node itself, which
    `_retract_prior_version` deliberately leaves alone (an ordinary re-ingest
    revives it under `:Document` again two steps later; this call has no
    next step to revive it in).

    Deliberately does NOT run the projection rebuild: the caller unions
    `affected_keys` across every change in one run before a single batched
    rebuild, exactly like `commit_to_graph(..., defer_rebuild=True)`'s own
    `deferred_keys`. `rebuild_key`'s existing zero-observations GC path
    already handles what happens next once that rebuild runs -- no new
    projection logic, only a new way to reach it without a replacement
    document.
    """
    from artmind import projection
    from artmind.graph_query import neo4j_session

    def _tx(tx):
        keys = projection.keys_for_document(tx, doc_id)
        stamp = {"now": _record_now(), "by": "removed"}
        retracted = _retract_prior_version(tx, domain, doc_id, retired_by=stamp["by"], retired_at=stamp["now"])
        tx.run(
            "MATCH (d:Document {id: $doc_id}) REMOVE d:Document "
            "SET d:DocumentHistory, d._retired_at = $now, d._retired_by = $by",
            doc_id=doc_id, **stamp,
        )
        # An `update__*` folder commits as a :UserChat (`_commit_document_tx`).
        tx.run(
            "MATCH (c:UserChat {id: $doc_id}) REMOVE c:UserChat "
            "SET c:UserChatHistory, c._retired_at = $now, c._retired_by = $by",
            doc_id=doc_id, **stamp,
        )
        # A retracted document is no longer "retired by a record": removing
        # that record later must not bring it back (`lifecycle_records.remove`).
        tx.run(
            "MATCH (d:DocumentHistory {id: $doc_id}) REMOVE d.lifecycle_record, d.lifecycle_fingerprint",
            doc_id=doc_id,
        )
        return {"doc_id": doc_id, "domain": domain, "affected_keys": sorted(keys), **retracted}

    with neo4j_session() as session:
        result = session.execute_write(_tx)
    logger.info(
        "Retracted {} ({}): {} observation(s), {} chunk(s) demoted to history",
        doc_id, domain, result["observations_demoted"], result["chunks"],
    )
    return result


def kg_work_was_done(file_result: dict) -> bool:
    """Whether `ingest_to_kg(file_result, ...)` would (or did) actually
    extract/commit anything, as opposed to short-circuiting on `file_result`'s
    tier (see `ingest_to_kg`'s own check, just below).

    A batch caller (`cli.py`'s `ingest_sync`, `worker.py`'s async path) that
    defers its projection rebuild to "every domain a file in this batch
    touched" must call this too: `ingest_to_kg` returning `True` (success)
    for a short-circuited `no_op`/`metadata_only` file is exactly as true as
    for one that did real extraction, so checking only that return value
    queued a full projection rebuild for a domain nothing had actually
    changed in -- on every single sync, for every domain, regardless of
    whether anything needed rebuilding.
    """
    return file_result.get("tier") not in ("no_op", "metadata_only")


def ingest_to_kg(
    file_result: dict,
    domain: str,
    text_model: str = "ministral-3:14b",
    embed_model: str = "nomic-embed-text:latest",
    chunk_size: int = 6000,
    stage_only: bool = False,
    defer_rebuild: bool = False,
) -> bool:
    """Orchestrate KG extraction and (unless stage_only) commit for one document.

    Re-ingesting a known identity is always a replace now (`--replace` is
    gone) — the commit always hard-retracts whatever the reused ``doc_id``'s
    prior graph contributions were before re-committing, which is a safe
    no-op for a document that's genuinely new (nothing to retract).

    This path only ever runs the three-tier delta classifier (A4, ADR 0006 (f))
    for a *binary-source* re-ingest — a vault-native document's metadata-only
    fast path is decided earlier, in `_ingest_vault_native`, and never reaches
    here at all (`"logical_id" in file_result` is precisely binary-only:
    vault-native carries `artmind_id`, never `logical_id`).

    Every caller (`cli.py`'s `ingest_sync`, `worker.py`'s async path) calls
    this unconditionally whenever `ingest_file` reports `status: "ok"`, with
    no look at `file_result["tier"]` -- so without the check below, a file
    `ingest_file` ALREADY resolved as needing no further work (`no_op`: a
    byte-identical binary; `metadata_only`: `_ingest_vault_native` already
    ran `apply_metadata_only` synchronously) fell through to the "back-compat:
    chunks_dir not in file_result" branch below and got a second, full, paid
    LLM re-extraction anyway -- on every single sync, forever, for every file
    that never changed. That's what actually kept the docstring's claim above
    from being true: this function DID reach the metadata-only case, just
    silently, from the caller side rather than the classifier side. Bail out
    first, matching delta.py's own stated contract ("callers apply the fast
    path (metadata_only) or fall through to ingest_to_kg (content/domain/
    initial)" -- never both).
    """
    if not kg_work_was_done(file_result):
        return True

    # A4: metadata-only fast path. Never for stage_only (that path is a
    # staging test that must produce doc_kg_dir).
    if not stage_only and "logical_id" in file_result:
        try:
            from artmind.delta import classify_reingest, apply_metadata_only

            registered_path = Path(file_result["registered_path"])
            md_file = _markdown_path(registered_path.stem)
            if md_file.exists():
                classification = classify_reingest(
                    md_file,
                    domain=domain,
                    logical_id=file_result["logical_id"],
                    chunk_size=chunk_size,
                )
                if classification.tier == "metadata_only" and classification.doc_id:
                    logger.info(
                        "A4 delta: {} — {} (fast path)",
                        classification.tier,
                        classification.reason,
                    )
                    summary = apply_metadata_only(
                        doc_id=classification.doc_id,
                        domain=domain,
                        metadata=classification.metadata,
                    )
                    logger.info(
                        "A4 metadata-only apply: doc_id={} applied={} removed={}",
                        summary["doc_id"], list(summary["applied"].keys()), summary["removed"],
                    )
                    return True
                logger.info(
                    "A4 delta: {} — {} (full pipeline)",
                    classification.tier,
                    classification.reason,
                )
        except Exception as e:
            logger.warning("A4 delta classifier skipped ({}); running full pipeline", e)

    # Back-compat: if ingest_file didn't split chunks yet, do it now.
    if "chunks_dir" not in file_result:
        registered_path = Path(file_result["registered_path"])
        # `markdown_path_for` exists precisely to replace hand-built
        # `MARKDOWNS_DIR / f"{stem}.md"` paths, which are wrong for a
        # vault-native document: Phase 2 stopped copying those into the data
        # dir, so the vault file IS the markdown. This call site was missed,
        # and it turned every metadata-only vault-native re-ingest that reached
        # here into "Markdown not found".
        source_type = file_result.get(
            "source_type", "md" if "artmind_id" in file_result else "other"
        )
        md_file = markdown_path_for(
            source_type, vault_path=registered_path, stem=registered_path.stem
        )
        if not md_file.exists():
            logger.error("Markdown not found: {}", md_file)
            return False
        body = _note_extraction_body(md_file, domain)
        chunks = _split_markdown(body, chunk_size)
        chunks_dir = _chunks_dir(_chunks_key(domain, registered_path, file_result.get("artmind_id") or ""))
        _persist_chunks(chunks, chunks_dir, body=body)
        file_result["chunks_dir"] = str(chunks_dir)
        file_result["chunk_count"] = len(chunks)
        file_result.setdefault("sha256", _compute_sha256(registered_path))

    doc_kg_dir = extract_kg(file_result, domain, text_model, embed_model)
    if doc_kg_dir is None:
        return False
    file_result["kg_counts"] = staged_counts(doc_kg_dir)
    if stage_only:
        logger.info("Staged (not committed): {}", doc_kg_dir)
        return True
    return commit_to_graph(doc_kg_dir, domain, defer_rebuild=defer_rebuild)


def staged_counts(doc_kg_dir: Path) -> dict | None:
    """Entities and relationships one document's staging folder holds, for the
    job progress views. Entities are distinct observation keys -- an entity
    seen in five chunks is five observations but one entity. None when the
    folder can't be read: a count is display-only and must never fail a file.
    """
    try:
        observations = json.loads((doc_kg_dir / "observations.json").read_text(encoding="utf-8"))
        relationships = json.loads((doc_kg_dir / "relationships.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("Could not count staged KG in {}: {}", doc_kg_dir, e)
        return None
    return {
        "entities": len({o.get("key") for o in observations}),
        "relationships": len(relationships),
    }


def _staged_observation_count(doc_kg_dir: Path) -> int:
    """How many observations a staging folder holds now; 0 when it holds none
    or cannot be read."""
    try:
        data = json.loads((doc_kg_dir / "observations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return len(data) if isinstance(data, list) else 0


def _resolve_ingest_workers(chunk_count: int, override: int | None = None) -> int:
    """Chunk-level fan-out width, clamped to [1, chunk_count].

    Chunks are independent units of work (each does its own embedding + 3 LLM
    calls and writes its own JSON/status row), so they parallelize cleanly. The
    win is real only when the LLM backend serves concurrent requests: OpenRouter
    does, local Ollama largely serializes on one GPU. So the default is
    provider-aware — 4 for openrouter, 1 (today's sequential behaviour) for
    ollama — and either can be overridden via ARTMIND_INGEST_MAX_WORKERS or the
    `override` argument (CLI/caller).
    """
    if override is None:
        env = load_env()
        raw = env.get("ARTMIND_INGEST_MAX_WORKERS")
        if raw is not None and str(raw).strip():
            try:
                override = int(raw)
            except ValueError:
                logger.warning("Invalid ARTMIND_INGEST_MAX_WORKERS={!r}; ignoring", raw)
        if override is None:
            provider = env.get("ARTMIND_KG_LLM_PROVIDER", "ollama")
            override = 4 if provider == "openrouter" else 1
    return max(1, min(override, chunk_count)) if chunk_count > 0 else 1


def _document_valid_time(
    md_file: Path,
    frontmatter: dict,
    schema: dict,
    *,
    filename: str | None = None,
    prior: dict | None = None,
) -> dict:
    """The document's valid-time window, resolved at ingest.

    Frontmatter first (Phase 2's `_valid_from` / `_valid_to` are part of the
    system contract), then the document's own header table via the schema's
    `temporal.document` mapping, then its `temporal.document_patterns`
    (matched against `filename` and the body's first line), then the schema
    default.

    The `ingestion_date` default is "the date this document was first
    extracted", not "today": when `prior` (the document's previously staged
    `document.json`) already recorded a default date, that date is kept --
    the same first-recorded-wins rule as `created_on`. Recomputing it on every
    extraction gave one batch four different "ingestion dates" and churned
    the committed staging.

    `_valid_precision` says how much of `_valid_from` the source stated (`parse_valid`),
    `none` when it is the `ingestion_date` default (spec 2026-11-15 §2).

    Emitted with `_`-prefixed names because artmind owns them — the underscore
    IS the rule, and an LLM-extracted `status` colliding with the system's own
    is exactly what row 9 of the scorecard counts.
    """
    from artmind.temporal import lift_document_dates, parse_valid

    temporal = schema.get("temporal") or {}
    mapping = temporal.get("document") or {}
    patterns = temporal.get("document_patterns") or {}
    defaults = temporal.get("defaults") or {}
    body = ""
    if md_file.exists():
        try:
            _, body = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Could not read {} for valid-time lifting: {}", md_file, e)

    out: dict = {}
    for key in ("_valid_from", "_valid_to"):
        if frontmatter.get(key):
            parsed = parse_valid(str(frontmatter[key]))
            if parsed:
                out[key] = parsed.start
                if key == "_valid_from":
                    out["_valid_precision"] = parsed.precision
                    if parsed.end and not frontmatter.get("_valid_to"):
                        out["_valid_to"] = parsed.end   # a range ends it (spec §3.2)
    if frontmatter.get("_valid_time_source") and out:
        out["_valid_time_source"] = str(frontmatter["_valid_time_source"])
    if out.get("_valid_from"):
        out.setdefault("_valid_time_source", "frontmatter")
        # The system dates win, but a revision label still says when the document was revised.
        if mapping.get("revised"):
            revised = lift_document_dates(body, frontmatter, {"revised": mapping["revised"]}).get("revised")
            if revised:
                out["_revised_at"] = revised
        return out
    out.pop("_valid_precision", None)

    lifted = (
        lift_document_dates(
            body, frontmatter, mapping, defaults,
            patterns=patterns, filename=filename or md_file.name,
        )
        if mapping or patterns else {}
    )
    if (
        lifted.get("valid_from_inferred")
        and prior
        and prior.get("_valid_from")
        and prior.get("_valid_time_source") == lifted.get("time_source")
    ):
        lifted["valid_from"] = str(prior["_valid_from"])
    if lifted.get("valid_from"):
        out["_valid_from"] = lifted["valid_from"]
        # How much of the date was stated; `none` for the ingestion-date default (spec §2).
        out["_valid_precision"] = lifted.get("valid_precision") or "day"
    if lifted.get("valid_to"):
        out["_valid_to"] = lifted["valid_to"]
    if lifted.get("revised"):
        # "Last Updated": when the document was revised, never when it took effect (spec §4).
        out["_revised_at"] = lifted["revised"]
    if lifted.get("time_source"):
        out["_valid_time_source"] = lifted["time_source"]
    if lifted.get("version"):
        # The document's own "| Version | 2.1 |" header — a string with no
        # system meaning, kept apart from the integer `_version`.
        out["declared_version"] = lifted["version"]

    return out


@dataclass(frozen=True)
class FactTime:
    """A fact's valid time from its class's `temporal:` properties (spec 2026-11-15 §3.2).

    `valid_to` is a tagged `valid_to` property's start, else the `valid_from` value's range
    end (exclusive). `due` / `review` are the `temporal: due|review` tags' starts: a deadline
    or a review date, never the fact's valid time (spec §4). `unparsed` counts tagged
    values present but holding no date ("Ongoing"); they never become a date.
    """

    valid_from: str | None = None
    valid_to: str | None = None
    precision: str | None = None
    time_of_day: str | None = None
    due: str | None = None
    review: str | None = None
    unparsed: int = 0


def _fact_valid_time(entity_dates: dict, entity_class: str, props: dict) -> FactTime:
    """A fact's own valid time, from its class's `temporal:`-tagged properties, each read
    with `temporal.parse_valid`; an absent or unreadable value gives no date.

    `entity_dates` is `temporal._entity_temporal_mapping(schema)`. Shared by
    `_build_observations`, `artmind.retime` (staged properties stay flattened, so it reads
    a staged observation as is), `table2graph` and `update`. A tagged `valid_to` wins over
    a range's end.
    """
    from artmind.temporal import parse_valid

    found: dict = {}
    unparsed = 0
    for canon_key, prop_name in (entity_dates.get(entity_class) or {}).items():
        raw = props.get(prop_name)
        if raw in (None, ""):
            continue
        parsed = parse_valid(raw)
        if parsed is None:
            unparsed += 1
        else:
            found[canon_key] = parsed
    start, end = found.get("valid_from"), found.get("valid_to")
    return FactTime(
        valid_from=start.start if start else None,
        valid_to=end.start if end else (start.end if start else None),
        precision=start.precision if start else None,
        time_of_day=start.time_of_day if start else None,
        due=found["due"].start if "due" in found else None,
        review=found["review"].start if "review" in found else None,
        unparsed=unparsed,
    )


def _document_precision(document: dict, schema: dict) -> str | None:
    """The precision of a fact dated by its document: `none` for the schema's default date
    (spec 2026-11-15 §2), the document's own `_valid_precision` else `day`; None when the
    document has no date at all."""
    from artmind.temporal import date_is_only_the_default

    if not document.get("_valid_from"):
        return None
    if date_is_only_the_default(schema, document):
        return "none"
    return document.get("_valid_precision") or "day"


# The date fields a staged chunk carries (`_chunk_valid_time`). A chunk's `_valid_to` is its
# document's stated end (also kept as `_doc_valid_to`): a later supersession ends it at the
# earlier of that and its own date, and un-asserting restores `_doc_valid_to`.
CHUNK_DATE_KEYS = ("_valid_from", "_valid_to", "_valid_precision", "_doc_valid_from", "_doc_valid_to")


def _chunk_valid_time(chunk: dict, document: dict) -> dict:
    """A chunk's dates: its document's window, plus its own day when its last heading or its
    first non-blank line is only a date, readable to the day (spec 2026-11-15 §5.1, plan
    question 15). Otherwise the chunk takes the document's `_valid_from` and
    `_valid_precision` (`none` for a default date, so the chunk reads as undated too)."""
    from artmind.temporal import parse_valid

    out = {"_doc_valid_from": document.get("_valid_from"), "_doc_valid_to": document.get("_valid_to"),
           "_valid_to": document.get("_valid_to")}
    own = None
    heading = (chunk.get("header_path") or "").rsplit(">", 1)[-1].strip()
    first_line = next((line.strip() for line in (chunk.get("text") or "").splitlines() if line.strip()), "")
    for candidate in (heading, first_line.lstrip("#").strip()):
        parsed = parse_valid(candidate) if candidate else None
        if parsed and parsed.precision == "day" and parsed.end is None and not parsed.time_of_day:
            own = parsed.start
            break
    if own:
        out["_valid_from"], out["_valid_precision"] = own, "day"
    else:
        out["_valid_from"] = document.get("_valid_from")
        out["_valid_precision"] = document.get("_valid_precision") if document.get("_valid_from") else None
    return {k: v for k, v in out.items() if v}


def _date_chunks(chunks: list[dict], document: dict) -> list[dict]:
    """`chunks` with their date fields re-derived from `document` (stale ones dropped)."""
    return [
        {**{k: v for k, v in c.items() if k not in CHUNK_DATE_KEYS},
         **_chunk_valid_time(c, document)}
        for c in chunks
    ]


def _document_scope_token(folder_name: str) -> str:
    """The key token of a document's scoped names: from its staging folder's name."""
    from artmind.observations import scope_token

    return scope_token(folder_name)


def _build_observations(
    entities: list[dict],
    properties: list[dict],
    canonical_names: dict[str, str],
    schema: dict,
    document: dict,
    counts: dict | None = None,
    entity_observation_ids: dict[tuple[str, str], str] | None = None,
    scope_token: str | None = None,
    unstorable: list[tuple[str, str, str]] | None = None,
) -> tuple[list[dict], dict[str, dict[str, int]]]:
    """Turn this document version's extraction output into Observation props.

    `scope_token` (linking mode only, `observations.scope_token` of the staging folder name):
    a document-scoped name (`_scope: document`) and an undated occasion key with it, so they
    never merge across documents (spec 2026-12-10 §10.2); a dated occasion carries its date
    token instead.

    `entity_observation_ids`, when given, is filled with (chunk id, staged entity id) -> the
    id of the observation that entity became (one observation may serve several entities
    when a repeat folds), so a relationship can name its endpoints outright.

    Returns (observations, dropped): a property key the entity's class does not declare is
    dropped (spec 2026-11-15 §2.2), counted in `dropped` as {class: {key: count}} (never values).
    `counts`, when given, is reset and filled with how the facts were dated (spec 2026-11-15
    §3.4): `dated` by their own property, `ranges` among those with an end, `unparsed` tagged
    values that held no date. Numbers only.

    `unstorable`, when given, is cleared and filled with one `(class, key, entity name)` per
    declared key whose value could not be stored (a nested object that is not a measure, or
    nested/empty list items; `observations.flatten_domain_props(lost=)`). Separate from
    `dropped`, which means "undeclared key". The name goes only to the private drop log.

    One observation per (chunk, extracted-entity-identity). The entity's own
    schema-declared date property (a property tagged `temporal: valid_from`)
    overrides the document's for the observation's **fact-level** valid time,
    while `_doc_valid_from` always carries the document's — the two axes the
    rebuild needs to tell a conflict from ordinary history.
    """
    from artmind.observations import (
        LLM_BAG_OWN_KEYS, build_observation, class_kind, declared_property_keys, filter_declared,
        normalize_identifier, normalize_property_keys, property_key_rules, strip_occasion_date,
    )
    from artmind.schema_validate import class_identifier, class_identity
    from artmind.temporal import _entity_temporal_mapping

    props_by_id = {p["id"]: p.get("properties", {}) for p in properties}
    entity_dates = _entity_temporal_mapping(schema)
    declared = declared_property_keys(schema)
    dropped: dict[str, dict[str, int]] = {}
    key_rules = property_key_rules(schema)
    doc_valid_from = document.get("_valid_from")
    doc_valid_to = document.get("_valid_to")
    doc_id = document["id"]
    doc_version = document.get("version") or 1

    if counts is not None:
        counts.clear()
        counts.update({"dated": 0, "ranges": 0, "unparsed": 0})
    if unstorable is not None:
        unstorable.clear()
    observations: list[dict] = []
    seen: set[str] = set()
    for entity in entities:
        chunk_id = entity.get("chunk_id") or ""
        raw_name = entity.get("name") or ""
        canonical = canonical_names.get(raw_name) or raw_name
        if not canonical or not chunk_id:
            continue

        cls = entity.get("entity_class") or ""
        identity_kind = class_identity(schema, cls)
        if identity_kind == "occasion":
            # Its day is in its key; a date in its name would only split it (spec 2026-11-15 §5.2).
            canonical = strip_occasion_date(canonical)
        domain_props, gone = filter_declared(
            normalize_property_keys(dict(props_by_id.get(entity.get("id"), {})), *key_rules), cls, declared,
            own=LLM_BAG_OWN_KEYS,  # a raw LLM bag: a model-emitted `source_kind` is not an own field
        )
        for key in gone:
            dropped.setdefault(cls, {}).setdefault(key, 0)
            dropped[cls][key] += 1
        if unstorable is not None:
            from artmind.observations import flatten_domain_props

            lost: list[str] = []
            flatten_domain_props(domain_props, lost=lost)
            unstorable.extend((cls, key, canonical) for key in lost)

        # A fact carrying its own dates overrides the document's.
        fact = _fact_valid_time(entity_dates, cls, domain_props)
        # A linking occasion's `when` (resolved by the code, else the model's own date) dates it
        # unless its class's own property did; one with no date is undated, never the document's
        # (spec 2026-12-10 §7.4).
        when = entity.get("_when") if isinstance(entity.get("_when"), dict) and not fact.valid_from else None
        when_dated = bool(when and when.get("valid_from"))
        when_undated = bool(when) and not when_dated
        scoped = bool(scope_token) and (entity.get("_scope") == "document" or when_undated)

        ident_key = class_identifier(schema, cls)
        key_identity = normalize_identifier(domain_props.get(ident_key)) if ident_key else None
        observation = build_observation(
            entity,
            canonical_name=canonical,
            domain_props=domain_props,
            doc_id=doc_id,
            doc_version=int(doc_version) if str(doc_version).isdigit() else 1,
            chunk_id=chunk_id,
            kind=class_kind(schema, entity.get("entity_class") or ""),
            doc_valid_from=doc_valid_from,
            valid_from=fact.valid_from or (when["valid_from"] if when_dated else None),
            # A fact dated by its own property keeps only its own end (maybe none); one dated by
            # its document inherits the document's stated end.
            valid_to=(fact.valid_to if fact.valid_from else when.get("valid_to") if when_dated else doc_valid_to),
            # ... and keeps a copy of it, so a supersession ends it with its document.
            doc_valid_to=None if (fact.valid_from or when_dated) else doc_valid_to,
            valid_time_source=(
                "property" if fact.valid_from else when.get("source") or None if when_dated
                else "undated" if when_undated else document.get("_valid_time_source")
            ),
            valid_precision=(
                fact.precision if fact.valid_from else when.get("precision") if when_dated
                else "none" if when_undated else _document_precision(document, schema)
            ),
            valid_time_of_day=fact.time_of_day or (when.get("time_of_day") if when_dated else None),
            identity_kind=identity_kind,
            scope=scope_token if scoped else None,
            identity=key_identity,
        )
        if key_identity:  # a declared identifier keys the class's entities (spec §7.2)
            observation["_key_identity"] = key_identity
        if when_undated and scoped:
            observation["_scope"] = "document"
        # What the linking call established about the entity (spec 2026-12-10 §6, §7.4).
        for key in ("_vocabulary_id", "_scope", "_derivation", "_described"):
            if entity.get(key) not in (None, ""):
                observation[key] = entity[key]
        if key_identity:  # an identifier-keyed entity is never document-scoped (retime and rekey agree)
            observation.pop("_scope", None)
        # A deadline or review date is its own field, never the fact's valid time (spec §4).
        if fact.due:
            observation["_due"] = fact.due
        if fact.review:
            observation["_review"] = fact.review
        # Two chunks asserting the same identity produce the same id only when
        # they ARE the same chunk; within one chunk, a repeated entity is one
        # observation, not several.
        if entity_observation_ids is not None and entity.get("id"):
            entity_observation_ids[(chunk_id, entity["id"])] = observation["id"]
        if observation["id"] in seen:
            continue
        seen.add(observation["id"])
        observations.append(observation)
        if counts is not None:  # after the dedup: one count per staged observation
            counts["dated"] += 1 if fact.valid_from else 0
            counts["ranges"] += 1 if fact.valid_from and fact.valid_to else 0
            counts["unparsed"] += fact.unparsed
    return observations, dropped


def _chunks_interpreted(chunks_dir: Path) -> bool:
    """Whether this document's text went through an interpreting stage (spec 2026-12-10 §6.8):
    a preprocess step that changed or rewrote it, or a page transcribed by page repair. Read
    from the converted binary's `conversion.json` beside its chunks (`preprocess` steps with
    corrections or LLM calls, `conversion.repaired`); a vault note has no such file and is never
    interpreted, nor is a record that cannot be read."""
    try:
        record = json.loads((Path(chunks_dir) / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(record, dict):
        return False
    conversion = record.get("conversion")
    if isinstance(conversion, dict) and conversion.get("repaired"):
        return True
    preprocess = record.get("preprocess")
    steps = preprocess.get("steps") if isinstance(preprocess, dict) else None
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict) and not step.get("fell_back") and any(
            isinstance(step.get(k), (int, float)) and step[k] > 0 for k in ("corrections", "calls", "cached")
        ):
            return True
    return False


def _prepared_note(md_file: Path) -> bool:
    """Whether `md_file` is a note artmind wrote from a preprocessed binary (spec §13, path 3)
    and nobody has edited since: its frontmatter `_prepared_sha256` is its body's hash. Such a
    text went through an interpreting stage; a note edited by hand is the user's own words."""
    from artmind.preprocess import note_output

    try:
        meta, _, body = note_output.split_note(Path(md_file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    stamp = meta.get(note_output.PREPARED_KEY)
    return bool(stamp) and note_output.body_sha(body) == stamp


def _document_names(all_entities: list[dict], schema: dict, *, model: str, debug_dir: Path,
                    context_block: str = "") -> tuple[dict[str, str], dict[str, str], object]:
    """The document's name folding in linking mode (spec 2026-12-10 §6.7): the code fold of
    `linking.document.fold_variants`, then, only when the document has described people or
    short names code left ambiguous, ONE narrowed call (`document_names`). Returns
    `(canonical names, reveals, drops)`: raw name -> canonical for the document-scoped names,
    described raw name -> named canonical name, and the call's drops. The call is an
    improvement, never a reason to refuse the file: a provider failure leaves the code fold alone."""
    from artmind.linking import prompts as linking_prompts
    from artmind.linking.check import Drops, check_document
    from artmind.linking.document import fold_variants
    from artmind.schema_validate import class_identity

    mapping, ambiguous = fold_variants(all_entities, schema)
    described: list[dict] = []
    seen_described: set[tuple[str, str]] = set()
    for e in all_entities:
        if e.get("_described") and e.get("name") and (e.get("entity_class"), e["name"]) not in seen_described:
            seen_described.add((e.get("entity_class"), e["name"]))
            context = e.get("context")
            context = context[0] if isinstance(context, list) and context else context or ""
            described.append({"name": e["name"], "class": e.get("entity_class") or "", "context": str(context)})
    drops = Drops()
    reveals: dict[str, str] = {}
    if not described and not ambiguous:
        return mapping, reveals, drops
    named = sorted({
        (e.get("entity_class") or "", mapping.get(e["name"], e["name"]))
        for e in all_entities
        if e.get("name") and not e.get("_described") and (e.get("_vocabulary_id") or e.get("_scope") == "document")
        and class_identity(schema, e.get("entity_class") or "") == "name"
    })
    if not named:
        return mapping, reveals, drops
    prompt = linking_prompts.document_call(described, ambiguous, named, context_block)
    try:
        answer, ok = _llm_extract("document_names", model, prompt, debug_dir)
    except Exception as e:
        logger.warning("  document_names call failed ({}); names stay as the code folded them", e)
        return mapping, reveals, drops
    if not ok:
        logger.warning("  document_names call failed; names stay as the code folded them")
        return mapping, reveals, drops
    reveals, folds, drops = check_document(answer, described, ambiguous, named)
    for raw, target in list(mapping.items()):  # a variant folded onto an ambiguous short name follows it
        if target in folds:
            mapping[raw] = folds[target]
    for raw, target in folds.items():
        mapping[raw] = target
    return mapping, reveals, drops


def _write_drops(drops, debug_dir: Path, file_result: dict, name: str) -> None:
    """The document's linking drops (`linking.check.Drops`): the items to
    `<debug_dir>/drops.json` (private, under `logs/`, never staging), the counts onto the job
    file row. Nothing is written for a document that dropped nothing, and a file left by an
    earlier run is removed."""
    path = Path(debug_dir) / "drops.json"
    file_result.pop("drops", None)
    if not drops.counts:
        path.unlink(missing_ok=True)
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(drops.to_json(), indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:  # the log is never a reason to fail the file
        logger.warning("{}: could not write drops.json: {}", name, e)
    file_result["drops"] = dict(drops.counts)
    logger.info("{}: Drops: {}", name, ", ".join(f"{reason} {n}" for reason, n in sorted(drops.counts.items())))


def _merge_linking_pieces(parts: list[tuple[int, object]]) -> list:
    """The answers of a split chunk's pieces, one list (each answer is an object)."""
    return [a for _, items in parts for a in (items if isinstance(items, list) else [items])]


def _date_counts_line(counts: dict) -> str:
    """The per-document date counts as one log line: numbers only, never a value."""
    n = counts.get("ranges", 0)
    return (f"dates: {counts.get('dated', 0)} dated by property, {n} range{'s' if n != 1 else ''}, "
            f"{counts.get('unparsed', 0)} unparsed")


class _PartsFailed(Exception):
    """A part classification batch that failed or could not be read (the file is refused)."""


def _stage_citations(part_obs: list[dict], body: str, *, schema: dict, doc_identity: str,
                     filename: str, title: str = "") -> dict:
    """Clause citations in `body` (spec 2026-12-10 §8.3), stored as `"<rel_type> <identity>"` strings in
    a sorted `_cites` list on the innermost classified part containing each; the projection rebuild
    resolves them to the cited part's Entity. Returns `{found, stored, unresolved, no_source}`, `{}`
    when the body cites nothing."""
    from artmind.document_entity import references
    from artmind.parts import citations
    from artmind.schema_validate import citation_amend_phrases, citation_words

    found = citations.find(body, citation_words(schema))
    if not found:
        return {}
    phrases = citation_amend_phrases(schema)
    own_numbers = {str(o["_part_number"]) for o in part_obs if o.get("_part_number")}
    # The document's own reference exists only when it names the document (identity is that reference);
    # when the identity fell back to the folder ("CN-12 to MSA-7"), no code in the name is its own.
    own_references = {doc_identity} if doc_identity in references(title, filename) else set()
    opening = references(body[:1500])
    cites: dict[int, set[str]] = {}
    counts = {"found": len(found), "stored": 0, "unresolved": 0, "no_source": 0}
    for cit in found:
        holders = [o for o in part_obs
                   if o.get("_span_start") is not None and o["_span_start"] <= cit.start < o["_span_end"]]
        if not holders:
            counts["no_source"] += 1
            continue
        source = min(holders, key=lambda o: o["_span_end"] - o["_span_start"])
        identity = citations.resolve(
            cit, own_identity=doc_identity, own_references=own_references, own_numbers=own_numbers,
            opening_references=opening)
        if identity is None:
            counts["unresolved"] += 1
            continue
        cites.setdefault(id(source), set()).add(f"{citations.kind(body, cit, phrases)} {identity}")
        counts["stored"] += 1
    for o in part_obs:
        if id(o) in cites:
            o["_cites"] = sorted(cites[id(o)])
    return counts


def _stage_parts(nodes, body: str, *, schema: dict, domain: str, document: dict, chunks: list[dict],
                 observations: list[dict], prior_observations: list[dict], folder: str, title: str,
                 filename: str, cache_dir: Path, model: str, debug_dir: Path, context_block: str,
                 vocabulary=None):
    """The document's parts (spec 2026-12-10 §6.5, §7.3): one classification call per batch of
    candidates (answers cached in `cache_dir`), code-built observations keyed by identifier,
    number or path, the members of each classified titled list, and the links of a part to the
    vocabulary names its batch mentions (`vocabulary`, the domain's; none = no links offered).

    Returns `(new_observations, new_relationships, counts, drops)`; raises `_PartsFailed` when a
    batch fails or its answer cannot be read."""
    from artmind.linking.check import Drops
    from artmind.observations import (
        build_observation, class_kind, filter_declared, normalize_identifier, declared_property_keys,
        normalize_property_keys, property_key_rules,
    )
    from artmind.linking import candidates as linking_candidates
    from artmind.parts import candidates as part_candidates, classify, keys, members as part_members
    from artmind.schema_validate import class_identifier, class_identity

    cands = part_candidates.candidates(nodes, body)
    drops = Drops()
    classified: dict[int, dict] = {}
    aliases, declared_keys = property_key_rules(schema)
    counter = [0]

    def as_list(answer):
        """The answer as a list of parts, or None when its shape is wrong: a list, `{}` (nothing),
        or a dict holding one list value (`{"parts": [...]}`)."""
        if isinstance(answer, list):
            return answer
        if isinstance(answer, dict):
            if not answer:
                return []
            lists = [v for v in answer.values() if isinstance(v, list)]
            if len(answer) == 1 and len(lists) == 1:
                return lists[0]
        return None

    def known_for(batch: list) -> list:
        """The vocabulary names found in the text the batch shows the model (narrator first)."""
        if vocabulary is None or not vocabulary.entries:
            return []
        shown = "\n".join(classify._shown(c, body) for c in batch)
        from dataclasses import replace

        from artmind.vocabulary.forms import normalise, occurs

        text = normalise(shown)
        # The narrator comes first but is offered only where one of its forms is written.
        found = [k for k in linking_candidates.build(shown, vocabulary, schema)[0]
                 if not k.narrator or any(occurs(f, text) for f in k.forms)]
        return [replace(k, number=i) for i, k in enumerate(found, start=1)]

    def renumber(items: list, from_known: list, to_known: list) -> list:
        """`items` whose links name `from_known` numbers, with each link renamed to the number
        the same entry has in `to_known` (`C0`, which no candidate has, when it has none)."""
        by_entry = {k.entry_id: k.number for k in to_known}
        was = {k.number: k.entry_id for k in from_known}
        out = []
        for item in items:
            links = item.get("links") if isinstance(item, dict) else None
            if not isinstance(links, list):
                out.append(item)
                continue
            fixed = []
            for link in links:
                m = re.fullmatch(r"\s*C0*(\d+)\s*", str(link.get("to") or "")) if isinstance(link, dict) else None
                entry = was.get(int(m.group(1))) if m else None
                fixed.append({**link, "to": f"C{by_entry.get(entry, 0)}"} if m else link)
            out.append({**item, "links": fixed})
        return out

    def ask(batch: list, known: list) -> list:
        prompt = classify.prompt(batch, schema, body, context_block, known)
        digest = sha256(f"{prompt}\n{model}\n{classify.PARTS_PROMPT_VERSION}".encode("utf-8")).hexdigest()
        cache_file = Path(cache_dir) / "parts" / f"{digest}.json"
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("answer"), list):
                return cached["answer"]
        except (OSError, ValueError):
            pass
        for attempt in (1, 2):  # a wrong shape is asked once more
            counter[0] += 1
            try:
                answer, ok = _llm_extract(f"parts_{counter[0]:02d}", model, prompt, debug_dir)
            except _extraction.TruncatedAnswer as e:
                if len(batch) == 1:
                    raise _PartsFailed(
                        f"part classification of {batch[0].path or 'a part'} was cut off even alone") from e
                half = len(batch) // 2
                # Each half is asked with its own names (C<n> numbered over that half); its links
                # are put back on the whole batch's numbering by entry id.
                out: list = []
                for part in (batch[:half], batch[half:]):
                    part_known = known_for(part)
                    out += renumber(ask(part, part_known), part_known, known)
                return out
            except Exception as e:
                raise _PartsFailed(f"part classification failed: {e}") from e
            if not ok:
                raise _PartsFailed("part classification failed")
            items = as_list(answer)
            if items is not None:
                break
        else:
            raise _PartsFailed("part classification answer could not be read")
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps({"answer": items}, ensure_ascii=False), encoding="utf-8")
        except OSError as e:  # a cache, never a reason to fail the file
            logger.warning("could not cache the part classification: {}", e)
        return items

    names_offered = False
    known_of: dict[int, dict] = {}  # candidate number -> {vocabulary candidate number -> candidate}
    for batch in classify.batches(cands, body):
        known = known_for(batch)
        items = ask(batch, known)
        for item in items:  # property aliases, as for any extracted property bag
            if isinstance(item, dict) and isinstance(item.get("properties"), dict):
                item["properties"] = normalize_property_keys(item["properties"], aliases, declared_keys)
        got, batch_drops = classify.check(items, batch, schema, known if known else None)
        classified.update(got)
        names_offered = names_offered or bool(known)
        for n in got:
            known_of[n] = {k.number: k for k in known}
        drops.extend(batch_drops)

    by_n = {c.n: c for c in cands}
    identifiers: dict[int, str | None] = {}
    for n, info in classified.items():
        ident_key = class_identifier(schema, info["class"])
        identifiers[n] = normalize_identifier(info["properties"].get(ident_key)) if ident_key else None
    doc_identity = keys.document_identity(schema, title, filename, folder)
    version = int(document.get("version") or 1)
    key_of = keys.assign_keys(cands, nodes, identifiers=identifiers, doc_identity=doc_identity,
                              folder=folder, version=version, prior=keys.prior_titles(prior_observations))
    declared = declared_property_keys(schema)
    part_obs: list[dict] = []
    unplaced = 0
    by_node: dict[int, dict] = {}
    seen: set[str] = set()
    for cand in cands:
        info = classified.get(cand.n)
        if info is None:
            continue
        chunk = part_candidates.chunk_for(cand.start, chunks)
        if chunk is None:
            chunk = chunks[0] if chunks else None
            if chunk is None:
                continue
            unplaced += 1
        cls = info["class"]
        props, _ = filter_declared(dict(info["properties"]), cls, declared)
        entity = {"entity_class": cls, "_domain": domain,
                  "name": cand.name}
        if info.get("type"):
            entity["type"] = info["type"]
        identity = key_of[cand.n]
        obs = build_observation(
            entity, canonical_name=cand.name, domain_props=props, doc_id=document["id"], doc_version=version,
            chunk_id=chunk["id"], kind=class_kind(schema, cls), doc_valid_from=document.get("_valid_from"),
            valid_to=document.get("_valid_to"), doc_valid_to=document.get("_valid_to"),
            valid_time_source=document.get("_valid_time_source"),
            valid_precision=_document_precision(document, schema),
            identity_kind=class_identity(schema, cls), identity=identity,
        )
        obs["_key_identity"] = identity
        if not identifiers.get(cand.n):
            obs["_key_source"] = "part"  # keyed by structure: retime keeps it (identifier keys re-derive)
        obs["_part_kind"] = cand.kind
        obs["_part_path"] = cand.path
        obs["_span_start"], obs["_span_end"] = cand.start, cand.end
        if cand.number:
            obs["_part_number"] = cand.number
        if obs["id"] in seen:
            continue
        seen.add(obs["id"])
        part_obs.append(obs)
        by_node[cand.node_id] = obs

    citation_counts = _stage_citations(
        part_obs, body, schema=schema, doc_identity=doc_identity, filename=filename, title=title)

    new_obs = list(part_obs)
    rels: list[dict] = []
    member_count = 0
    for cand in cands:
        obs = by_node.get(cand.node_id)
        if obs is None or cand.kind != "titled_list":
            continue
        member_obs, member_rels = part_members.members(
            obs, cand, nodes, body, [*observations, *part_obs], folder=folder, version=version,
            classified=by_node)
        new_obs.extend(member_obs)
        rels.extend(member_rels)
        member_count += len(member_rels)
    link_count = 0
    if vocabulary is not None:
        mentions = [*observations, *part_obs]
        seen_links: set[tuple] = set()
        for cand in cands:
            obs = by_node.get(cand.node_id)
            info = classified.get(cand.n)
            if obs is None or not info or not info.get("links"):
                continue
            for link in info["links"]:
                known = known_of.get(cand.n, {}).get(link["to"])
                if known is None:
                    continue
                same = [o for o in mentions if o.get("_vocabulary_id") == known.entry_id]
                target = next((o for o in same if o.get("chunk_id") == obs["chunk_id"]), None) or \
                    (same[0] if same else None)
                if target is None:
                    entity = {"entity_class": known.entity_class, "_domain": domain, "name": known.name,
                              "type": getattr(known, "type", ""),
                              "context": [" ".join(classify._shown(cand, body).split())[:200]]}
                    target = build_observation(
                        entity, canonical_name=known.name, domain_props={}, doc_id=document["id"],
                        doc_version=version, chunk_id=obs["chunk_id"], kind=class_kind(schema, known.entity_class),
                        doc_valid_from=document.get("_valid_from"), valid_to=document.get("_valid_to"),
                        doc_valid_to=document.get("_valid_to"),
                        valid_time_source=document.get("_valid_time_source"),
                        valid_precision=_document_precision(document, schema),
                        identity_kind=class_identity(schema, known.entity_class),
                    )
                    target["_vocabulary_id"] = known.entry_id
                    target["_derivation"] = "stated"
                    new_obs.append(target)
                    mentions.append(target)
                triple = (obs["id"], link["relation"], target["id"])
                if triple in seen_links:
                    continue
                seen_links.add(triple)
                rels.append({
                    "rel_type": link["relation"], "source_id": obs["id"], "source_name": obs.get("name"),
                    "target_id": target["id"], "target_name": target.get("name"),
                    "source_observation_id": obs["id"], "target_observation_id": target["id"],
                    "chunk_id": obs["chunk_id"], "_derivation": "stated",
                })
                link_count += 1
    counts = {"candidates": len(cands), "classified": len(part_obs), "members": member_count}
    if citation_counts:
        counts["citations"] = citation_counts
    if names_offered:  # names were offered: the count says how many were used
        counts["links"] = link_count
    if unplaced:
        counts["unplaced"] = unplaced
        logger.warning("{}: {} part(s) lie outside every chunk's offsets and were placed in the first chunk",
                       filename, unplaced)
    return new_obs, rels, counts, drops


def extract_kg(
    file_result: dict,
    domain: str,
    text_model: str = "ministral-3:14b",
    embed_model: str = "nomic-embed-text:latest",
    max_workers: int | None = None,
    chunk_size: int | None = None,
) -> Path | None:
    """Extract KG from persisted chunks and merge into document-level JSON files.

    Resumable: already-ok steps are skipped. Failed steps get a second attempt
    in the pre-merge retry pass before the merge proceeds.

    Chunks in the first pass are processed concurrently across a bounded thread
    pool (see _resolve_ingest_workers); the 3 extraction steps stay sequential
    *within* a chunk (properties/relationships depend on the entities output).
    The chunk cache is derived data: before extracting, it is checked against
    the markdown's current body and re-split (at `chunk_size`, default
    `ARTMIND_KG_CHUNK_SIZE`) when it does not correspond -- a merge can leave
    the cache from one version of a note beside the note of another.
    Returns doc_kg_dir on success, None if prerequisites are missing or the
    extraction may not be staged (a step still failed after the retry, or a
    re-extraction of an unchanged note came back empty over a non-empty one --
    spec 2026-10-18-extraction-loss-guard-design.md); then staging, the chunk
    cache and its rows are left as they were.
    """
    doc_sha256 = file_result.get("sha256", "")
    chunks_dir = Path(file_result["chunks_dir"])
    registered_path = Path(file_result["registered_path"])
    source_type = file_result.get("source_type", "md" if "artmind_id" in file_result else "other")
    md_file = markdown_path_for(source_type, vault_path=registered_path, stem=registered_path.stem)

    # Read filing metadata from markdown frontmatter (ADR 0010)
    # Chunks get a denormalized copy so they can be filtered by filing taxonomy
    filing_metadata: dict = {}
    if md_file.exists():
        try:
            meta, _ = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
            if meta.get("project"):
                filing_metadata["project"] = str(meta["project"])
            if meta.get("area"):
                filing_metadata["area"] = str(meta["area"])
            if meta.get("tags"):
                tags = meta["tags"]
                if isinstance(tags, str):
                    filing_metadata["tags"] = [t.strip() for t in tags.split(",")]
                elif isinstance(tags, list):
                    filing_metadata["tags"] = [str(t) for t in tags]
        except Exception as e:
            logger.warning("Failed to read filing metadata from {}: {}", md_file, e)

    if not chunks_dir.exists():
        file_result["kg_error"] = f"Chunks directory not found: {chunks_dir.name}"
        logger.error("Chunks directory not found: {}", chunks_dir)
        return None

    current_body = None
    if md_file.exists():
        current_body = _note_extraction_body(md_file, domain)
        size = chunk_size or int(load_env().get("ARTMIND_KG_CHUNK_SIZE", "6000"))
        if not _chunk_cache_matches(chunks_dir, current_body, size):
            logger.warning(
                "Chunk cache {} does not match the current body of {} -- re-splitting it",
                chunks_dir, md_file.name,
            )
            fresh = _split_markdown(current_body, size)
            _persist_chunks(fresh, chunks_dir, body=current_body)
            file_result["chunk_count"] = len(fresh)

    domain_schema_file = DOMAIN_SCHEMAS_DIR / f"{domain}_schema.yaml"
    if not domain_schema_file.exists():
        file_result["kg_error"] = f"Domain schema not found: {domain_schema_file.name}"
        logger.error("Domain schema not found: {}", domain_schema_file)
        return None
    from artmind.schema_validate import schema_parse_error

    parse_error = schema_parse_error(domain_schema_file)
    if parse_error:
        file_result["kg_error"] = (
            f"{parse_error} -- fix it (`artmind domains validate --domain {domain}` checks it) and re-run"
        )
        logger.error("{}", file_result["kg_error"])
        return None
    # `load_schema`, not a bare YAML read: a dotted child domain inherits its
    # parent's `temporal:` block (labels, patterns, defaults, anchor) here --
    # the only place a document's date is resolved.
    from artmind.temporal import load_schema

    schema = load_schema(domain, schemas_dir=DOMAIN_SCHEMAS_DIR)
    from artmind.observations import declared_property_keys

    # Only these classes are sent to the properties step (spec 2026-11-15 §2.3).
    classes_with_props = {c for c, keys in declared_property_keys(schema).items() if keys}
    for warning in reserved_relationship_warnings(schema, domain):
        logger.warning("Schema {}", warning)
    # `graph_extraction: false` (spec 2026-10-30-chunks-only-domains-design.md):
    # chunks + embeddings only, no LLM step of any kind.
    chunks_only = not graph_extraction_enabled(schema)
    if not chunks_only:
        # Once per file, not once per chunk: a schema that breaks the schema-led contract is
        # refused before any LLM call or staging write (plan P8c).
        from artmind.schema_validate import contract_issues

        issues = contract_issues(schema, domain)
        if issues:
            first = "; ".join(text for _code, text in issues[:2])
            message = (f"schema {domain} breaks the schema-led contract ({len(issues)} issue(s)): {first}. "
                       "Port it: docs/schema-port-guide.md")
            file_result["kg_error"] = message
            logger.error("{}: {}", registered_path.name, message)
            return None
        # A first-person domain needs its narrator, or no "I" links (refused before any LLM call).
        from artmind.vocabulary import status as vocabulary_status
        from artmind.vocabulary.model import VocabularyError

        try:
            missing_narrator = vocabulary_status.ensure_narrator(domain, schema=schema)
        except VocabularyError as exc:
            file_result["kg_error"] = f"{domain}: the vocabulary cannot be read: {exc}"
            logger.error("{}: {}", registered_path.name, file_result["kg_error"])
            return None
        if missing_narrator:
            message = vocabulary_status.missing_message(missing_narrator)
            file_result["kg_error"] = message
            logger.error("{}: {}", registered_path.name, message)
            return None

    # A note's id is in `file_result` already; a binary's folder is named by
    # its key and needs no id, so this stays above the identity block below.
    doc_kg_dir = _document_staging_dir(domain, registered_path, file_result.get("artmind_id") or "")
    doc_kg_dir.mkdir(parents=True, exist_ok=True)
    llm_debug_dir = _llm_debug_dir(doc_kg_dir)
    # Scoped by doc_sha256 (not just the file stem) so a genuine resume of an
    # interrupted run — same content, same sha256 — still hits this cache and
    # skips already-ok steps, while a re-ingest with *changed* content lands in
    # a fresh, empty directory instead of silently inheriting a prior version's
    # cached chunk text/embedding via the setdefault() calls below.
    chunk_data_dir = doc_kg_dir / "chunks" / doc_sha256
    # `ingest --reextract`: the body is unchanged, so the cache above would
    # hit on every step. Set aside, not deleted: every refusal below puts it
    # back (spec 2026-10-18-extraction-loss-guard-design.md §3.1).
    stash = _reset_extraction_cache(chunk_data_dir, doc_sha256) if file_result.get("reextract") else None
    chunk_data_dir.mkdir(parents=True, exist_ok=True)

    # Identity: a vault-native document's `_ingest_vault_native` already
    # resolved identity+version (docs/document-identity.md) and handed it
    # through `file_result["artmind_id"]`/`["version"]` — `doc_id` IS the
    # `_artmind_id`, one identity, not two parallel ones. A binary source has
    # no frontmatter to carry an id, so it keeps the pre-Phase-2 path: resolve
    # the physical doc_id + version by `logical_id` against the graph (a
    # document already there keeps its id and bumps version; otherwise a
    # fresh id at version 1). A resumed partial extraction (chunk-status rows
    # keyed by the extraction sha256) supplies its already-minted doc_id as
    # the fresh-mint fallback so a resume keeps its id.
    logical_id = None
    if "artmind_id" in file_result:
        doc_id = file_result["artmind_id"]
        version = file_result["version"]
    else:
        logical_id = file_result.get("logical_id") or _logical_id(
            domain, _canonical_key(registered_path, domain)
        )
        existing = _get_chunk_statuses(doc_sha256)
        resumed_doc_id = next(iter(existing.values()))["doc_id"] if existing else None
        doc_id, version = _resolve_doc_identity(domain, logical_id, resumed_doc_id)

    # ── the document's own date, resolved BEFORE any chunk extracts ───────
    # Deterministic (frontmatter, header, filename, first line -- never the
    # LLM), so it can be known up front, and the properties prompt needs it:
    # it is what "today" or "this evening" in a chunk resolves against
    # (`temporal.relative_anchor`). Chunks extract in parallel and most never
    # see the line the date is written on.
    meta: dict = {}
    if md_file.exists():
        meta, _ = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))
    prior_staged = (
        _read_staged_document(doc_kg_dir, doc_id)
        or _read_staged_document(file_result.get("baseline_folder"), doc_id)
        or {}
    )
    provenance = file_result.get("provenance") or {}
    # A converted document is stored as <stem>~<hash>.md. Match filename
    # patterns against the original source, not that internal key.
    filename = Path(provenance.get("source_path") or registered_path).name
    document_dates = _document_valid_time(
        md_file, meta, schema, filename=filename, prior=prior_staged,
    )
    from artmind.temporal import date_is_only_the_default, relative_anchor_date

    anchor_date = relative_anchor_date(schema, document_dates)

    # ── the domain vocabulary, read ONCE before any chunk extracts ────────
    linking_vocab = None
    if not chunks_only:
        # The domain vocabulary file, once; a file that cannot be read fails this document.
        from artmind.vocabulary import model as vocab_model

        try:
            linking_vocab = vocab_model.load_for(domain)
        except vocab_model.VocabularyError as exc:
            file_result["kg_error"] = f"{registered_path.name}: {exc}"
            logger.error("{}", file_result["kg_error"])
            _restore_extraction_cache(stash, chunk_data_dir, doc_sha256)
            return None
        if not linking_vocab.entries:
            logger.warning(
                "{}: domain {!r} has an empty vocabulary (looked for {}{}); linking proposes every name. "
                "Run `artmind vocabulary propose --domain {}` first.",
                registered_path.name, domain, vocab_model.vocabulary_file(domain),
                (f" and the family root's {vocab_model.vocabulary_file(domain.split('.')[0])}"
                 if "." in domain else ""),
                domain,
            )
    interpreted = (_chunks_interpreted(chunks_dir) or _prepared_note(md_file)) if not chunks_only else False

    chunk_files = sorted(chunks_dir.glob("chunk_*.md"))
    chunk_count = len(chunk_files)

    # A model that rejected temperature=0 is called without one from then on
    # (llm_providers); say so on every run, not only the one that learned it.
    try:
        from artmind import llm_providers

        run_env = load_env()
        provider_env = (
            _ibm_ica_client_env(run_env) if run_env.get("ARTMIND_KG_LLM_PROVIDER") == "ibm_ica" else run_env
        )
        if llm_providers.temperature_not_pinned(text_model, provider_env):
            logger.warning(
                "{} does not accept temperature=0, so its extraction is not reproducible: "
                "re-extracting the same text can yield different entities", text_model,
            )
    except Exception as e:  # a notice, never a reason to stop
        logger.debug("temperature notice skipped: {}", e)

    # The document context every chunk's prompts carry (spec 2026-10-25): the
    # document's metadata, its heading outline with this chunk's position, and
    # a summary made once for the whole document. Built here, after the chunk
    # cache directory exists (the summary sidecar is written with an atomic
    # folder swap that carries that cache over) and before the chunk fan-out.
    context_settings = dc.context_settings(schema)
    try:
        chunks_meta_for_context = json.loads((chunks_dir / "chunks_meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        chunks_meta_for_context = {}
    context_metadata = ""
    context_summary = None
    if context_settings.enabled and not chunks_only:
        source_line = provenance.get("source_path") or canonical_path(registered_path)
        if Path(source_line).is_absolute():  # never send a filesystem path to the provider
            source_line = registered_path.name
        context_metadata = dc.build_metadata({
            "name": registered_path.name,
            "path": source_line,
            "title": meta.get("title") or registered_path.stem,
            "author": meta.get("author"),
            "project": meta.get("project"),
            "area": meta.get("area"),
            "tags": meta.get("tags"),
            "_valid_from": None if date_is_only_the_default(schema, document_dates) else document_dates.get("_valid_from"),
            "provenance": provenance,
        })
        if context_settings.summary and chunk_count > 1:
            context_summary = _summarise_document(
                doc_kg_dir=doc_kg_dir,
                key=dc.context_key(
                    content_sha=provenance.get("content_sha256") or doc_sha256,
                    schema_sha=sha256(domain_schema_file.read_bytes()).hexdigest(),
                    model=text_model,
                    sample_chars=dc.sample_chars(),
                ),
                schema=schema,
                sample=lambda: dc.sample_for_summary([f.read_text(encoding="utf-8") for f in chunk_files], chunks_meta_for_context),
                focus=context_settings.focus,
                model=text_model,
                debug_dir=llm_debug_dir,
                persist=False,
            )

    def _document_context(seq: int) -> str:
        if not context_settings.enabled:
            return ""
        return dc.render_context(
            metadata=context_metadata,
            outline=dc.build_outline(chunks_meta_for_context, seq, chunk_count, document_outline=True),
            summary=context_summary["summary"] if context_summary else "",
            identifiers=context_summary["identifiers"] if context_summary else [],
            cap=context_settings.cap,
        )

    logger.info(
        "KG extraction: {} | {} chunk(s) | model={} | embed={}",
        registered_path.name,
        chunk_count,
        text_model,
        embed_model,
    )
    t0 = time.monotonic()

    _init_chunk_rows(doc_sha256, doc_id, chunk_count)

    def _linking_entities(seq: int, chunk_text: str, data: dict, step) -> tuple[list, bool]:
        """The linking call over one chunk (spec §6.4) and its code checks (§6.8): the entities
        that stay, with the role edges and the drops kept on `data` for the relationships step."""
        from artmind.linking import run as linking_run

        entities, role_edges, drops, ok = linking_run.link_entities(
            chunk_text, schema, linking_vocab,
            lambda name, build: step(name, build, _merge_linking_pieces),
            anchor=anchor_date, stems=[registered_path.stem], interpreted=interpreted,
            label=f"Chunk {seq}",
        )
        if not ok:
            return [], False
        data["role_edges"] = role_edges
        data["drops"] = drops.to_json()
        return entities, True

    def _linking_relationships(seq: int, chunk_text: str, data: dict, step) -> tuple[list, bool]:
        """The relationships call (§6.4) over the chunk's linked entities, checked, after the
        role edges the linking call already gave."""
        from artmind.linking import run as linking_run
        from artmind.linking.check import Drops

        drops = Drops.from_json(data.get("drops"))
        rels, drops, ok = linking_run.link_relationships(
            chunk_text, schema, data.get("raw_entities", []), data.get("role_edges", []), drops,
            lambda name, build: step(name, build, _merge_linking_pieces), interpreted=interpreted,
        )
        if not ok:
            return [], False
        data["drops"] = drops.to_json()
        return rels, True

    def _process_chunk(seq: int, chunk_file: Path, statuses: dict) -> None:
        chunk_text = chunk_file.read_text(encoding="utf-8")
        chunk_id = f"{doc_id}_{seq:03d}"
        chunk_json = chunk_data_dir / f"chunk_{seq:03d}.json"
        status = statuses.get(seq, {})

        # Load existing per-chunk data (enables skipping already-ok steps on resume)
        data: dict = {}
        if chunk_json.exists():
            try:
                data = json.loads(chunk_json.read_text(encoding="utf-8"))
            except Exception:
                pass

        data.setdefault("chunk_seq", seq)
        data.setdefault("chunk_id", chunk_id)
        data.setdefault("doc_id", doc_id)
        data.setdefault("text", chunk_text)
        data.setdefault("name", f"Chunk {seq}/{chunk_count}")
        data.setdefault("_domain", domain)
        # Denormalized filing metadata (ADR 0010) for fast filtering
        for key, value in filing_metadata.items():
            data.setdefault(key, value)
        if seq > 1:
            data.setdefault("prev_chunk_id", f"{doc_id}_{seq - 1:03d}")
        if seq < chunk_count:
            data.setdefault("next_chunk_id", f"{doc_id}_{seq + 1:03d}")

        if chunks_only:
            # No graph in this domain: chunk text and vector only. The three
            # steps are recorded `skipped`, which resume and the failed-step
            # guard already treat as done.
            data["entities"], data["properties"], data["relationships"] = [], [], []
            chunk_json.write_text(
                json.dumps(strip_embeddings(data), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            for step in ("entities", "properties", "relationships"):
                _update_chunk_step(doc_sha256, seq, step, "skipped")
            return

        entities_status = status.get("entities_status", "pending")
        # Step statuses are recorded only after chunk_NNN.json is on disk (end
        # of this function): an `ok` row must never point at a JSON a crash
        # kept from being written -- the resume would skip the chunk and the
        # merge would silently drop it.
        marks: dict[str, str] = {}

        def _step(step: str, prompt_for, merge) -> tuple[list, bool]:
            """One LLM step over this chunk, split on a cut-off answer. Any
            exception fails the step, never the chunk's siblings or the file."""
            try:
                context = _document_context(seq)
                return _extract_splitting(
                    f"chunk_{seq:03d}_{step}", chunk_text,
                    lambda text, label: _llm_extract(
                        label, text_model, prompt_for(with_document_context(context, text)), llm_debug_dir,
                    ),
                    merge,
                )
            except Exception as e:
                logger.error("  Chunk {} — {} step raised: {}", seq, step, e)
                return [], False

        # ── entities ──────────────────────────────────────────────────────────
        if entities_status != "ok":
            logger.info("  Chunk {} — linking", seq)
            raw_entities, ok = _linking_entities(seq, chunk_text, data, _step)
        if entities_status != "ok":
            marks["entities"] = "ok" if ok else "failed"
            if ok:
                raw_entities = _filter_valid_items(
                    raw_entities, seq, "entity", required_key=REQUIRED_ENTITY_FIELDS,
                )
                _drop_context_echo(raw_entities, _document_context(seq), chunk_text, seq, "entity")
                entities, id_map = _rewrite_entity_ids(raw_entities, chunk_id)
                data["raw_entities"] = raw_entities
                data["id_map"] = id_map
                data["entities"] = [
                    {**e, "chunk_id": chunk_id, "doc_id": doc_id, "_domain": domain,
                     # a label's owner is named by its staged id, as the edges' ends are
                     **({"_label_of": id_map.get(e["_label_of"], e["_label_of"])} if e.get("_label_of") else {})}
                    for e in entities
                ]
            else:
                data.setdefault("raw_entities", [])
                data.setdefault("id_map", {})
                data.setdefault("entities", [])
            entities_status = "ok" if ok else "failed"
        else:
            raw_entities = data.get("raw_entities", [])

        id_map = data.get("id_map", {})
        has_entities = bool(raw_entities)

        # ── properties ────────────────────────────────────────────────────────
        properties_status = status.get("properties_status", "pending")
        if has_entities and entities_status == "ok" and properties_status != "ok":
            prompt_entities = [
                e for e in data.get("raw_entities", []) if e.get("entity_class") in classes_with_props
            ]
            if not prompt_entities:
                # Spec 2026-11-15 §2.3: no entity here belongs to a class that declares a property.
                marks["properties"] = "skipped"
                data.setdefault("properties", [])
            else:
                logger.info("  Chunk {} — properties", seq)
                raw_props, ok = _step(
                    "properties",
                    lambda text: build_properties_prompt(
                        text, prompt_entities, schema, anchor_date=anchor_date,
                    ),
                    _merge_property_pieces,
                )
                marks["properties"] = "ok" if ok else "failed"
                if ok:
                    raw_props = _filter_valid_items(raw_props, seq, "property")
                    _drop_context_echo(raw_props, _document_context(seq), chunk_text, seq, "property")
                    props = [
                        {**p, "chunk_id": chunk_id, "doc_id": doc_id}
                        for p in _rewrite_ref_ids(raw_props, id_map, "id")
                    ]
                    data["properties"] = props
                else:
                    data.setdefault("properties", [])
        elif not has_entities or entities_status != "ok":
            data.setdefault("properties", [])
            marks["properties"] = "skipped"

        # ── relationships ─────────────────────────────────────────────────────
        relationships_status = status.get("relationships_status", "pending")
        if has_entities and entities_status == "ok" and relationships_status != "ok":
            logger.info("  Chunk {} — relationships (linking)", seq)
            raw_rels, ok = _linking_relationships(seq, chunk_text, data, _step)
            marks["relationships"] = "ok" if ok else "failed"
            if ok:
                raw_rels = _filter_valid_items(raw_rels, seq, "relationship")
                _drop_context_echo(raw_rels, _document_context(seq), chunk_text, seq, "relationship")
                rels = _rewrite_ref_ids(raw_rels, id_map, "source_id", "target_id")
                rels = [{**r, "chunk_id": chunk_id, "doc_id": doc_id} for r in rels]
                for e in data.get("entities", []):
                    rels.append({
                        "source_id": e["id"],
                        "source_name": e["name"],
                        "target_id": chunk_id,
                        "target_name": chunk_id,
                        "rel_type": "EXTRACTED_FROM",
                        "description": "Entity extracted from this document chunk",
                        "chunk_id": chunk_id,
                        "doc_id": doc_id,
                        "_domain": domain,
                    })
                data["relationships"] = rels
            else:
                data.setdefault("relationships", [])
        elif not has_entities or entities_status != "ok":
            data.setdefault("relationships", [])
            marks["relationships"] = "skipped"

        chunk_json.write_text(
            json.dumps(strip_embeddings(data), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        for step, mark in marks.items():
            _update_chunk_step(doc_sha256, seq, step, mark)

    def _process_chunk_isolated(seq: int, chunk_file: Path, statuses: dict) -> None:
        """`_process_chunk`, with anything it raises recorded as this chunk's
        failure (its entities step `failed`, so a resume redoes it and the
        steps after it) instead of aborting the other chunks and the file."""
        try:
            _process_chunk(seq, chunk_file, statuses)
        except Exception as e:
            logger.error("Chunk {} raised during extraction: {}", seq, e)
            try:
                _update_chunk_step(doc_sha256, seq, "entities", "failed")
            except Exception as mark_error:
                logger.error("  Could not mark chunk {} failed: {}", seq, mark_error)

    try:
        # ── first pass ────────────────────────────────────────────────────────────
        statuses = _get_chunk_statuses(doc_sha256)
        workers = _resolve_ingest_workers(chunk_count, max_workers)
        if workers <= 1:
            for seq, chunk_file in enumerate(chunk_files, start=1):
                logger.info("Chunk {}/{} ({} bytes)", seq, chunk_count, chunk_file.stat().st_size)
                _process_chunk_isolated(seq, chunk_file, statuses)
        else:
            # NOTE(429-backoff): this fan-out is exactly what can trip a provider's
            # rate limit — `workers` concurrent LLM requests per document. If you raise
            # ARTMIND_INGEST_MAX_WORKERS / --maxWorkers and start seeing HTTP 429s,
            # the fix lives in extract_with_retry (extraction.py), not here.
            logger.info("Extracting {} chunk(s) with {} workers", chunk_count, workers)
            # Fan out per-chunk. Each _process_chunk is self-contained: it reads its
            # own chunk file, writes chunk_{seq}.json to a unique path, and records
            # status in its own SQLite row (WAL + busy-timeout make concurrent writes
            # safe). Completion order is irrelevant — the merge pass below reads back
            # by seq. A chunk that raises is recorded as failed
            # (`_process_chunk_isolated`), exactly as on the sequential path; the
            # retry pass and the refusal below deal with it.
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for future in [
                    pool.submit(_process_chunk_isolated, seq, chunk_file, statuses)
                    for seq, chunk_file in enumerate(chunk_files, start=1)
                ]:
                    future.result()

        # ── pre-merge retry pass ───────────────────────────────────────────────────
        statuses = _get_chunk_statuses(doc_sha256)
        failed_seqs = _incomplete_chunks(statuses)
        if failed_seqs:
            logger.info("Pre-merge retry: {} chunk(s) with failed steps — retrying", len(failed_seqs))
            for seq in failed_seqs:
                chunk_file = chunks_dir / f"chunk_{seq:03d}.md"
                _process_chunk_isolated(seq, chunk_file, statuses)
    except BaseException:
        _restore_extraction_cache(stash, chunk_data_dir, doc_sha256)
        raise

    # ── refuse an incomplete extraction (spec 2026-10-18 §3.1) ────────────────
    # Staging is what Obsidian Git commits and every other machine rebuilds its
    # graph from: an extraction with a step still failed after the retry must
    # never replace it. Without --reextract the failed rows (and every other
    # chunk's finished work) stay for resume, which redoes only those chunks.
    # With it, the restore below discards this run's work for the previous
    # extraction's cache, so a re-run redoes every chunk.
    still_failed = _incomplete_chunks(_get_chunk_statuses(doc_sha256))
    if still_failed:
        file_result["failed_chunks"] = still_failed
        file_result["kg_error"] = (
            f"KG extraction incomplete: chunk(s) {still_failed} of {chunk_count} still failed "
            "after the retry; the staged extraction is unchanged. "
        ) + (
            "The re-extraction was discarded and the previous one kept: re-running it "
            "(or `artmind ingest retry-job`) redoes every chunk."
            if stash is not None else
            "The other chunks are done and cached: re-run the same command "
            "(or `artmind ingest retry-job`) to redo only those chunks."
        )
        logger.error("{}: {}", registered_path.name, file_result["kg_error"])
        _restore_extraction_cache(stash, chunk_data_dir, doc_sha256)
        return None
    file_result.pop("failed_chunks", None)
    file_result.pop("kg_error", None)

    # ── merge chunk JSONs into document-level files ────────────────────────────
    all_chunks: list[dict] = []
    all_entities: list[dict] = []
    all_properties: list[dict] = []
    all_relationships: list[dict] = []
    document_drops = None
    if not chunks_only:
        from artmind.linking.check import Drops

        document_drops = Drops()

    # Block-level provenance sidecar (A1a). Absent for pre-A1a ingests, in which
    # case chunks simply carry no offset/header/hash — downstream tolerates that.
    chunks_meta: dict = {}
    meta_path = chunks_dir / "chunks_meta.json"
    if meta_path.exists():
        try:
            chunks_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            chunks_meta = {}

    for seq in range(1, chunk_count + 1):
        chunk_json = chunk_data_dir / f"chunk_{seq:03d}.json"
        if not chunk_json.exists():
            logger.warning("Missing chunk JSON for seq {}, skipping in merge", seq)
            continue
        data = json.loads(chunk_json.read_text(encoding="utf-8"))
        chunk_node = {k: data[k] for k in ("name", "doc_id", "text", "_domain") if k in data}
        chunk_node["id"] = data["chunk_id"]
        # Include denormalized filing metadata (ADR 0010)
        for key in ("project", "area", "tags"):
            if key in data:
                chunk_node[key] = data[key]
        for link in ("prev_chunk_id", "next_chunk_id"):
            if link in data:
                chunk_node[link] = data[link]
        cmeta = chunks_meta.get(f"{seq:03d}")
        if cmeta:
            for key in ("char_start", "char_end", "header_path", "block_hash"):
                if cmeta.get(key) is not None:
                    chunk_node[key] = cmeta[key]
        all_chunks.append(chunk_node)
        all_entities.extend(data.get("entities", []))
        all_properties.extend(data.get("properties", []))
        all_relationships.extend(data.get("relationships", []))
        if document_drops is not None:
            document_drops.extend(Drops.from_json(data.get("drops")))
    if not chunks_only:
        _write_drops(document_drops, llm_debug_dir, file_result, registered_path.name)

    # Build document node from markdown frontmatter (`meta`, read above)
    document: dict = {
        "id": doc_id,
        "version": version,
        "name": registered_path.name,
        # Vault-relative when the file is in the vault (`canonical_path`): the
        # staging folder is committed, and an absolute path would differ per
        # machine and leak the local layout.
        "path": canonical_path(registered_path),
        "_domain": domain,
    }
    if logical_id is not None:
        document["logical_id"] = logical_id
    else:
        document["artmind_id"] = doc_id
        # Per-ingest provenance lives here, not in the note (spec 2026-09-26
        # R6): `content_sha256` is the next ingest's versioning baseline and
        # `vault resolve`'s tie to the note's body. Written by the extraction
        # itself, so it never claims a version whose extraction failed.
        document.update(file_result.get("provenance") or {})

    # Filing metadata (ADR 0010): project, area, tags, title, created_on, modified_on
    # All optional; sourced from YAML frontmatter, with sensible defaults for temporal fields.
    if meta.get("title"):
        document["title"] = str(meta["title"])
    elif logical_id is None:
        # The title artmind used to seed into the note (spec R6: it no
        # longer writes anything but identity there).
        document["title"] = registered_path.stem
    if meta.get("project"):
        document["project"] = str(meta["project"])
    if meta.get("area"):
        document["area"] = str(meta["area"])
    if meta.get("tags"):
        tags = meta["tags"]
        if isinstance(tags, str):
            document["tags"] = [t.strip() for t in tags.split(",")]
        elif isinstance(tags, list):
            document["tags"] = [str(t) for t in tags]

    # Temporal metadata: prefer frontmatter, then the value a previous
    # extraction recorded, then the filesystem. The birthtime differs per
    # machine and checkout, so recomputing it at every extract would churn
    # document.json (and conflict across machines): the value first recorded
    # wins.
    if meta.get("created_on"):
        document["created_on"] = str(meta["created_on"])
    elif prior_staged.get("created_on"):
        document["created_on"] = str(prior_staged["created_on"])
    elif registered_path.exists():
        ctime = registered_path.stat().st_birthtime if hasattr(registered_path.stat(), "st_birthtime") else registered_path.stat().st_ctime
        document["created_on"] = _datetime.datetime.fromtimestamp(ctime, tz=_datetime.timezone.utc).isoformat()

    if meta.get("modified_on"):
        document["modified_on"] = str(meta["modified_on"])
    elif registered_path.exists():
        mtime = registered_path.stat().st_mtime
        document["modified_on"] = _datetime.datetime.fromtimestamp(mtime, tz=_datetime.timezone.utc).isoformat()

    # Legacy support: last_modified is now modified_on
    if "modified_on" in document and "last_modified" not in document:
        document["last_modified"] = document["modified_on"]
    elif registered_path.exists() and "last_modified" not in document:
        mtime = registered_path.stat().st_mtime
        document["last_modified"] = _datetime.datetime.fromtimestamp(mtime, tz=_datetime.timezone.utc).isoformat()

    if meta.get("author"):
        document["author"] = str(meta["author"])
    if meta.get("date"):
        document["date"] = str(meta["date"])

    # ── valid time, derived HERE rather than by a post-write hook ──────────
    # The projection's winner rule is "latest source-document valid_from", so
    # every observation needs its document's valid_from at write time, inside
    # the commit transaction. Deriving it afterwards (as `normalize_time` did)
    # is too late: the rebuild has already run, and the hook that computed it
    # swallowed its own exceptions.
    # (`document_dates` was resolved before any chunk extracted -- see above.)
    document.update(document_dates)
    # Every chunk carries its document's window and its own day when it has one (spec §5.1).
    all_chunks = _date_chunks(all_chunks, document)

    # ── per-document name folding, after ALL chunks ──────────
    # Chunks are extracted in parallel and cannot see each other, so one thing may carry
    # several names; this is the first point at which the whole document's output is seen.
    if chunks_only:
        canonical_names = {}
    else:
        # Names are linked or proposed by the linking call; the document's own entity is folded
        # in code where the schema opts in (`document_entity:`): every chunk names the document it
        # sits in its own way.
        canonical_names = {}
        from artmind import document_entity

        canonical_names, folds = document_entity.fold(
            all_entities, canonical_names, schema,
            title=str(meta.get("title") or registered_path.stem), filename=registered_path.name,
        )
        for done in folds:
            logger.info(
                "Document entity: {} {} name(s) {} {!r}: {}",
                done.entity_class, len(done.folded), "scoped to the document as" if done.scoped else "folded into",
                done.name, "; ".join(done.folded),
            )

    # Linking mode: the document's name variants fold by code, and one narrowed call settles
    # described people and the short names code left ambiguous (spec §6.7).
    document_reveals: dict[str, str] = {}
    if not chunks_only:
        folded, document_reveals, call_drops = _document_names(
            all_entities, schema, model=text_model, debug_dir=llm_debug_dir,
            context_block=_document_context(1),
        )
        for raw, target in folded.items():
            canonical_names.setdefault(raw, target)
        if call_drops.counts:
            document_drops.extend(call_drops)
            _write_drops(document_drops, llm_debug_dir, file_result, registered_path.name)

    # The document's own entity's date, from the document: each chunk fills it
    # from its own passage, and one far from the definition guesses (a contract
    # term's start date for a change note's own date). A defined term
    # (`document_entity.date_labels`, "'Amendment Date' means ...") wins, else the
    # document's own date -- never the ingestion-date default.
    from artmind import document_entity as _document_entity

    owners = [] if chunks_only else _document_entity.own_entities(
        all_entities, canonical_names, schema,
        title=str(meta.get("title") or registered_path.stem), filename=registered_path.name,
    )
    if owners:
        from artmind.temporal import _find_header_date

        labels = _document_entity.date_labels(schema)
        body_text = _parse_md_frontmatter(md_file.read_text(encoding="utf-8"))[1] if md_file.exists() else ""
        own_date = _find_header_date(body_text, labels) if labels else None
        if not own_date and not date_is_only_the_default(schema, document_dates):
            own_date = document_dates.get("_valid_from")
        if own_date:
            all_properties, stamped = _document_entity.stamp_own_dates(
                all_entities, all_properties, canonical_names, owners, schema, own_date,
            )
            for cls, name, prop in stamped:
                logger.info("Document entity: {} {!r} {} = {} (from the document)", cls, name, prop, own_date)

    date_counts: dict = {}
    entity_obs_ids: dict[tuple[str, str], str] = {}
    unstorable_props: list[tuple[str, str, str]] = []
    all_observations, dropped_props = _build_observations(
        all_entities, all_properties, canonical_names, schema, document, counts=date_counts,
        entity_observation_ids=entity_obs_ids if not chunks_only else None,
        scope_token=_document_scope_token(doc_kg_dir.name) if not chunks_only else None,
        unstorable=unstorable_props if not chunks_only else None,
    )
    if not chunks_only and unstorable_props:
        # A declared value that cannot be stored is removed, the entity kept (spec §6.8).
        for cls, key, name in unstorable_props:
            document_drops.add("unstorable_value", item=f"{cls}.{key} ({name})")
        _write_drops(document_drops, llm_debug_dir, file_result, registered_path.name)
    if not chunks_only and document_reveals:
        # A described person the document names: the key of the named person's observation.
        for obs in all_observations:
            if not obs.get("_described") or obs.get("name") not in document_reveals:
                continue
            target = document_reveals[obs["name"]]
            named_obs = next((o for o in all_observations
                              if not o.get("_described") and o.get("entity_class") == obs.get("entity_class")
                              and canonical_names.get(o.get("name"), o.get("name")) == target), None)
            if named_obs is not None:
                obs["_reveals"] = named_obs["key"]
    if not chunks_only:
        # Two occasions of one chunk can share a name: a linked edge names its endpoints by
        # observation id, never by (chunk, name) (the commit would pick the first).
        for rel in all_relationships:
            cid = rel.get("chunk_id")
            src, tgt = entity_obs_ids.get((cid, rel.get("source_id"))), entity_obs_ids.get((cid, rel.get("target_id")))
            if src and tgt:
                rel["source_observation_id"], rel["target_observation_id"] = src, tgt
    if dropped_props:
        file_result["dropped_property_values"] = dropped_props
    if not chunks_only:
        # The document-scoped names this extraction proposed: distinct keys carrying a scope token.
        from artmind.observations import SCOPE_SEP
        from artmind.schema_validate import class_identity

        file_result.pop("proposed_names", None)
        # Names only: an undated occasion is document-keyed too, but it is not a name awaiting review.
        scoped_keys = {o["key"] for o in all_observations
                       if o.get("_scope") == "document" and SCOPE_SEP in o["key"].split("|", 1)[0]
                       and class_identity(schema, o.get("entity_class") or "") == "name"}
        if scoped_keys:
            file_result["proposed_names"] = len(scoped_keys)

    # ── an unchanged note may not shrink to nothing (spec 2026-10-18 §3.2) ────
    # A model answering `[]` reports success, so the failed-step guard above
    # cannot see it. Only for --reextract: the body is unchanged, so an empty
    # answer over a non-empty one is a bad run, not a change to the note.
    if stash is not None and not all_observations and not chunks_only:
        prior = _staged_observation_count(doc_kg_dir)
        if prior:
            file_result["kg_error"] = (
                f"Re-extraction of the unchanged document produced no observations; the previous "
                f"{prior} are kept. Check the provider (llm_calls.log) and re-run."
            )
            logger.error("{}: {}", registered_path.name, file_result["kg_error"])
            _restore_extraction_cache(stash, chunk_data_dir, doc_sha256)
            return None

    # ── the parts (spec 2026-12-10 §6.5), after the loss guard: a part never makes an empty
    # entity extraction look whole ──
    structure_nodes = None
    file_result.pop("parts", None)
    if current_body is not None:
        # The document's structure tree (spec 2026-12-10 §6.2), parsed once: staged below and read
        # by the parts step.
        from artmind import structure

        structure_nodes = structure.parse(current_body)
    if not chunks_only and structure_nodes is not None:
        from artmind.parts.classify import part_classes

        if part_classes(schema):
            try:
                prior_rows = json.loads((doc_kg_dir / "observations.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prior_rows = []
            try:
                part_obs, part_rels, part_counts, part_drops = _stage_parts(
                    structure_nodes, current_body, schema=schema, domain=domain, document=document,
                    chunks=all_chunks, observations=all_observations,
                    prior_observations=prior_rows if isinstance(prior_rows, list) else [],
                    folder=doc_kg_dir.name, title=str(meta.get("title") or registered_path.stem),
                    filename=registered_path.name, cache_dir=chunk_data_dir, model=text_model,
                    debug_dir=llm_debug_dir, context_block=_document_context(1),
                    vocabulary=linking_vocab,
                )
            except _PartsFailed as exc:
                file_result["kg_error"] = f"{registered_path.name}: {exc}; the staged extraction is unchanged."
                logger.error("{}", file_result["kg_error"])
                _restore_extraction_cache(stash, chunk_data_dir, doc_sha256)
                return None
            all_observations.extend(part_obs)
            all_relationships.extend(part_rels)
            file_result["parts"] = part_counts
            if part_drops.counts:
                document_drops.extend(part_drops)
                _write_drops(document_drops, llm_debug_dir, file_result, registered_path.name)
    # ── the summary tree (spec 2026-11-01 §1.2): every domain, after extraction ──
    # A chunk with no entry is retried by the next run (or `ingest summarise`); a
    # failure never fails the file.
    _sp = document.get("source_path") or document.get("path")
    _doc_location = str(Path(_sp).parent) if _sp else None
    summaries, summary_failures = _summarise_chunks(
        all_chunks, schema=schema, title=document.get("title") or document.get("name"),
        model=text_model, debug_dir=llm_debug_dir,
        # A document moved from another domain or name carries its summaries
        # with it: they are keyed by chunk text, prompt version and model.
        prior=_read_summaries(doc_kg_dir) or (
            _read_summaries(Path(file_result["baseline_folder"])) if file_result.get("baseline_folder") else None
        ),
        max_workers=max_workers, location=_doc_location,
    )
    if summary_failures:
        file_result["summary_failed_chunks"] = summary_failures
        logger.warning("{}: {} chunk summary(ies) failed; the next run retries them",
                       registered_path.name, len(summary_failures))

    # One atomic swap (spec 2026-09-26 R2): Obsidian Git's timer commit must
    # never see a half-written folder. The chunk cache under chunks/<sha>/
    # and anything else already in doc_kg_dir are carried over.
    staged_files = {
        "document.json": document,
        "chunks.json": [strip_embeddings(c) for c in all_chunks],
        "relationships.json": all_relationships,
        "observations.json": all_observations,
    }
    staged_files[summary_tree.SUMMARIES_FILE] = summaries
    if structure_nodes is not None:
        # The document's structure tree (spec 2026-12-10 §6.2): spans and labels, no body text.
        from artmind import structure

        staged_files[structure.STRUCTURE_FILE] = structure.to_json(structure_nodes)
    if context_summary is not None:
        # Written here, with the extraction it served, not when it was made: a
        # refused extraction leaves the staging folder as it was.
        staged_files[DOCUMENT_CONTEXT_FILE] = context_summary
    write_staging(doc_kg_dir, staged_files)
    # Only a staged extraction reports its date counts (job-status `date_counts`).
    file_result["date_counts"] = date_counts
    _drop_extraction_stash(stash)
    # The document now has its staging folder under this name and domain; the
    # one its baseline came from (a note moved or re-domained since) is stale.
    _remove_superseded_staging(file_result.get("baseline_folder"), doc_kg_dir, doc_id)

    elapsed = time.monotonic() - t0
    final_statuses = _get_chunk_statuses(doc_sha256)
    failed_count = sum(
        1 for s in final_statuses.values()
        if "failed" in (s["entities_status"], s["properties_status"], s["relationships_status"])
    )
    logger.info(
        "KG extraction done in {:.1f}s | chunks={} entities={} observations={} "
        "properties={} relationships={} | chunks_with_failures={} dropped_property_values={}",
        elapsed,
        chunk_count,
        len(all_entities),
        len(all_observations),
        len(all_properties),
        len(all_relationships),
        failed_count,
        sum(n for keys in dropped_props.values() for n in keys.values()),
    )
    logger.info("{}: {}", registered_path.name, _date_counts_line(date_counts))
    return doc_kg_dir


def _merge_relabeled(
    tx, base_label: str, history_label: str, id_value: str, props: dict, *, replace: bool = True,
    recorded_at: str | None = None, keep_retired: bool = False,
) -> None:
    """`MERGE` a node by `id`, whichever of `base_label` / `history_label` it
    currently carries (or neither, if this id is new), and leave it under
    `base_label` holding `props`.

    Necessary because retraction is a **label swap** now (Phase 4's
    :DocumentHistory/:DocChunkHistory/:ObservationHistory), not a `_status`
    property set. Step 2 of `_commit_document_tx` (`_retract_prior_version`)
    relabels the PRIOR version's chunks/observations to their History
    counterpart before this step writes the new version — and content that is
    stable across versions (a chunk's id is `{doc_id}_{seq}`, deterministic
    regardless of edits; an observation's id is deterministic per chunk +
    canonical name + class + domain) reuses the exact same id both times. A
    plain `MERGE (n:{base_label} {{id: $id}})` would not find that id under
    `history_label` — MERGE's label is part of the match pattern — and would
    silently CREATE A SECOND node with the same id under `base_label`,
    breaking "entities are MERGEd on a deterministic id, never
    delete-and-recreate" one level down (a duplicate observation/chunk, not a
    duplicate entity, but the same defect: elementId churn, and a stale
    History twin left orphaned behind it). Both label branches below are
    indexed lookups (each label carries its own id uniqueness
    constraint/index), so this stays index-backed rather than falling back to
    an unlabelled scan across the whole graph.

    `replace` picks `SET n = $props` (full replace — an observation is a
    complete statement of what one chunk said, so a stale property from a
    previous write must not survive) vs `SET n += $props` (additive — a
    DocChunk's filing metadata / char offsets accrete the way they always
    have).

    Record time (spec 2026-11-15 §6.1): `recorded_at` (UTC, one per commit) is
    stamped as `_recorded_at` on a new node. A node found under either label
    keeps its first `_recorded_at` and its `_revived_at` -- both read before
    `SET n = $props` wipes them -- and loses `_retired_at` / `_retired_by`.
    Only a node that was in `history_label` before this commit is revived (gains
    `_revived_at`): one this same commit demoted (step 2 of
    `_commit_document_tx`) carries `_retired_at = $recorded_at` and is a
    re-write, not a revive.

    `keep_retired` (a commit of a document a lifecycle record keeps retired):
    nothing is revived and every node keeps its `_retired_at` / `_retired_by`,
    so step 5b's re-retirement leaves the original retirement in place.
    """
    set_clause = "SET n = $props" if replace else "SET n += $props"
    tx.run(
        f"""
        OPTIONAL MATCH (o1:{base_label} {{id: $id}})
        OPTIONAL MATCH (o2:{history_label} {{id: $id}})
        WITH coalesce(o1, o2) AS existing,
             o1 IS NULL AND o2 IS NOT NULL AND o2._retired_at <> $recorded_at AND NOT $keep_retired AS revived
        WITH existing, revived, existing._recorded_at AS old_recorded, existing._revived_at AS old_revived,
             existing._retired_at AS old_retired_at, existing._retired_by AS old_retired_by
        FOREACH (_ IN CASE WHEN existing IS NULL THEN [1] ELSE [] END |
            CREATE (n:{base_label} {{id: $id}})
            {set_clause}
            SET n._recorded_at = $recorded_at
        )
        FOREACH (n IN CASE WHEN existing IS NOT NULL THEN [existing] ELSE [] END |
            {set_clause}
            SET n._recorded_at = coalesce(old_recorded, $recorded_at),
                n._revived_at = CASE WHEN revived THEN $recorded_at ELSE old_revived END,
                n._retired_at = CASE WHEN $keep_retired THEN old_retired_at END,
                n._retired_by = CASE WHEN $keep_retired THEN old_retired_by END
            SET n:{base_label}
            REMOVE n:{history_label}
        )
        """,
        id=id_value, props=props, recorded_at=recorded_at, keep_retired=keep_retired,
    )


#: `document.json`'s `source_kind` for an `artmind update` staging folder
#: (`update.write_user_chat`). Committed as a `:UserChat`, not a `:Document`.
USER_CHAT_SOURCE_KIND = "user_chat"
#: The folder-name prefix of an `artmind update` staging folder,
#: `kg/<domain>/update__<session_id>__<draft_id>/`.
UPDATE_FOLDER_PREFIX = "update__"


def _write_observations(
    tx, observations: list[dict], doc_id: str, *, source_label: str = "DocChunk", recorded_at: str | None = None,
    keep_retired: bool = False,
) -> int:
    """Write this document version's observations.

    Immutable records: written whole, never merged into and never patched. The
    id is deterministic (chunk + canonical name + class + domain), so a
    re-write of the same content replaces in place rather than duplicating —
    see `_merge_relabeled` for why that requires matching across both the
    `:Observation` and `:ObservationHistory` labels, not just the former.

    Each observation is a complete statement of what one chunk said, replaced
    whole (never `+=`) — a `+=` would let a property from a previous version
    of the same chunk survive into this one.

    `source_label="UserChat"` (an `artmind update`): every observation is
    `EXTRACTED_FROM` the `:UserChat` whose id is `doc_id`, not a chunk.
    """
    for observation in observations:
        _merge_relabeled(tx, "Observation", "ObservationHistory", observation["id"], observation,
                         recorded_at=recorded_at, keep_retired=keep_retired)
        chunk_id = observation.get("chunk_id")
        if source_label == "UserChat":
            tx.run(
                """
                MATCH (o:Observation {id: $id})
                MATCH (c:UserChat {id: $doc_id})
                MERGE (o)-[:EXTRACTED_FROM]->(c)
                """,
                id=observation["id"], doc_id=doc_id,
            )
        elif chunk_id:
            tx.run(
                """
                MATCH (o:Observation {id: $id})
                MATCH (c:DocChunk {id: $chunk_id})
                MERGE (o)-[:EXTRACTED_FROM]->(c)
                """,
                id=observation["id"], chunk_id=chunk_id,
            )
    logger.debug("Neo4j: wrote {} observation(s) for {}", len(observations), doc_id)
    return len(observations)


def _undated_name(value: str) -> str:
    from artmind.observations import normalize_name, strip_occasion_date

    return normalize_name(strip_occasion_date(value))


def _observation_lookup(observations: list[dict]) -> tuple[dict, dict]:
    """Two ways to resolve a relationship endpoint's raw extracted name back to
    one of this document's own `:Observation` ids.

    `by_chunk` is the precise match: a relationship is itself chunk-scoped
    (extracted from that chunk's own raw entities), so its `source_name` /
    `target_name` should resolve to an observation from the *same* chunk.
    `by_name` is the doc-wide fallback (first occurrence wins) for the rare
    case a relationship's chunk_id doesn't line up exactly. Both raw `name`
    and `canonical_name` are indexed, since a relationship extractor may echo
    either back.
    """
    by_chunk: dict[tuple[str, str], str] = {}
    by_name: dict[str, str] = {}
    for o in observations:
        chunk_id = o.get("chunk_id")
        for field in ("name", "canonical_name"):
            value = o.get(field)
            if not value:
                continue
            if chunk_id:
                by_chunk.setdefault((chunk_id, value), o["id"])
            by_name.setdefault(value, o["id"])
    return by_chunk, by_name


def _undated_lookup(observations: list[dict]) -> dict[tuple[str, str], set[str]]:
    """`(chunk_id, undated normalised name) -> observation ids`: the fallback for a raw name
    that is no observation's own -- a same-day variant of an occasion ("Tennis today" beside
    "Tennis") folds onto one observation and keeps only the first raw name. Used only when it
    names exactly one observation of the chunk; two days of "Tennis" stay unresolved rather
    than guessed (spec 2026-11-15 §5.2). Only occasion observations (a key carrying
    `OCCASION_SEP`) take part: a name-identity name is never matched through it."""
    from artmind.observations import OCCASION_SEP

    out: dict[tuple[str, str], set[str]] = {}
    for o in observations:
        chunk_id = o.get("chunk_id")
        if not chunk_id or OCCASION_SEP not in (o.get("key") or ""):
            continue
        for field in ("name", "canonical_name"):
            if o.get(field):
                out.setdefault((chunk_id, _undated_name(o[field])), set()).add(o["id"])
    return out


def _observation_keys(observations: list[dict]) -> dict[str, str]:
    """Observation id -> its aggregate key string. Two *different* chunk-scoped
    observations (different ids) commonly share one key — canonicalization
    folding "Rate A" and "Rate A alias" onto the same entity, say — and a
    relationship between them is a self-loop at the aggregate the projection
    will actually build, even though their raw observation ids differ."""
    return {o["id"]: o.get("key") for o in observations if o.get("id")}


_RELATION_STRUCTURAL_KEYS = frozenset({
    "source_id", "source_name", "target_id", "target_name",
    "rel_type", "chunk_id", "doc_id", "bidirectional",
    "source_observation_id", "target_observation_id",
})


def _write_relation_observations(
    tx, relationships: list[dict], document: dict, observations: list[dict], *, recorded_at: str | None = None,
) -> int:
    """The immutable, chunk-scoped record of one extracted relationship:
    `(:Observation)-[:ASSERTS_RELATION {rel_type, doc_id, chunk_id, ...}]->(:Observation)`.

    Never merged or patched — like every other observation, it is written
    whole and replaced in place by its deterministic id on a re-write. This is
    the raw layer the projection rebuild aggregates into `RELATES_TO` entity
    edges (see `projection.py`); nothing here touches `:Entity` directly.

    Whatever a relationship extraction carries beyond the structural fields
    (e.g. a schema's own `relates_to` declaration adding "role" or "since")
    flattens onto the edge via `_flatten_props` — nested objects dropped with
    a warning, never JSON-blobbed, same discipline as everywhere else. These
    per-instance properties live only here; the aggregate `RELATES_TO` edge
    carries just `rel_type` plus `observation_count`/`chunk_ids`/`doc_ids`
    and, from a linking extraction, a merged `role` / `_derivation` (see
    `projection._group_relations`); there is no merge policy for arbitrary per-instance properties across many
    contributing observations, the same reason a scalar Entity property is
    never unioned.

    The `relationships` prompt template asks the extractor for a nested
    `properties: object` field per relationship (rel_type-specific detail —
    same shape as the entities prompt's own `properties` step), so it must be
    unwrapped here before flattening, exactly like `_build_observations` does
    for entities (`props_by_id = {..., p.get("properties", {})}`). Passing
    `rel.items()` straight through without this unwrap silently drops the
    entire payload every time, since `_flatten_props`/`_neo4j_value` correctly
    refuses a nested dict — found live during the Phase 8 cutover re-ingest.

    Endpoints are resolved against **this document's own observations** —
    the same limitation the pre-Phase-4 writer always had: a relationship
    whose endpoint wasn't itself extracted as an entity in this document is
    silently dropped, because there is nothing here to resolve it against.

    A relationship may instead name its endpoints outright with
    `source_observation_id` / `target_observation_id` (`ingest table2graph`
    does: its endpoints are known by construction, and resolving them by
    name would be ambiguous whenever two rows render the same name). An id
    that isn't one of this document's observations is dropped the same way.

    An edge keeps the `_recorded_at` of the commit that created it (spec
    2026-11-15 §6.1); `SET r = $props` would wipe it, so it is read first.
    """
    from artmind.observations import relation_observation_id

    by_chunk, by_name = _observation_lookup(observations)
    undated = _undated_lookup(observations)
    obs_keys = _observation_keys(observations)

    def _resolve(name: str | None, chunk_id: str | None) -> str | None:
        if not name:
            return None
        if chunk_id and (chunk_id, name) in by_chunk:
            return by_chunk[(chunk_id, name)]
        ids = undated.get((chunk_id, _undated_name(name))) if chunk_id else None
        if ids and len(ids) == 1:  # a same-day variant folded onto one observation of this chunk
            return next(iter(ids))
        return by_name.get(name)

    def _endpoint(rel: dict, side: str, chunk_id: str | None) -> str | None:
        explicit = rel.get(f"{side}_observation_id")
        if explicit:
            return explicit if explicit in obs_keys else None
        return _resolve(rel.get(f"{side}_name"), chunk_id)

    written = 0
    for rel in relationships:
        rel_type = re.sub(r"[^A-Za-z0-9_]", "_", rel.get("rel_type", "")).upper()
        if not rel_type or rel_type == "EXTRACTED_FROM":
            # Entity->DocChunk provenance is carried by observations now.
            continue
        if rel_type in RESERVED_REL_TYPES:
            logger.warning(
                "Neo4j: reserved rel_type skipped ({} -[{}]-> {}); "
                "only artmind-owned machinery may assert this rel_type",
                rel.get("source_name"), rel_type, rel.get("target_name"),
            )
            continue

        chunk_id = rel.get("chunk_id")
        source_obs = _endpoint(rel, "source", chunk_id)
        target_obs = _endpoint(rel, "target", chunk_id)
        if not source_obs or not target_obs:
            continue
        # Self-loop check is at the AGGREGATE key, not the raw observation id:
        # two distinct chunk-scoped observations commonly canonicalize onto
        # the same entity, and the projection would build a genuine self-loop
        # from them even though source_obs != target_obs here.
        if source_obs == target_obs or obs_keys.get(source_obs) == obs_keys.get(target_obs):
            continue

        rel_doc_id = rel.get("doc_id") or document.get("id", "")
        nested_props = rel.get("properties")
        rel_props = _flatten_props({
            **{k: v for k, v in rel.items()
               if k not in _RELATION_STRUCTURAL_KEYS and k != "properties"},
            **(nested_props if isinstance(nested_props, dict) else {}),
        })
        pairs = [(source_obs, target_obs)]
        if rel.get("bidirectional"):
            pairs.append((target_obs, source_obs))

        for src_obs, tgt_obs in pairs:
            edge_id = relation_observation_id(chunk_id or "", src_obs, rel_type, tgt_obs)
            tx.run(
                """
                MATCH (s:Observation {id: $src})
                MATCH (t:Observation {id: $tgt})
                MERGE (s)-[r:ASSERTS_RELATION {id: $id}]->(t)
                WITH r, r._recorded_at AS old_recorded
                SET r = $props
                SET r.id = $id, r.rel_type = $rel_type, r.doc_id = $doc_id, r.chunk_id = $chunk_id,
                    r._recorded_at = coalesce(old_recorded, $recorded_at)
                """,
                src=src_obs, tgt=tgt_obs, id=edge_id,
                rel_type=rel_type, doc_id=rel_doc_id, chunk_id=chunk_id or "",
                props=rel_props, recorded_at=recorded_at,
            )
            written += 1
    return written


def _record_now() -> str:
    """Record time is UTC (spec 2026-11-15 §6.1). A seam: tests pin it."""
    return datetime.now(_datetime.timezone.utc).isoformat()


def _key_tuple(key: str) -> tuple[str, str, str] | None:
    parts = str(key).split("|")
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 else None


def _propose_reveals(tx, observations: list[dict], title: str | None) -> int:
    """One same-as proposal (`sameas.propose`, source `document`) for every distinct
    (named key, described key) pair of the observations' `_reveals`. Returns how many were written."""
    from artmind import sameas

    pairs = {(o["_reveals"], o["key"]) for o in observations if o.get("_reveals") and o.get("key")}
    written = 0
    for named_key, described_key in sorted(pairs):
        canonical, member = _key_tuple(named_key), _key_tuple(described_key)
        if canonical is None or member is None:
            continue
        try:
            if sameas.propose(tx, canonical, [member], source="document",
                              reason=f"revealed in {title or 'the document'}"):
                written += 1
        except Exception as e:
            logger.warning("same-as proposal for {} not written: {}", described_key, e)
    return written


def _commit_document_tx(tx, staged: dict, defer_rebuild: bool = False) -> dict:
    """Everything one document's commit does to the graph, in ONE transaction.

    Order matters: the prior version is demoted *before* the new observations
    land (so a re-ingest replaces rather than accretes), the affected key set
    is captured from **both** versions, and the projection rebuild runs last —
    inside this same transaction.

    **A failure anywhere here fails the whole commit**, deliberately. The
    pre-redesign temporal and supersession hooks caught their own exceptions
    and logged a warning, which meant a broken projection looked exactly like
    a healthy one from the outside. A silently-skipped projection is a
    silently-stale query layer.

    An `artmind update` staging folder (`document.json`'s `source_kind` is
    `USER_CHAT_SOURCE_KIND`) commits the same way, with one difference: its
    provenance node is a `:UserChat` (the user's own words), not a
    `:Document` with chunks, and its observations are `EXTRACTED_FROM` it.
    `update confirm` and `vault sync`'s replay both reach this function with
    the same folder, so the two write the same graph (spec 2026-09-26 §7).
    """
    from artmind import projection, same_as, sync_state
    from artmind.catalogue import state as catalogue_state
    from artmind.observations import key_string

    document = staged["document"]
    domain = staged["domain"]
    doc_id = document["id"]
    source_label = "UserChat" if document.get("source_kind") == USER_CHAT_SOURCE_KIND else "Document"
    if source_label == "UserChat":
        # The PART_OF Cypher below is hardcoded to `(d:Document {id: $doc_id})`
        # — a UserChat folder's provenance node is `:UserChat`, not `:Document`,
        # so that MATCH would silently match nothing and MERGE would no-op,
        # while `summary["chunks"]` below still reports the chunks as written.
        # A UserChat staging folder must never carry chunks (its provenance is
        # raw_text, not DocChunks) — fail loudly here instead of silently
        # mis-linking.
        assert not staged["chunks"], "a UserChat staging folder must not carry chunks (its provenance is raw_text, not DocChunks)"
    summary: dict = {}
    # Record time (spec 2026-11-15 §6.1): one UTC timestamp for everything this commit writes.
    recorded_at = _record_now()

    # 1. The prior version's keys — set 2 of the affected-key union. Captured
    #    BEFORE anything changes, because a rename between versions strands the
    #    old key and nothing else would ever name it again.
    prior_keys = projection.keys_for_document(tx, doc_id)

    # 2. Demote the prior version.
    retired_by = f"version:{document.get('version') or 1}"
    summary["retracted"] = _retract_prior_version(tx, domain, doc_id, retired_by=retired_by, retired_at=recorded_at)
    # A document a lifecycle record keeps retired (step 5b): its nodes are written without being
    # revived and keep their original `_retired_at` / `_retired_by` (spec 2026-11-15 §6.1).
    keep_retired = bool(staged.get("retired")) and source_label == "Document"

    # 3. Document + chunks. A re-ingest of a document `docs retire` had moved
    #    to :DocumentHistory revives that same node rather than creating a
    #    duplicate under :Document (see _merge_relabeled); when the working
    #    tree holds a lifecycle record for it, step 5b re-retires the node in
    #    this same transaction.
    document_props = _flatten_props(document)
    if source_label == "Document":
        # The merge is additive, so the document's end is set from staging every time: a stated
        # end, else none, kept also as `_doc_valid_to` (what `unsupersede` restores). A
        # supersession's end is not staged; step 5c derives it again (the earlier of the two).
        document_props.setdefault("_valid_to", None)
        document_props["_doc_valid_to"] = document_props["_valid_to"]
        document_props["_valid_to_by"] = None
    _merge_relabeled(tx, source_label, f"{source_label}History", doc_id, document_props, replace=False,
                     recorded_at=recorded_at, keep_retired=keep_retired)
    # 3b. The staging folder's fingerprint (spec 2026-09-26 §6 A3): `vault
    #     sync` skips a committed folder whose fingerprint the graph already
    #     carries -- on a shared graph, the machine that ingested it wrote it.
    #     Every path that commits a staged folder (ingest, table2graph,
    #     write-to-graph, pull-kg, archive restore, dashboard import, vault
    #     sync) reaches this line through `_write_to_neo4j`/`_load_staged`.
    sync_state.set_document_fingerprint(tx, doc_id, staged.get("fingerprint"), label=source_label)
    title = document.get("title") or document.get("name")
    # The ids this version writes, by History label (step 5b's restamp of a retired document).
    written: dict[str, list] = {
        "ObservationHistory": [o["id"] for o in staged["observations"] if o.get("id")],
        "DocChunkHistory": [c["id"] for c in staged["chunks"]],
        "DocPassageHistory": [],
        "DocSummaryHistory": [],
    }
    for chunk in staged["chunks"]:
        # Chunks carry no vector any more (spec 2026-10-31 §1): every text-retrieval
        # vector lives on the chunk's passages, written right below without one and
        # filled by the post-commit passage sweep.
        chunk_props = _flatten_props({k: v for k, v in chunk.items() if k != "embedding"})
        # The merge is additive, so a date the chunk no longer carries is removed explicitly
        # (`SET n += {k: null}` removes `k`).
        chunk_props.update({k: None for k in CHUNK_DATE_KEYS if k not in chunk_props})
        chunk_props["_valid_to_by"] = None  # a supersession's end: step 5c derives it again
        # additive (replace=False): a chunk's filing metadata / char offsets
        # accrete the way they always have — see _merge_relabeled for why the
        # label-pair match is needed at all (a same-doc_id re-ingest reuses
        # this same deterministic chunk id, and step 2 just relabelled the
        # prior version's chunk to :DocChunkHistory earlier in this same
        # transaction).
        _merge_relabeled(tx, "DocChunk", "DocChunkHistory", chunk["id"], chunk_props, replace=False,
                         recorded_at=recorded_at, keep_retired=keep_retired)
        tx.run(
            """
            MATCH (c:DocChunk {id: $id})
            MATCH (d:Document {id: $doc_id})
            MERGE (c)-[:PART_OF]->(d)
            """,
            id=chunk["id"],
            doc_id=chunk["doc_id"],
        )
        passage_rows = passages.passage_rows(chunk, title)
        written["DocPassageHistory"] += [row["id"] for row in passage_rows]
        passage_store.write_chunk_passages(tx, chunk["id"], passage_rows,
                                           recorded_at=recorded_at, retired_by=retired_by,
                                           keep_retired=keep_retired)
    summary["chunks"] = len(staged["chunks"])
    summary["passage_chunk_ids"] = [chunk["id"] for chunk in staged["chunks"]]

    # 3c. The summary tree (spec 2026-11-01 §1.4). A Document only: an update
    #     folder (UserChat) has no chunks and no summaries.
    if source_label == "Document":
        summary_rows = summary_store.summary_rows(
            staged.get("summaries"), {**document, "_domain": domain}, chunks=staged["chunks"],
        )
        written["DocSummaryHistory"] = [row["id"] for row in summary_rows]
        summary["summaries"] = summary_store.write_document_summaries(
            tx, doc_id, summary_rows,
            recorded_at=recorded_at, retired_by=retired_by, keep_retired=keep_retired,
        )

    # 4. Observations.
    observations = staged["observations"]
    if source_label == "UserChat":
        summary["observations"] = _write_observations(
            tx, observations, doc_id, source_label="UserChat", recorded_at=recorded_at)
    else:
        summary["observations"] = _write_observations(
            tx, observations, doc_id, recorded_at=recorded_at, keep_retired=keep_retired)

    incoming_keys = {
        (o["key"].split("|")[0], o["key"].split("|")[1], o["key"].split("|")[2])
        for o in observations if o.get("key") and o["key"].count("|") == 2
    }

    # 4b. Retractions — any observation just written that carries `_retracts`
    #     demotes its target to history (or deletes the target relationship
    #     edge) before the rebuild runs. The target's own key may differ from
    #     anything else this document touched, so it joins `incoming_keys` —
    #     `affected_keys` doesn't distinguish why a key is in scope, only that
    #     it is.
    retracted_keys = projection.apply_retractions(tx, observations, retired_at=recorded_at)
    incoming_keys |= retracted_keys
    summary["retracted_observations"] = sorted(key_string(k) for k in retracted_keys)

    # 5. Relationship observations — raw, immutable ASSERTS_RELATION edges
    #    between this document's own Observation nodes. Written before the
    #    rebuild (not after, as the old direct-to-Entity writer required):
    #    the rebuild's relationship aggregation reads ASSERTS_RELATION, so it
    #    has to exist first, and both endpoints are already guaranteed to be
    #    in `incoming_keys` (a relationship's endpoints are always entities
    #    extracted in this same document) — no separate key-tracking needed.
    summary["relationships"] = _write_relation_observations(
        tx, staged["relationships"], document, observations, recorded_at=recorded_at,
    )

    # 5a. A described person the document names (`_reveals`) is proposed as the named person's
    #     same-as member, never merged: the described key carries this document's scope token, so
    #     the proposal is bounded to this document. A refused or failed proposal is logged and
    #     never fails the commit.
    summary["reveals_proposed"] = _propose_reveals(tx, observations, title)

    # 5b. A retired document stays retired (spec 2026-09-26 §15 A10): step 3
    #     moved its node back under :Document, so a lifecycle record for it moves the version
    #     just written straight back to history. `affected_keys` below already
    #     holds its keys, so the rebuild drops what only it asserted.
    if staged.get("retired") and source_label == "Document":
        from artmind.lifecycle import _transition

        # Nodes that were retired keep their `_retired_at` / `_retired_by` (`keep_retired`
        # above); only nodes new in this version are stamped, at this commit's timestamp,
        # by whatever the lifecycle record says retired the document.
        _transition(tx, doc_id, to_history=True, rebuild=False, at=recorded_at,
                    retired_by=staged.get("retired_by") or "retire", keep_retired=True)
        # The prior version's rows this version did not write again were already in history,
        # so step 2 never demoted them: they still carry the retirement's stamp, and a restore
        # would revive them. They are this version's predecessors.
        _restamp_prior_version(tx, doc_id, written, retired_by)
        summary["retired"] = True

    # 5c. Ends of validity (spec 2026-11-15 §7.2): the rewrites above cleared any supersession
    #     end on this document's nodes (staging never carries one), so they are derived again
    #     from the SUPERSEDES edges into it, in this transaction, before the rebuild reads them
    #     (a stated end later than the supersession's is closed again at the supersession's).
    #     The documents this one supersedes are restated too: their ends fall back to this
    #     document's `_valid_from`, which this commit may have changed. Their keys join the
    #     rebuild, and their domains are bumped.
    if source_label == "Document":
        from artmind import supersession_records

        supersession_records.restate_validity(tx, doc_id)
        for older in supersession_records.restate_superseded(tx, doc_id):
            incoming_keys |= set(projection.keys_for_document(tx, older))
            catalogue_state.bump_for_document(tx, older)

    # 6. The affected-key union, then the rebuild — which now also aggregates
    #    RELATES_TO edges for every key it touches.
    keys = projection.affected_keys(
        incoming=list(incoming_keys),
        prior=list(prior_keys),
        same_as_groups=same_as.groups_touching(incoming_keys | prior_keys),
    )
    if defer_rebuild:
        # Directory ingest: one full rebuild at the end instead of N incremental
        # ones. The keys still have to come back to the caller, since the sweep
        # is scoped to them.
        summary["deferred_keys"] = sorted(keys)
        summary["projection"] = {"deferred": True}
    else:
        summary["projection"] = projection.rebuild(
            tx, keys, synthesis_loader=lambda ks: projection.load_synthesis_batch(tx, ks), recorded_at=recorded_at,
        )
        summary["deferred_keys"] = []
    summary["affected_keys"] = sorted(keys)

    # 7. The catalogue's change counter, in this same transaction (spec
    #    2026-11-02 §3). A deferred rebuild bumps again when it runs.
    catalogue_state.bump(tx, [domain])

    return summary


def _restamp_prior_version(tx, doc_id: str, written: dict[str, list], retired_by: str) -> None:
    """A retired document's commit: History rows of `doc_id` that a retirement moved
    (`lifecycle.REVIVABLE`) and that this version did not write (`written`, ids by
    History label) are an earlier version's, so they take `retired_by` (`version:<n>`)
    and a restore leaves them where they are. `_retired_at` is kept."""
    from artmind.lifecycle import REVIVABLE

    for label, ids in written.items():
        tx.run(
            f"MATCH (x:{label} {{doc_id: $doc_id}}) WHERE NOT x.id IN $ids AND {REVIVABLE.format(v='x')} "
            "SET x._retired_by = $by",
            doc_id=doc_id, ids=ids, by=retired_by,
        )


def _load_staged(doc_kg_dir: Path, domain: str) -> dict | None:
    """Read the staged JSON one document's commit needs.

    `chunks.json` carries no vectors (see `strip_embeddings`); passages are
    embedded by the passage sweep, not here.

    `fingerprint` is taken from the files' bytes as they are on disk, before
    any parsing (`sync_state.staging_fingerprint`), so it equals what `vault
    sync` computes from the same files' committed blobs.

    `retired` says whether this working tree holds a lifecycle record
    retiring the document (`artmind.lifecycle_records`), which the commit
    honours.
    """
    from artmind import lifecycle_records, sync_state

    def _load(name: str, default=None):
        path = doc_kg_dir / name
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    try:
        chunks = _load("chunks.json", [])
        document = _load("document.json")
        return {
            "domain": domain,
            "document": document,
            "chunks": chunks,
            "observations": _load("observations.json", []),
            "relationships": _load("relationships.json", []),
            "summaries": _load(summary_tree.SUMMARIES_FILE),
            "fingerprint": sync_state.folder_fingerprint(doc_kg_dir),
            "retired": lifecycle_records.retired_in_working_tree(
                document.get("id") if isinstance(document, dict) else None
            ),
            "retired_by": lifecycle_records.retired_by_in_working_tree(
                document.get("id") if isinstance(document, dict) else None
            ),
        }
    except Exception as e:
        logger.error("Failed to load KG JSON files from {}: {}", doc_kg_dir, e)
        return None


def _write_to_neo4j(doc_kg_dir: Path, domain: str | None = None, defer_rebuild: bool = False) -> dict | None:
    """Commit one staged document to Neo4j in a single transaction.

    Returns the commit summary, or None if the staged files could not be read.
    A Neo4j failure **raises** — it is the caller's job to decide what a failed
    commit means, and the old `return False` let callers treat a failed graph
    write as a soft outcome.
    """
    env = load_env()
    embedding_dim = int(env.get("ARTMIND_KG_EMBEDDING_DIMENSIONS", "768"))

    staged = _load_staged(doc_kg_dir, domain or "")
    if not staged or not staged.get("document"):
        return None
    staged["domain"] = domain or staged["document"].get("_domain", "")

    from artmind.graph_query import neo4j_session

    with neo4j_session() as session:
        _ensure_neo4j_schema(session, embedding_dim)
        summary = session.execute_write(_commit_document_tx, staged, defer_rebuild)

    logger.info(
        "Neo4j commit: {} — {} chunk(s), {} observation(s), projection {}",
        staged["document"].get("name", doc_kg_dir.name),
        summary["chunks"], summary["observations"], summary["projection"],
    )
    return summary


def write_to_graph(doc_kg_dir: Path, domain: str | None = None) -> bool:
    """Write staged KG JSON to Neo4j. Safe to re-run after fixing Neo4j issues."""
    try:
        return _write_to_neo4j(doc_kg_dir, domain) is not None
    except Exception as e:
        logger.error("Neo4j write failed for {}: {}", doc_kg_dir, e)
        return False


def commit_to_graph(doc_kg_dir: Path, domain: str, defer_rebuild: bool = False) -> bool:
    """Commit one staged document: chunks, observations and the projection
    rebuild, in a single transaction, followed by the post-commit embed sweep.

    This is the single convergence point for all three ingestion sources
    (extract, pull-from-repo, import-bundle).

    **The rebuild is a step inside this commit, not a hook after it.** The
    pre-redesign version ran temporal normalization and supersession detection
    here as best-effort hooks that caught their own exceptions and logged a
    warning — so a broken projection was indistinguishable from a healthy one.
    Now a projection failure fails the commit and nothing lands.

    Two **embed sweeps** deliberately run after the transaction has committed:
    they call the embedding service, which a transaction cannot do. The
    entity sweep is scoped to the keys this commit dirtied, and it never
    nulls an embedding — an entity it cannot embed keeps its old vector and
    stays flagged for the next sweep. The chunk sweep is scoped the same
    way, to the chunk ids this commit's own `staged["chunks"]` loop found
    still missing a vector (`summary["unembedded_chunk_ids"]`) — not a
    full-graph `:DocChunk` scan, which is what makes it safe to run
    unconditionally on every commit instead of only from the CLI.

    `defer_rebuild` is the directory path: per-document observation writes,
    then one full rebuild at the end (see `rebuild_projection`).
    """
    try:
        summary = _write_to_neo4j(doc_kg_dir, domain, defer_rebuild=defer_rebuild)
    except Exception as e:
        logger.error("commit_to_graph: transaction failed for {}: {}", doc_kg_dir, e)
        return False
    if summary is None:
        return False

    if not defer_rebuild:
        _sweep_embeddings(domain, summary.get("affected_keys") or [])
        _sweep_passages(summary.get("passage_chunk_ids") or [])
    return True


class SweepSkipped(RuntimeError):
    """A strict embed sweep could not run at all (Neo4j or the embedding
    service unreachable). Its message is what `sweep_errors` reports."""


def _sweep_embeddings(domain: str, keys: list, *, strict: bool = False) -> int:
    """Post-commit embed sweep, scoped to the affected keys.

    Never fatal by default: the commit already succeeded and the graph is
    correct. An entity the sweep could not embed keeps `embedding_stale =
    true` and is picked up next time, which is the whole point of flagging
    rather than nulling. `strict=True` (the rebuild paths) raises
    `SweepSkipped` when the sweep could not run at all, so a dead connection
    is reported instead of reading as "nothing to embed".
    """
    if not keys:
        return 0
    try:
        from artmind.graph_query import neo4j_session

        env = load_env()
        embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
        with neo4j_session() as session:
            return embed_missing_entity_embeddings(session, domain, embed_model, keys=keys)
    except Exception as e:
        logger.warning(
            "Embed sweep skipped for {} ({}); entities stay marked stale and will be "
            "picked up by the next sweep", domain, e,
        )
        if strict:
            raise SweepSkipped(f"entity embed sweep skipped for {domain} ({e})") from e
        return 0


def _sweep_passages(chunk_ids: list | None = None, domain: str | None = None, doc_ids: list | None = None, *, strict: bool = False) -> int:
    """Post-commit / post-rebuild passage sweep (build missing passages, embed stale vectors).

    Two scoping modes, mirroring `_sweep_embeddings`'s own two callers:

    - `chunk_ids` — the single-document commit path (`commit_to_graph`):
      cheap because it only checks the handful of chunks this specific
      document contributed, not the whole graph.
    - `domain` — the deferred/batch rebuild path (`rebuild_projection`):
      a directory ingest defers every per-document commit's sweep and runs
      one domain-scoped sweep at the end instead, picking up any chunk in
      that domain still missing a vector regardless of which document in
      the batch wrote it.

    A chunk missing a vector here is the normal state right after a fresh
    clone (docs/vault.md, "Embeddings") — the sidecar didn't have it yet, or
    this is a restore with no sidecar at all. Never fatal: the commit or
    rebuild already succeeded and the graph is correct either way. A chunk
    this sweep can't embed stays NULL and is picked up by the next
    `ingest embed-passages` / write-to-graph sweep, or the next commit or
    rebuild that happens to touch it.

    Neither scope given (`chunk_ids` falsy and `domain` `None`) is a real
    no-op — nothing to scope to — and returns `0` without opening a session.

    `strict=True` raises `SweepSkipped` instead of returning 0 when the sweep
    could not run (see `_sweep_embeddings`).
    """
    if not chunk_ids and not domain and not doc_ids:
        return 0
    try:
        from artmind.graph_query import neo4j_session
        from artmind.embed_sweep import reconcile_passages

        with neo4j_session() as session:
            return reconcile_passages(
                session, chunk_ids=chunk_ids, domain=domain, doc_ids=doc_ids
            )["embedded"]
    except Exception as e:
        scope_desc = f"{len(chunk_ids)} chunk(s)" if chunk_ids else f"domain {domain!r}"
        logger.warning(
            "Passage sweep skipped for {} ({}); they stay unembedded "
            "and will be picked up by the next sweep", scope_desc, e,
        )
        if strict:
            raise SweepSkipped(f"passage sweep skipped for {scope_desc} ({e})") from e
        return 0


def _sweep_domain(domain: str, keys: list) -> dict:
    """Both strict sweeps for one domain. Never raises: a skipped sweep
    becomes an entry in `sweep_errors`, and the other sweep still runs."""
    out: dict = {"embedded": 0, "passages_embedded": 0, "sweep_errors": []}
    try:
        out["embedded"] = _sweep_embeddings(domain, keys, strict=True)
    except SweepSkipped as e:
        out["sweep_errors"].append(str(e))
    try:
        out["passages_embedded"] = _sweep_passages(domain=domain, strict=True)
    except SweepSkipped as e:
        out["sweep_errors"].append(str(e))
    return out


def rebuild_projection(domain: str | None = None, keys: list | None = None) -> dict:
    """Rebuild the projection outside an ingest: the deferred directory path,
    and the recovery path for drift.

    A full rebuild when `keys` is omitted, committed in batches
    (`projection.full_rebuild_batched`). One transaction for 4,332 keys ran a
    2 GB colima VM out of memory and killed Neo4j (2026-10-03). Two embed
    sweeps follow: the entity sweep, because a rebuild leaves everything it
    touched flagged stale; and the chunk sweep, because a batch ingest's
    per-document `commit_to_graph` calls run with `defer_rebuild=True` and skip
    their own chunk sweep. Both sweeps only run `if domain:`. A global rebuild
    (`domain=None`) skips both; `rebuild_and_sweep_all` is the global rebuild
    that sweeps. A sweep that could not run at all is listed under `sweep_errors`
    (empty when both ran); the worker treats a non-empty list as a failed finalize.
    """
    from artmind import projection
    from artmind.graph_query import neo4j_session

    domains = [domain] if domain else None
    if keys:
        with neo4j_session() as session:
            summary = session.execute_write(
                lambda tx: projection.rebuild(
                    tx, keys, synthesis_loader=lambda ks: projection.load_synthesis_batch(tx, ks)
                )
            )
        swept_keys = list(keys)
    else:
        summary = projection.full_rebuild_batched(domains)
        with neo4j_session() as session:
            swept_keys = sorted(session.execute_read(lambda tx: projection.all_keys(tx, domains)))
    if domain:
        summary.update(_sweep_domain(domain, swept_keys))
    from artmind.mart import hooks as mart_hooks

    mart = mart_hooks.build_after([domain] if domain else sorted({k[2] for k in swept_keys}))
    if mart:
        summary["mart"] = mart
    return summary


def rebuild_and_sweep_all() -> dict:
    """`projection rebuild --sweep`: the one repair command.

    A full, unscoped, batched rebuild (`projection.full_rebuild_batched`,
    which clears drift once the last batch commits), then both strict embed
    sweeps for every domain a key or a passage belongs to (a chunks-only
    domain has passages and no keys). Returns the rebuild totals plus
    `domains_swept`, `embedded`, `passages_embedded`, `sweep_errors` (each
    prefixed with its domain; empty when every sweep ran) and
    `finalize_resolved` (the ingest jobs whose failed deferred rebuild this
    run superseded -- only when no sweep was skipped).
    """
    from artmind import projection
    from artmind.graph_query import neo4j_session
    from artmind.jobs import _resolve_failed_finalizes

    summary = projection.full_rebuild_batched(None)
    with neo4j_session() as session:
        keys = sorted(session.execute_read(lambda tx: projection.all_keys(tx, None)))
    by_domain: dict[str, list] = {}
    for key in keys:
        if key[2]:
            by_domain.setdefault(key[2], []).append(key)
    # A chunks-only domain (`graph_extraction: false`) has passages but no
    # entity keys; it must still get its passage sweep.
    with neo4j_session() as session:
        for passage_domain in session.execute_read(projection.passage_domains):
            by_domain.setdefault(passage_domain, [])
    embedded = chunks = 0
    errors: list[str] = []
    for domain in sorted(by_domain):
        swept = _sweep_domain(domain, by_domain[domain])
        embedded += swept["embedded"]
        chunks += swept["passages_embedded"]
        errors.extend(f"{domain}: {err}" for err in swept["sweep_errors"])
    summary.update(
        domains_swept=sorted(by_domain), embedded=embedded, passages_embedded=chunks, sweep_errors=errors,
    )
    summary["finalize_resolved"] = [] if errors else _resolve_failed_finalizes()
    from artmind.mart import hooks as mart_hooks

    mart = mart_hooks.build_after(sorted(by_domain))
    if mart:
        summary["mart"] = mart
    return summary

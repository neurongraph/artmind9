"""`docs archive` / `restore-from-archive` / `archived` (docs/redesign-phase-
plan.md, Phase 5 "A"). The only removal artmind has — there is deliberately
no `purge`.

Archive produces a self-contained, portable bundle under
`ARTMIND_ARCHIVE_DIR/<artmind_id>/`: the staged KG JSON, the vault markdown,
the original binary (if the document came from one), and a manifest.
"Portable" and "the original is elsewhere" cannot both be true — everything
needed to reconstruct the document lives in the bundle. It then removes
every trace from the graph and deletes its file from the vault — the one
operation where artmind deletes human-authored content. Obsidian Git commits
the removal like any other vault change; artmind makes no commit. It also
deletes the data-dir working copy of the original binary if
there was one, and appends one line to `index.jsonl`: the ONLY thing left
that still knows the document ever existed once the vault file is gone and
the graph is empty.

Restoring replays the bundle and lands the document back as
`_status=history`, never `latest` — archiving was a deliberate act, and
un-archiving must not silently change every query's answers. `docs restore`
promotes it afterwards if that's really wanted.

Deleting a bundle is a filesystem act, not an artmind command. That means
artmind has no single command satisfying right-to-erasure end to end — a
deliberate choice, not an oversight: `docs archive` is always recoverable via
`restore-from-archive` precisely because nothing here permanently destroys
the bundle itself.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

from artmind import vault_git
from artmind.db import _get_db
from artmind.document_identity import canonical_path, resolve_canonical_path
from artmind.graph_query import neo4j_session, read_session
from artmind.lifecycle import resolve_document_id
from paths import ARTMIND_ARCHIVE_DIR, ARTMIND_VAULT_DIR, KG_DIR, ORIGINALS_DIR

INDEX_FILENAME = "index.jsonl"


class ArchiveCollision(ValueError):
    """A restore-from-archive collision — the target vault path now holds a
    different file, or the id is already live. The same two-claimant refusal
    as `document_identity.IdentityConflict`; resolved with `--toPath` /
    `--newId`, mirroring `fork`/`adopt` there."""


# ── the index (the only record once a bundle's contents are gone) ──────────


def _index_path() -> Path:
    return ARTMIND_ARCHIVE_DIR / INDEX_FILENAME


def _append_index(entry: dict) -> None:
    ARTMIND_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    with _index_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def list_archived() -> list[dict]:
    """Every bundle ever archived, read from the index — never the
    filesystem. That's the whole point of the index: once a vault file and
    its graph rows are gone, this is the only thing that still knows."""
    path = _index_path()
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            entries.append(json.loads(line))
    return entries


# ── graph read/write ─────────────────────────────────────────────────────────


def _document_info(doc_id: str) -> dict:
    """Whatever the graph currently knows about `doc_id`, whichever label
    (`Document` or `DocumentHistory`) currently holds it. Empty if neither."""
    with read_session() as session:
        rec = session.run(
            "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id = $id "
            "RETURN d {.*} AS props LIMIT 1",
            id=doc_id,
        ).single()
    return dict(rec["props"]) if rec else {}


def _observation_valid_time_span(doc_id: str) -> tuple[str | None, str | None]:
    """The full valid-time window this document ever asserted, across every
    observation it ever contributed (both statuses) — not just the current
    version's own `_valid_from`/`_valid_to`, which only covers the latest."""
    with read_session() as session:
        rec = session.run(
            "MATCH (o) WHERE (o:Observation OR o:ObservationHistory) AND o.doc_id = $doc_id "
            "RETURN min(o._valid_from) AS valid_from, max(o._valid_to) AS valid_to",
            doc_id=doc_id,
        ).single()
    if not rec:
        return None, None
    return rec.get("valid_from"), rec.get("valid_to")


def _delete_document_tx(tx, doc_id: str) -> dict:
    """Remove `doc_id` from the graph entirely — both labels, Document,
    DocChunk and Observation alike — then rebuild whatever keys it fed.

    Not a label swap: archive REMOVES, it does not relabel (retire does
    that). Do not add a `:DocumentArchived` label here — see the module
    docstring and docs/document-identity.md's vocabulary.
    """
    from artmind import projection

    keys = projection.keys_for_document(tx, doc_id)

    obs = tx.run(
        "MATCH (o) WHERE (o:Observation OR o:ObservationHistory) AND o.doc_id = $doc_id "
        "DETACH DELETE o RETURN count(o) AS n",
        doc_id=doc_id,
    ).single()
    tx.run(
        "MATCH (c) WHERE (c:DocChunk OR c:DocChunkHistory) AND c.doc_id = $doc_id "
        "DETACH DELETE c",
        doc_id=doc_id,
    )
    tx.run(
        "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id = $doc_id "
        "DETACH DELETE d",
        doc_id=doc_id,
    )

    summary = projection.rebuild(tx, keys, synthesis_loader=lambda ks: projection.load_synthesis_batch(tx, ks))
    return {
        "doc_id": doc_id,
        "observations_deleted": int(obs["n"]) if obs and obs.get("n") is not None else 0,
        "keys": sorted(keys),
        "projection": summary,
    }


# ── archive ───────────────────────────────────────────────────────────────────


def _portable_vault_path(path_str: str) -> str:
    """`path_str` vault-relative when it is an absolute path inside the
    configured vault (a legacy `Document.path`), else unchanged."""
    if ARTMIND_VAULT_DIR is not None and Path(path_str).is_absolute():
        try:
            return Path(path_str).resolve().relative_to(Path(ARTMIND_VAULT_DIR).resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return path_str


def plan_archive_effect(
    doc_id: str, domain: str, info: dict, vault_rel_path, vault_path: Path | None,
    original_path: Path | None, bundle_dir: Path, derived: list[Path] = (),
    source_binary: str | None = None,
) -> dict:
    """The `effect` block of archiving `doc_id` -- read-only (counts observations, collects keys).
    `derived` are the data-dir folders the archive removes (staging, chunk cache)."""
    from artmind import projection
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching
    from artmind.observations import key_string

    with read_session() as session:
        keys = sorted(projection.keys_for_document(session, doc_id))
        n = session.run(
            "MATCH (o) WHERE (o:Observation OR o:ObservationHistory) AND o.doc_id = $doc_id RETURN count(o) AS n",
            doc_id=doc_id,
        ).single()
    observations = int(n["n"]) if n and n.get("n") is not None else 0
    name = info.get("name") or info.get("title") or doc_id
    deleted_files = [str(vault_rel_path)] if vault_path is not None and vault_path.exists() and vault_rel_path else []
    return Effect(
        summary=(f"Archive {name!r}: bundle it under {bundle_dir.name}/, delete {observations} observation(s) "
                 f"from the graph and {'its vault file' if deleted_files else 'no vault file (none on disk)'}."),
        changes=[
            Change("document_archive", 1, [{"doc_id": doc_id, "name": name}]),
            Change("observation_move", observations, []),
            Change("entity_change", len(keys), [{"key": key_string(tuple(k))} for k in keys]),
        ],
        stale_topics=topics_touching(
            entity_keys=[key_string(tuple(k)) for k in keys], doc_ids=[doc_id], doc_names=[str(name)]),
        reversible=True,
        undo=f"artmind docs restore-from-archive --id {doc_id}",
        travels=False,
        records=deleted_files + ([f"original.{original_path.suffix.lstrip('.')}"] if original_path else [])
        + ([source_binary] if source_binary else [])
        + [_data_relative(p) for p in derived],
    ).to_json()


def _data_relative(path: Path) -> str:
    """`path` relative to the data dir (`kg/...`, `documents/markdowns/...`), else as given."""
    try:
        return Path(path).relative_to(KG_DIR.parent).as_posix()
    except ValueError:
        return str(path)


def _source_binary(vault_path: Path | None, meta: dict) -> tuple[Path, str, list[Path]] | None:
    """The binary in the vault a document was made from, its vault-relative
    path and the data-dir paths derived from it, or None for a plain note.

    Path 2: the graph records the converted markdown, and the conversion
    sidecar under the same key names the source. Path 3: the note's `_source`
    names it, and the conversion sidecar whose `source_path` matches holds the
    binary's own key. Left in its mapped folder, either binary is converted
    again by the next ingest and the archive is undone."""
    from artmind.ingest import (
        CONVERSION_SIDECAR,
        MARKDOWNS_DIR,
        _artifacts_dir,
        _chunks_dir,
        _is_derived_markdown,
        _markdown_path,
    )

    def _record(folder: Path) -> dict:
        try:
            record = json.loads((folder / CONVERSION_SIDECAR).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return record if isinstance(record, dict) else {}

    rel: str | None = None
    derived: list[Path] = []
    if vault_path is not None and _is_derived_markdown(vault_path):
        key = vault_path.stem
        rel = _record(_chunks_dir(key)).get("source_path")
        derived = [_artifacts_dir(key)]
    elif meta.get("_source"):
        rel = str(meta["_source"])
        for sidecar in sorted(Path(MARKDOWNS_DIR).glob(f"*_chunks/{CONVERSION_SIDECAR}")):
            if _record(sidecar.parent).get("source_path") == rel:
                key = sidecar.parent.name[: -len("_chunks")]
                derived = [_chunks_dir(key), _artifacts_dir(key), _markdown_path(key)]
                break
    if not rel:
        return None
    try:
        binary = resolve_canonical_path(rel)
    except ValueError:
        return None
    if not binary.is_file():
        return None
    return binary, rel, [p for p in derived if p.exists()]


def _bundle_data(bundle_dir: Path, path: Path) -> None:
    """Copy a data-dir file or folder into the bundle under `data/<data-relative path>`."""
    target = bundle_dir / "data" / _data_relative(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        shutil.copytree(path, target)
    else:
        shutil.copy2(path, target)


def archive_document(domain: str, document_name: str, *, dry_run: bool = False) -> dict:
    """Archive one document: bundle it, remove it from the graph, delete its
    file from the vault (Obsidian Git commits the removal, artmind does not),
    remove its data-dir original if any, and record it in the index. Raises
    `ValueError` if it can't be found. `dry_run` does the lookups and the
    refusals (unknown document, an existing bundle), then reports the `effect`
    without creating the bundle, touching the graph or deleting anything."""
    doc_id = resolve_document_id(document_name, domain)
    if not doc_id:
        raise ValueError(f"No document matching {document_name!r} in domain {domain!r}")

    info = _document_info(doc_id)
    if not info:
        raise ValueError(f"{doc_id!r} was resolved but is no longer in the graph")

    vault_rel_path = info.get("path")
    vault_path: Path | None = None
    if vault_rel_path:
        try:
            vault_path = resolve_canonical_path(str(vault_rel_path))
        except ValueError:
            vault_path = Path(str(vault_rel_path))

    from artmind.ingest import (  # local: avoid a cycle
        _chunks_dir,
        _locate_staged,
        _parse_md_frontmatter,
        _read_staged_document,
    )

    meta: dict = {}
    if vault_path is not None and vault_path.exists():
        meta, _ = _parse_md_frontmatter(vault_path.read_text(encoding="utf-8"))

    stem = vault_path.stem if vault_path is not None else Path(str(info.get("name") or doc_id)).stem
    kg_dir = KG_DIR / domain / stem
    # The source type is per-ingest provenance: the staging folder's
    # document.json carries it (spec 2026-09-26 R6), a pre-R6 note's own
    # frontmatter is the fallback. Looked up by the note's current stem first;
    # a note that was moved since its extraction has its folder under the OLD
    # stem, so a miss falls back to finding it by id (`_locate_staged`).
    staged = _read_staged_document(kg_dir, doc_id)
    stems = [stem]
    if staged is None:
        located = _locate_staged(doc_id, [stem], [domain])
        if located:
            kg_dir, staged = located[0], located[1]
            stems.append(kg_dir.name)
    # Only a folder whose document.json names this id is this document's: its
    # staging folder and the chunk cache filed under the same key are removed
    # once bundled. Left behind, `vault sync` replays the staging folder and
    # the archived facts come back into the graph.
    derived = [kg_dir, _chunks_dir(kg_dir.name)] if staged is not None else []
    derived = [p for p in derived if p.exists()]
    source = _source_binary(vault_path, meta)
    if source is not None:
        derived += [p for p in source[2] if p not in derived]
    staged = staged or {}
    source_type = staged.get("source_type") or meta.get("_source_type", "md")
    original_path: Path | None = None
    if source_type and source_type != "md":
        for candidate_stem in stems:
            candidate = ORIGINALS_DIR / f"{candidate_stem}.{source_type}"
            if candidate.exists():
                original_path = candidate
                break

    bundle_dir = ARTMIND_ARCHIVE_DIR / doc_id
    if bundle_dir.exists():
        raise ValueError(
            f"a bundle already exists at {bundle_dir} -- remove it by hand first "
            "if you mean to re-archive this id"
        )
    plan = plan_archive_effect(
        doc_id, domain, info, vault_rel_path, vault_path, original_path, bundle_dir, derived,
        source[1] if source else None,
    )
    if dry_run:
        return {"artmind_id": doc_id, "bundle_dir": str(bundle_dir), "manifest": None, "graph": None,
                "effect": plan, "removed": []}
    bundle_dir.mkdir(parents=True)

    if vault_path is not None and vault_path.exists():
        shutil.copy2(vault_path, bundle_dir / "document.md")
    if original_path is not None:
        shutil.copy2(original_path, bundle_dir / f"original.{source_type}")
    source_binary = None
    if source is not None:
        (bundle_dir / "source").mkdir()
        shutil.copy2(source[0], bundle_dir / "source" / source[0].name)
        source_binary = {"vault_path": source[1], "file": f"source/{source[0].name}"}
    for path in derived:
        if path != kg_dir:  # the staging folder is bundled under kg/ below
            _bundle_data(bundle_dir, path)

    if kg_dir.exists():
        shutil.copytree(kg_dir, bundle_dir / "kg" / domain / stem)

    valid_from, valid_to = _observation_valid_time_span(doc_id)
    manifest = {
        "_artmind_id": doc_id,
        "title": meta.get("title") or info.get("title") or info.get("name") or stem,
        "domain": domain,
        "version": info.get("version"),
        "valid_from": valid_from,
        "valid_to": valid_to,
        # Vault-relative, never machine-absolute: the bundle travels between
        # machines. The graph's `path` may still be a legacy absolute one.
        "original_vault_path": _portable_vault_path(str(vault_rel_path)) if vault_rel_path else None,
        "source_type": source_type,
        "has_original_binary": original_path is not None,
        "source_binary": source_binary,
        "vault_commit": vault_git.current_commit(),
        "archived_at": datetime.now(timezone.utc).isoformat(),
    }
    (bundle_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _append_index({**manifest, "bundle_dir": str(bundle_dir)})

    with neo4j_session() as session:
        graph_result = session.execute_write(_delete_document_tx, doc_id)

    if vault_path is not None and vault_path.exists():
        # A plain delete: Obsidian Git commits the removal (spec 2026-09-26,
        # D1). The bundle written above is the recovery path.
        vault_path.unlink(missing_ok=True)

    if original_path is not None:
        original_path.unlink(missing_ok=True)

    if source is not None:
        # Deleted like the note: Obsidian Git commits it; the bundle (and git
        # history) hold it.
        source[0].unlink(missing_ok=True)
    for path in derived:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)

    conn = _get_db()
    try:
        conn.execute("DELETE FROM documents WHERE artmind_id = ?", (doc_id,))
        conn.commit()
    finally:
        conn.close()

    logger.info("Archived {} ({}) -> {}", stem, doc_id, bundle_dir)
    return {
        "artmind_id": doc_id,
        "bundle_dir": str(bundle_dir),
        "manifest": manifest,
        "graph": graph_result,
        "effect": plan,
        "removed": [str(p) for p in derived],
    }


# ── restore-from-archive ─────────────────────────────────────────────────────


def restore_from_archive(
    archive_id: str, *, to_path: str | None = None, new_id: str | None = None
) -> dict:
    """Replay a bundle: restore the vault file (and original binary, if any)
    and recommit the KG staging JSON to the graph, then immediately retire it
    (`_status=history`, never `latest` — see the module docstring for why).

    Refuses on either collision the spec calls out (same two-claimant rule
    as `document_identity.resolve_identity`'s `refuse` row): the target vault
    path already holds a *different* file, or `archive_id` is already live
    in the graph. `to_path` / `new_id` resolve either, matching
    `--fork`/`--adopt` there.
    """
    bundle_dir = ARTMIND_ARCHIVE_DIR / archive_id
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"No archive bundle for {archive_id!r} at {bundle_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    domain = manifest["domain"]
    restore_id = new_id or archive_id

    if not new_id:
        existing = _document_info(restore_id)
        if existing:
            raise ArchiveCollision(
                f"{restore_id!r} is already live in the graph -- pass new_id= to "
                "restore under a fresh id instead"
            )

    target_rel = to_path or manifest.get("original_vault_path")
    if not target_rel:
        raise ValueError(
            "the archive manifest has no recorded vault path and no to_path was given"
        )
    if ARTMIND_VAULT_DIR is not None and not Path(target_rel).is_absolute():
        target_path = ARTMIND_VAULT_DIR / target_rel
    else:
        target_path = Path(target_rel)

    # A note already at the target is never overwritten with anything but its
    # own bytes -- with or without `to_path` -- and a bundle with no
    # document.md has nothing to compare against.
    doc_md = bundle_dir / "document.md"
    if target_path.exists() and (not doc_md.exists() or target_path.read_bytes() != doc_md.read_bytes()):
        raise ArchiveCollision(
            f"{target_path} already holds a different file -- "
            + ("pass a to_path= that is free" if to_path else "pass to_path= to restore elsewhere")
        )

    source_binary = manifest.get("source_binary") or None
    binary_target: Path | None = None
    binary_bundled: Path | None = None
    if source_binary:
        binary_bundled = bundle_dir / source_binary["file"]
        binary_target = resolve_canonical_path(source_binary["vault_path"])
        if binary_target.exists() and (
            not binary_bundled.exists() or binary_target.read_bytes() != binary_bundled.read_bytes()
        ):
            raise ArchiveCollision(
                f"{binary_target} already holds a different file -- move it away to restore "
                "the archived source there"
            )

    # Everything that can fail is computed BEFORE anything is written, so a bad
    # bundle leaves no note, no parent directory, no staging folder and no
    # registry row.
    #
    # A fresh id changes only the id line (spec 2026-09-26 R6): the note's
    # other keys, their order, its body and line endings are the user's. A note
    # that cannot be edited line by line (a BOM, unparsable YAML) fails here.
    restamped: str | None = None
    if new_id and doc_md.exists():
        from artmind import frontmatter

        try:
            restamped = frontmatter.set_fields(frontmatter.read_note(doc_md), {"_artmind_id": new_id})
        except frontmatter.FrontmatterEditError as exc:
            raise ValueError(
                f"cannot restore {archive_id!r} under a new id: {doc_md} cannot be edited "
                f"without rewriting more than its id line ({exc}); nothing was restored"
            ) from exc

    orig_stem = Path(str(manifest.get("original_vault_path") or archive_id)).stem
    bundle_kg_dir = bundle_dir / "kg" / domain / orig_stem
    from artmind.ingest import _document_staging_dir

    doc_kg_dir = _document_staging_dir(domain, target_path, restore_id)
    files: dict[str, bytes] | None = None
    if bundle_kg_dir.exists():
        files = {
            p.relative_to(bundle_kg_dir).as_posix(): p.read_bytes()
            for p in sorted(bundle_kg_dir.rglob("*"))
            if p.is_file()
        }
        if (new_id or to_path) and "document.json" in files:
            # A fork/rename restore -- the staged JSON's own identity fields
            # still point at the archived original; re-point them so the
            # commit below writes under `restore_id`/`target_path`, not a
            # collision with the id/path this bundle was archived from.
            try:
                doc_json = json.loads(files["document.json"].decode("utf-8"))
                if not isinstance(doc_json, dict):
                    raise ValueError("it is not a JSON object")
            except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
                raise ValueError(
                    f"cannot restore {archive_id!r}: the bundle's document.json is unreadable "
                    f"({exc}); nothing was restored"
                ) from exc
            doc_json["id"] = restore_id
            if "artmind_id" in doc_json:
                doc_json["artmind_id"] = restore_id
            doc_json["path"] = canonical_path(target_path)
            doc_json["source_path"] = canonical_path(target_path)
            doc_json["name"] = target_path.name
            files["document.json"] = json.dumps(doc_json, ensure_ascii=False, indent=2).encode("utf-8")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    if restamped is not None:
        from artmind import frontmatter
        from artmind.vault import note_scratch_dir

        frontmatter.write_note(target_path, restamped, scratch_dir=note_scratch_dir(ARTMIND_VAULT_DIR))
    elif doc_md.exists():
        shutil.copy2(doc_md, target_path)

    source_type = manifest.get("source_type", "md")
    original_bundle_path = bundle_dir / f"original.{source_type}"
    if manifest.get("has_original_binary") and original_bundle_path.exists():
        ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original_bundle_path, ORIGINALS_DIR / f"{target_path.stem}.{source_type}")

    if binary_target is not None and binary_bundled is not None and binary_bundled.exists() \
            and not binary_target.exists():
        binary_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(binary_bundled, binary_target)
    bundle_data = bundle_dir / "data"
    if bundle_data.is_dir():
        # Conversion folders (raw text, conversion record, images): put back
        # only where nothing is in the way.
        for p in sorted(bundle_data.rglob("*")):
            if p.is_file():
                dest = KG_DIR.parent / p.relative_to(bundle_data)
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, dest)

    restored_kg = False
    if files is not None:
        from artmind.atomic_dir import write_dir_atomic

        # The whole folder is rebuilt from the bundle and swapped in at once
        # (spec 2026-09-26 §5 R2, §14 A4): an Obsidian Git timer commit never
        # captures a half-copied folder, nor the bundle's document.json before
        # its identity is re-pointed above. Wholesale (`carry_over=False`), as
        # the rmtree + copytree this replaces was.
        write_dir_atomic(doc_kg_dir, files, carry_over=False)
        restored_kg = True

    committed = False
    retire_result = None
    if restored_kg:
        from artmind.ingest import commit_to_graph
        from artmind.lifecycle import retire_document

        committed = commit_to_graph(doc_kg_dir, domain)
        if committed:
            retire_result = retire_document(restore_id, domain)
    else:
        logger.warning(
            "restore-from-archive {}: no KG staging JSON in the bundle -- the "
            "vault file (and original binary, if any) were restored, but "
            "nothing was recommitted to the graph", archive_id,
        )

    if target_path.exists():
        from artmind.ingest import _parse_md_frontmatter as _pmf

        _, restored_body = _pmf(target_path.read_text(encoding="utf-8"))
        from artmind.ingest import _register_document
        from artmind.note_view import note_view

        _register_document(
            domain, target_path, restore_id,
            content_sha256=note_view(restored_body, target_path, domain).content_sha256,
        )

    logger.info(
        "Restored {} from archive -> {} (status=history, committed={})",
        archive_id, target_path, committed,
    )
    return {
        "artmind_id": restore_id,
        "restored_path": str(target_path),
        "retire": retire_result,
    }

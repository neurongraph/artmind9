"""`artmind ingest preprocess` (spec 2026-12-05 §8.2): prepare already-converted documents again
from their kept raw text under the current recipe and corrections, store the bodies that change,
and extract those again (the version bumps, as for any content change). How an approved name
correction reaches earlier transcripts."""
from __future__ import annotations

from pathlib import Path

from loguru import logger

from artmind.vault import RELATIVE, vault_ref


def _plan_one(doc) -> dict:
    """What a run would do with `doc`, read only: `{path, domain, recipe, raw, reason,
    preprocess_calls, chunks}` (`reason` set means skipped)."""
    from artmind import ingest, ingest_plan
    from artmind.preprocess.model import RecipeError
    from artmind.schema_validate import domain_preprocess_recipe

    row = {"path": doc.source_path, "domain": doc.domain, "recipe": None, "raw": None, "reason": None,
           "preprocess_calls": 0, "chunks": 0}
    name = domain_preprocess_recipe(doc.domain or "", doc.source_type) if doc.domain else None
    if name is None:
        row["reason"] = f"domain {doc.domain!r} binds no preprocess recipe to {doc.source_type!r}"
        return row
    row["recipe"] = name
    if doc.source is None or not doc.source.is_file():
        row["reason"] = "the source file is not in the vault"
        return row
    from artmind.schema_validate import domain_preprocess_binding

    binding = domain_preprocess_binding(doc.domain, doc.source_type)
    if doc.output == "note":
        row.update({"output": "note", "note": doc.note})
        if not binding.writes_note:
            row["reason"] = "its binding no longer writes notes; ingest the binary again to make it a document"
            return row
        raw_file = doc.chunks_dir / "raw.md"
        raw = raw_file.read_text(encoding="utf-8") if raw_file.is_file() else None
        why = "no kept raw.md; ingest the binary again"
    else:
        if binding.writes_note:
            row.update({"output": "note", "switch": "document -> note"})
        md = ingest._markdown_path(doc.key)
        try:
            _, stored = ingest._parse_md_frontmatter(md.read_text(encoding="utf-8"))
        except OSError:
            stored = ""
        raw, why = ingest._raw_for_reprepare(doc.key, stored)
    if raw is None:
        row["reason"] = why
        return row
    row["raw"] = "kept" if (doc.chunks_dir / "raw.md").is_file() else "stored body"
    try:
        recipe = ingest_plan.bound_recipe(doc.domain, doc.source)
    except RecipeError as e:
        row["reason"] = f"recipe {name!r}: {e}"
        return row
    row["preprocess_calls"] = ingest_plan.preprocess_calls(recipe, raw, 0)
    row["chunks"] = max(1, -(-len(raw) // int(_chunk_size())))
    return row


def _chunk_size() -> int:
    from utils.functions import load_env

    return int(load_env().get("ARTMIND_KG_CHUNK_SIZE", "6000"))


def _effect(rows: list[dict], model: str, stage_only: bool):
    from artmind.cli_conventions import Change, Effect
    from artmind.ingest_plan import llm_calls
    from artmind.temporal import load_schema

    todo = [r for r in rows if not r["reason"]]
    prep_calls = sum(r["preprocess_calls"] for r in todo)
    # Upper bound: every document's body might change and be extracted again.
    extract_calls = sum(llm_calls(r["chunks"], schema=load_schema(r["domain"])) for r in todo)
    domains = sorted({r["domain"] for r in todo if r["domain"]})
    summary = (
        f"Prepare {len(todo)} converted document(s) again from their raw text "
        f"({len(rows) - len(todo)} skipped); up to {prep_calls} preprocess call(s), which send the raw "
        f"text to the configured provider, and up to {extract_calls} extraction call(s) for the documents "
        f"whose text changes (their version bumps){'; staged only, no graph write' if stage_only else ''}."
    )
    changes = [Change("document_reprepare", len(todo), [r["path"] for r in todo])] if todo else []
    return Effect(
        summary=summary, changes=changes, llm_calls=prep_calls + extract_calls,
        llm_model=model if todo else None, reversible=False, travels=True,
        records=([vault_ref(RELATIVE.markdowns_dir)] if todo else []) + [vault_ref(RELATIVE.kg_dir / d) for d in domains],
    )


def reprepare(domains: list[str] | None, match: tuple[str, ...] = (), *, stage_only: bool = False,
              dry_run: bool = False) -> dict:
    """The `ingest preprocess` payload. A dry run reads only: no file, no graph write, no call."""
    from artmind.cli_conventions import with_effect
    from artmind.preprocess.documents import converted_documents
    from artmind.preprocess.run import resolve_model

    docs = converted_documents(domains, match)
    rows = [_plan_one(d) for d in docs]
    model = resolve_model()
    effect = _effect(rows, model, stage_only)
    skipped = [{"path": r["path"], "reason": r["reason"]} for r in rows if r["reason"]]
    if dry_run:
        return with_effect({"documents": rows, "skipped": skipped, "stage_only": stage_only}, effect, dry_run=True)

    from artmind.backfill import refuse_while_worker_runs
    from artmind.ingest import ingest_file, ingest_to_kg, kg_work_was_done, rebuild_projection
    from utils.functions import load_env

    refuse_while_worker_runs()
    env = load_env()
    image_model = env.get("ARTMIND_IMAGE_MODEL", "gemma4:e4b")
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
    chunk_size = _chunk_size()
    prepared, unchanged, failed, candidates = [], [], [], []
    deferred: set[str] = set()
    for doc, row in zip(docs, rows):
        if row["reason"]:
            continue
        result = ingest_file(doc.source, image_model, doc.domain, chunk_size=chunk_size, reprepare=True)
        if result.get("status") == "skipped":
            skipped.append({"path": row["path"], "reason": result.get("error")})
            continue
        if result.get("status") != "ok":
            failed.append({"path": row["path"], "error": result.get("error")})
            continue
        if result.get("note_action") == "candidate":
            # Path 3, the note was edited: the new text waits in _Inbox/ for the user (§13.6).
            candidates.append({"path": row["path"], "note": result.get("note"), "candidate": result.get("candidate")})
            continue
        if result.get("tier") == "no_op":
            unchanged.append(row["path"])
            continue
        ok = ingest_to_kg(result, result["domain"], model, embed_model, chunk_size,
                          stage_only=stage_only, defer_rebuild=not stage_only)
        if not ok:
            failed.append({"path": row["path"], "error": result.get("kg_error") or "extraction failed"})
            continue
        prepared.append({"path": row["path"], "version": result.get("version"), "preprocess": result.get("preprocess"),
                         **({"note": result["note"]} if result.get("note") else {})})
        if not stage_only and kg_work_was_done(result):
            deferred.add(result["domain"])
    for d in sorted(deferred):
        logger.info("Projection rebuild for {}: {}", d, rebuild_projection(d))
    return with_effect({"prepared": prepared, "unchanged": unchanged, "skipped": skipped, "failed": failed,
                        "candidates": candidates, "stage_only": stage_only}, effect)

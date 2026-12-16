"""Promote document-scoped names to the domain vocabulary (spec 2026-12-10 §10.2).

A name confined to one document (`_scope: document`) that turns up in a second document is a
recurring name: it becomes a `pending` vocabulary entry and every document carrying it is rekeyed
onto the entry. A class declared `admit: always` promotes from one document. A name that is
already a live entry's name or alias is a link the extraction missed: those mentions are rekeyed
onto that entry and no new entry is made. A rejected form is never promoted.

Runs once per ingest run before the deferred projection rebuild (`run_hook`) and as
`artmind vocabulary promote`. Makes no LLM call.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from artmind import ingest
from artmind.vocabulary import model, rekey
from artmind.vocabulary.forms import normalise
from artmind.vocabulary.model import Entry, Vocabulary  # noqa: F401


@dataclass
class Promotion:
    entity_class: str
    name: str                 # the most common verbatim spelling
    documents: int
    entry_id: str = ""        # the live entry it joins, or the id a new entry will get
    new: bool = True
    folders: list[str] = field(default_factory=list)
    form: str = ""          # the normalised form the staged mentions were grouped under


def _schema(domain: str) -> dict:
    import paths as _paths
    from artmind.temporal import load_schema

    return load_schema(domain, schemas_dir=Path(_paths.DOMAIN_SCHEMAS_DIR))


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def find(domain: str, vocab: Vocabulary, schema: dict) -> list[Promotion]:
    """The promotions the staged observations of `domain` call for under `vocab`."""
    from artmind import lifecycle_records, retime
    from artmind.schema_validate import class_admit, class_identity

    seen: dict[tuple[str, str], dict] = {}
    for folder in retime.staging_folders(domain):
        document = _read(folder / "document.json", {}) or {}
        if document.get("source_kind") in ("table", ingest.USER_CHAT_SOURCE_KIND):
            continue
        if lifecycle_records.retired_in_working_tree(document.get("id")):
            continue  # a retired document no longer vouches for a name
        for o in _read(folder / "observations.json", []) or []:
            if o.get("_scope") != "document" or o.get("_described") or o.get("_vocabulary_id"):
                continue
            cls = o.get("entity_class") or ""
            if not cls or class_identity(schema, cls) != "name":
                continue
            form = normalise(o.get("canonical_name") or o.get("name"))
            if not form:
                continue
            group = seen.setdefault((cls, form), {"folders": set(), "spellings": Counter()})
            group["folders"].add(folder.name)
            group["spellings"][o.get("name") or o.get("canonical_name") or ""] += 1

    out: list[Promotion] = []
    for (cls, form), group in sorted(seen.items()):
        n = len(group["folders"])
        hits = vocab.by_form(cls, form)
        if any(e.status == "rejected" for e in hits):
            continue
        if not hits and n < 2 and class_admit(schema, cls) != "always":
            continue  # the threshold is for creating entries; a known name links at once
        spelling = sorted(group["spellings"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        folders = sorted(group["folders"])
        if not hits:  # mentions group by canonical name, an entry may hold the spelling (`Dr. X` vs `X`)
            hits = vocab.by_form(cls, normalise(spelling))
            if any(e.status == "rejected" for e in hits):
                continue
        if len(hits) > 1:
            continue  # ambiguous between entries: review decides, not code
        if hits:
            out.append(Promotion(cls, spelling, n, hits[0].id, False, folders, form))
        else:
            out.append(Promotion(cls, spelling, n, vocab.new_id(cls, spelling), True, folders, form))
    return out


def promote_domain(domain: str, *, dry_run: bool, rebuild: bool = True, check_worker: bool = True) -> dict:
    """Promote and rekey. Returns `{domain, dry_run, promotions, new_entries, observations,
    folders, changed, sample, committed, commit_failed, rebuild, path}`; with nothing to promote
    nothing is read further, saved or committed."""
    vocab = model.load_for(domain)  # `vocab.domain` is the domain whose file it read: saved back there
    schema = _schema(domain)
    promotions = find(domain, vocab, schema)
    result = {
        "domain": domain, "dry_run": dry_run,
        "promotions": [{"class": p.entity_class, "name": p.name, "documents": p.documents,
                        "entry_id": p.entry_id, "new": p.new} for p in promotions],
        "new_entries": [p.name for p in promotions if p.new],
        "observations": 0, "folders": 0, "changed": [], "changed_paths": [], "sample": [], "committed": 0,
        "commit_failed": [], "rebuild": None, "path": str(model.vocabulary_file(vocab.domain)),
    }
    if not promotions:
        return result
    for p in promotions:
        if p.new:
            vocab.entries.append(Entry(id=p.entry_id, name=p.name, entity_class=p.entity_class,
                                       status="pending", documents=p.documents, source="promotion"))
    model.check(vocab)
    if not dry_run:
        if check_worker:
            rekey._refuse_while_worker_runs()  # before the vocabulary changes, not after
        if result["new_entries"]:
            model.save(vocab)
    promoted = {(p.entity_class, p.form or normalise(p.name)): vocab.get(p.entry_id) for p in promotions}
    done = rekey.rekey_family(domain, vocab, dry_run=dry_run, promoted=promoted, rebuild=rebuild,
                              check_worker=check_worker)
    for k in ("observations", "folders", "changed", "changed_paths", "sample", "committed", "commit_failed",
              "rebuild"):
        result[k] = done[k]
    return result


def run_hook(domain: str, *, in_worker: bool = False, rebuild: bool = False) -> list[str]:
    """Promotion at the end of a job or sync. Before a deferred rebuild the caller rebuilds once
    (`rebuild=False`); after an incremental commit there is no later rebuild, so `rebuild=True`
    rebuilds only if something was rekeyed. Never raises; returns what went wrong as warning lines."""
    try:
        done = promote_domain(domain, dry_run=False, rebuild=rebuild, check_worker=not in_worker)
        if done["new_entries"] or done["observations"]:
            logger.info("Promoted {} names in {}: {} observations rekeyed in {} documents",
                        len(done["new_entries"]), domain, done["observations"], done["folders"])
        if done["commit_failed"]:
            return [f"{domain}: vocabulary promotion rekeyed staging but the commit failed for "
                    f"{len(done['commit_failed'])} documents; retry with: "
                    f"artmind vocabulary rekey --domain {domain}"]
        return []
    except Exception as e:  # promotion must never stop the rebuild
        logger.error("Vocabulary promotion failed for {}: {}", domain, e)
        return [f"{domain}: vocabulary promotion failed: {e}"]

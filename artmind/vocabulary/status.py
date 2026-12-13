"""Is a linking domain's vocabulary empty although documents exist? (P9 task 8.)

Reads staging folders, the schema and the vocabulary file only: no Neo4j, no LLM. Never raises:
a domain whose schema or vocabulary cannot be read is left out of `empty_domains`.
"""
from __future__ import annotations

import json

from loguru import logger

import paths

#: A domain with fewer documents than this is not nagged: a couple of notes need no vocabulary yet.
EMPTY_MIN_DOCUMENTS = 3


def count_documents(domain: str) -> int:
    """Staged documents of `domain` itself (`kg/<domain>/<doc>/`), table folders excluded."""
    root = paths.KG_DIR / domain
    if not root.is_dir():
        return 0
    n = 0
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        try:
            document = json.loads((folder / "document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            document = {}
        if isinstance(document, dict) and document.get("source_kind") == "table":
            continue
        n += 1
    return n


def domain_status(domain: str) -> dict:
    """`{domain, documents, entries, accepted, pending, file, empty}`. Raises on an unreadable
    vocabulary; callers that must not raise use `safe_status`."""
    from artmind.schema_validate import domain_graph_extraction
    from artmind.vocabulary import model

    vocab = model.load_for(domain)
    accepted = sum(1 for e in vocab.entries if e.status == "accepted")
    pending = sum(1 for e in vocab.entries if e.status == "pending")
    documents = count_documents(domain)
    linking = domain_graph_extraction(domain)
    return {
        "domain": domain, "documents": documents, "entries": len(vocab.entries),
        "accepted": accepted, "pending": pending,
        "file": model.vocabulary_file(domain).is_file(),
        "empty": bool(linking and documents >= EMPTY_MIN_DOCUMENTS and accepted == 0),
    }


def safe_status(domain: str) -> dict | None:
    try:
        return domain_status(domain)
    except Exception as exc:  # noqa: BLE001 - a health signal must not break its caller
        logger.warning("{}: vocabulary status skipped: {}", domain, exc)
        return None


def empty_domains(domains) -> list[dict]:
    out = []
    for domain in sorted(set(domains)):
        s = safe_status(domain)
        if s and s["empty"]:
            out.append(s)
    return out


def staged_domains() -> list[str]:
    """Domains with a staging folder (dotted children are their own domains)."""
    root = paths.KG_DIR
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def propose_command(domain: str) -> str:
    import shlex

    return f"artmind vocabulary propose --domain {shlex.quote(domain)} --dryRun"


def warning_text(s: dict) -> str:
    return (f"{s['domain']}: no vocabulary yet ({s['documents']} documents); names written differently "
            f"stay separate until it is built: {propose_command(s['domain'])}")

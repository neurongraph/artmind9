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
        # linking reads accepted and pending entries, so a pending-only vocabulary is built (to review)
        "empty": bool(linking and documents >= EMPTY_MIN_DOCUMENTS and accepted + pending == 0),
        "narrator": _narrator_state(domain),
    }


def _narrator_state(domain: str) -> str | None:
    from artmind.schema_validate import domain_narrator

    if domain_narrator(domain) is None:
        return None
    return "missing" if narrator_missing(domain) else "set"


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


# ── the narrator of a first-person domain ────────────────────────────────────


def narrator_command(domain: str, name: str = "<name>") -> str:
    import shlex

    return f"artmind vocabulary narrator --domain {shlex.quote(domain)} --name {shlex.quote(name)} --dryRun"


def _has_narrator(domain: str) -> bool:
    from artmind import domain_config
    from artmind.vocabulary import model

    if model.load_for(domain).narrator() is not None:
        return True
    return domain_config.narrator(domain) is not None


def narrator_missing(domain: str, *, strict: bool = False, schema: dict | None = None) -> dict | None:
    """`{domain, entity_class, command}` when `domain`'s own schema declares a `narrator:` and the
    domain has none (no vocabulary entry flagged, no plan-config narrator); None otherwise.
    Never raises unless `strict`: an unreadable vocabulary is then left out (a health signal)
    -- the refusal path passes `strict=True` so the error surfaces."""
    from artmind.schema_validate import domain_narrator, schema_narrator

    declared = schema_narrator(schema) if schema is not None else domain_narrator(domain)
    if declared is None:
        return None
    try:
        if _has_narrator(domain):
            return None
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise
        logger.warning("{}: narrator check skipped: {}", domain, exc)
        return None
    return {"domain": domain, "entity_class": declared["entity_class"], "command": narrator_command(domain)}


def manifest_narrator() -> str | None:
    """The name `vault new --narrator` put in this vault's vault.yaml."""
    from artmind.manifest import read_narrator

    return read_narrator(paths.ARTMIND_VAULT_DIR) if paths.ARTMIND_VAULT_DIR else None


def ensure_narrator(domain: str, *, schema: dict | None = None) -> dict | None:
    """`narrator_missing(domain)` after one repair: when the domain lacks a narrator and the vault
    manifest names one, make it the narrator (link an existing entry or create one), save the
    vocabulary and log one line. Returns what is still missing (None = fine). An unreadable
    vocabulary raises."""
    from artmind.vocabulary import model, review

    missing = narrator_missing(domain, strict=True, schema=schema)
    if missing is None:
        return None
    name = manifest_narrator()
    if not name:
        return missing
    new, line = review.set_narrator(model.load_for(domain), name, missing["entity_class"])
    model.save(new)
    logger.info("{}: narrator set from the vault manifest: {}", domain, line)
    return None


def missing_message(missing: dict) -> str:
    return (f"{missing['domain']}: its schema declares a narrator (the person \"I\" refers to) and the "
            f"domain has none, so first-person mentions would stay unlinked. Set it: {missing['command']}")


def missing_for(domains, *, repair: bool) -> list[dict]:
    """The narrator-less domains among `domains` (sorted, each once). With `repair` a vault-manifest
    narrator is set first (writes the vocabulary); without it a domain the manifest would repair is
    not reported (a dry run). An unreadable vocabulary raises."""
    out = []
    named = manifest_narrator()
    for domain in sorted({d for d in domains if d}):
        if repair:
            missing = ensure_narrator(domain)
        else:
            missing = narrator_missing(domain, strict=True)
            if missing and named:
                missing = None
        if missing:
            out.append(missing)
    return out

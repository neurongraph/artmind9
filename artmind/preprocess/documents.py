"""Converted documents as the preprocess commands see them: every `<key>_chunks/conversion.json`
under the markdown store, with the domain its converted markdown records. No registry, no graph."""
from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ConvertedDocument:
    key: str
    domain: str | None
    source: Path | None  # absolute; None when it cannot be placed (no vault for a relative path)
    source_path: str  # as the conversion recorded it (vault-relative inside a vault)
    source_type: str
    chunks_dir: Path
    preprocessed: bool
    #: `note` for a binary whose prepared text was written into the vault (path 3), with its
    #: vault-relative path in `note`; `document` otherwise.
    output: str = "document"
    note: str | None = None


def _in_scope(domain: str | None, domains: list[str] | None) -> bool:
    if not domains:
        return True
    return bool(domain) and any(domain == d or domain.startswith(d + ".") for d in domains)


def converted_documents(domains: list[str] | None = None, match: tuple[str, ...] = ()) -> list[ConvertedDocument]:
    """Converted documents of `domains` (and their children; all when None), by key. `match`
    globs filter on the recorded source path (any one matches)."""
    from artmind import ingest

    out: list[ConvertedDocument] = []
    for sidecar in sorted(Path(ingest.MARKDOWNS_DIR).glob(f"*_chunks/{ingest.CONVERSION_SIDECAR}")):
        key = sidecar.parent.name.removesuffix("_chunks")
        md = ingest._markdown_path(key)
        try:
            record = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or not record.get("source_path"):
            continue
        if record.get("output") == "note":
            domain = record.get("domain")  # path 3 keeps no converted markdown
        else:
            try:
                meta, _ = ingest._parse_md_frontmatter(md.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            domain = meta.get("_domain")
        if not _in_scope(domain, domains):
            continue
        src = str(record["source_path"])
        if match and not any(fnmatch.fnmatch(src, g) for g in match):
            continue
        vault = ingest.ARTMIND_VAULT_DIR
        source = Path(src) if Path(src).is_absolute() else (Path(vault) / src if vault else None)
        out.append(ConvertedDocument(
            key=key, domain=domain, source=source, source_path=src,
            source_type=str(record.get("source_type") or Path(src).suffix.lstrip(".")).lower(),
            chunks_dir=sidecar.parent, preprocessed=isinstance(record.get("preprocess"), dict),
            output="note" if record.get("output") == "note" else "document", note=record.get("note"),
        ))
    return out

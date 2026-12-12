"""Chunks the reconstruction check may sample, and what was extracted from each (design note 1).

A chunk's neighbourhood is the staged observations and relationships whose `chunk_id` is the
chunk: what the graph holds from this chunk, without what other chunks add to the same entity.
`render_facts` is the only text the writer model sees; it never includes `context` (a sentence
quoted from the chunk).
"""
from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable
from pathlib import Path

from artmind.extraction_check.drops import document_folders, family_domains
from artmind.observations import OBSERVATION_OWN_KEYS, RESERVED_PREFIX

#: Chunks shorter than this carry too few claims to score (as `retrieval labels generate`).
MIN_CHARS = 200
#: Cap on one property value or description in the rendered facts.
VALUE_CHARS = 200


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def text_sha(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def _graph_extraction(domain: str) -> bool:
    from artmind.schema_validate import domain_graph_extraction

    return domain_graph_extraction(domain)


def eligible_chunks(domain: str, *, kg_dir: Path,
                    graph_extraction: Callable[[str], bool] | None = None) -> list[dict]:
    """Every staged chunk of `domain` and its children with at least MIN_CHARS of text, sorted
    by chunk id. Table folders and chunks-only domains are skipped (nothing was extracted)."""
    graph_extraction = graph_extraction or _graph_extraction
    out = []
    for name in family_domains(kg_dir, domain):
        if not graph_extraction(name):
            continue
        for folder in document_folders(Path(kg_dir) / name):
            chunks = _read(folder / "chunks.json")
            for c in chunks if isinstance(chunks, list) else []:
                if not isinstance(c, dict):
                    continue
                text = c.get("text")
                if not isinstance(text, str) or len(text.strip()) < MIN_CHARS or not c.get("id"):
                    continue
                out.append({"chunk_id": c["id"], "doc_id": c.get("doc_id"), "domain": name,
                            "folder": str(folder), "text": text, "text_sha": text_sha(text)})
    return sorted(out, key=lambda r: r["chunk_id"])


def pick(rows: list[dict], count: int, seed: int, *, only_shas: set[str] | None = None) -> list[dict]:
    """A seeded sample of `count` rows (same seed and rows, same sample, whatever their order).
    `only_shas` keeps only chunks whose text an earlier run scored (design note 4)."""
    rows = sorted(rows, key=lambda r: r["chunk_id"])
    if only_shas is not None:
        rows = [r for r in rows if r["text_sha"] in only_shas]
    chosen = random.Random(seed).sample(rows, min(count, len(rows)))
    return sorted(chosen, key=lambda r: r["chunk_id"])


def neighbourhood(folder: Path, chunk_id: str) -> dict:
    obs = _read(Path(folder) / "observations.json")
    rels = _read(Path(folder) / "relationships.json")
    return {"entities": [o for o in (obs if isinstance(obs, list) else [])
                         if isinstance(o, dict) and o.get("chunk_id") == chunk_id],
            "relationships": [r for r in (rels if isinstance(rels, list) else [])
                              if isinstance(r, dict) and r.get("chunk_id") == chunk_id]}


def _cap(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text[:VALUE_CHARS]


def _inferred(item: dict) -> str:
    return " [inferred]" if item.get("_derivation") == "inferred" else ""


def _entity_line(e: dict) -> str:
    line = f'- {e.get("entity_class") or "ENTITY"} "{e.get("name")}"'
    if e.get("type"):
        line += f' (type: {e["type"]})'
    if e.get("_valid_from") and e.get("_valid_precision") not in (None, "none"):
        line += f'; date {str(e["_valid_from"])[:10]} ({e["_valid_precision"]})'
    if e.get("description"):
        line += f"; about: {_cap(e['description'])}"
    for key, value in e.items():
        # A declared free-text property is rendered too, capped at VALUE_CHARS (design note 2).
        if key.startswith(RESERVED_PREFIX) or key in OBSERVATION_OWN_KEYS or value in (None, "", [], {}):
            continue
        line += f"; {key}: {_cap(value)}"
    return line + _inferred(e)


def _relationship_line(r: dict) -> str:
    line = f'- "{r.get("source_name")}" {r.get("rel_type")} "{r.get("target_name")}"'
    if r.get("role"):
        line += f' (role: {r["role"]})'
    return line + _inferred(r)


def render_facts(nb: dict) -> str:
    entities, relationships = nb.get("entities") or [], nb.get("relationships") or []
    if not entities and not relationships:
        return "(nothing was extracted from this chunk)"
    lines = []
    if entities:
        lines += ["Entities:", *(_entity_line(e) for e in entities)]
    if relationships:
        lines += ["Relationships:", *(_relationship_line(r) for r in relationships)]
    return "\n".join(lines)

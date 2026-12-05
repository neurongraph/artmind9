"""`artmind preprocess names list` (spec 2026-12-05 §8.1): the proposals recorded in the
documents' `<key>_chunks/preprocess.json`, grouped by heard spelling, minus the spellings already
approved or rejected. Reads files only (no graph, no LLM)."""
from __future__ import annotations

import json

DOCUMENT_SAMPLE = 10


def _fold(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def list_proposals(domain: str, limit: int = 100) -> dict:
    """`{rows, rows_total, truncated, documents_read}`; rows `{heard, occurrences, documents,
    sources, candidates}`, most documents first."""
    from artmind import domain_config
    from artmind.preprocess.documents import converted_documents
    from artmind.preprocess.run import DETAILS_FILE

    decided = set(domain_config.corrections_index(domain)) | {_fold(r) for r in domain_config.name_rejections(domain)}
    groups: dict[str, dict] = {}
    read = 0
    for doc in converted_documents([domain]):
        try:
            details = json.loads((doc.chunks_dir / DETAILS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        read += 1
        for p in details.get("proposals") or []:
            key = _fold(p.get("heard") or "")
            if not key or key in decided:
                continue
            g = groups.setdefault(key, {"heard": p["heard"], "occurrences": 0, "sources": [], "candidates": {}})
            g["occurrences"] += len(p.get("at") or [1])
            if doc.source_path not in g["sources"]:
                g["sources"].append(doc.source_path)
            for c in p.get("candidates") or []:
                ident = (c.get("class"), c.get("name"))
                if c.get("score", 0) > g["candidates"].get(ident, {}).get("score", -1):
                    g["candidates"][ident] = c
    rows = []
    for g in groups.values():
        cands = sorted(g["candidates"].values(), key=lambda c: (-c.get("score", 0), c.get("name") or ""))
        rows.append({"heard": g["heard"], "occurrences": g["occurrences"], "documents": len(g["sources"]),
                     "sources": g["sources"][:DOCUMENT_SAMPLE], "candidates": cands[:3]})
    rows.sort(key=lambda r: (-r["documents"], -r["occurrences"], r["heard"].casefold()))
    return {"rows": rows[:limit], "rows_total": len(rows), "truncated": len(rows) > limit, "documents_read": read}

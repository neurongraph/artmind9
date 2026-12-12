"""Drop-log summary (spec 2026-12-10 §6.8, §13 "Drop log").

Reads `LOGS_DIR/extraction-debug/<domain>/<folder>/drops.json` (written by `ingest._write_drops`
in linking mode) and the staged folders `KG_DIR/<domain>/<folder>/` of a domain and its dotted
children. No Neo4j, no LLM, no writes. Prints counts, shares and folder names; the items the
model wrote (names from the corpus) only when `samples` asks for them.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path

from artmind.atomic_dir import is_scratch

#: Reasons that change an item and keep it (spec §6.8): not counted as removed items.
ADJUSTING = frozenset({"downgraded", "undeclared_type", "undeclared_property", "bad_value",
                       "label_as_occasion", "unstorable_value"})
#: Spec §13: a reason above this share of items needs an explanation.
WARN_SHARE = 0.05


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def family_domains(kg_dir: Path, domain: str) -> list[str]:
    """`domain` and its dotted children that have a staging directory, sorted."""
    kg_dir = Path(kg_dir)
    if not kg_dir.is_dir():
        return []
    return sorted(p.name for p in kg_dir.iterdir()
                  if p.is_dir() and (p.name == domain or p.name.startswith(domain + ".")))


def document_folders(domain_dir: Path) -> list[Path]:
    """Staged document folders: not scratch siblings, not table2graph folders."""
    out = []
    for p in sorted(domain_dir.iterdir()):
        if not p.is_dir() or is_scratch(p):
            continue
        doc = _read(p / "document.json")
        if isinstance(doc, dict) and doc.get("source_kind") == "table":
            continue
        out.append(p)
    return out


def extraction_mode_of(domain: str) -> str:
    """The domain's own schema's `extraction:` mode (`open` when absent)."""
    from artmind import temporal
    from artmind.schema_validate import extraction_mode

    return extraction_mode(temporal.load_schema(domain))


def summarise_drops(domain: str, *, kg_dir: Path, logs_dir: Path,
                    mode_of: Callable[[str], str | None] | None = None, samples: int = 0) -> dict:
    mode_of = mode_of or extraction_mode_of
    kg_dir, logs_dir = Path(kg_dir), Path(logs_dir)
    warnings: list[str] = []
    per_domain: list[dict] = []
    counts: Counter = Counter()
    docs_with: dict[str, set] = defaultdict(set)
    picked: dict[str, list] = defaultdict(list)
    kept_total = 0
    for name in family_domains(kg_dir, domain):
        mode = mode_of(name) or "open"
        if mode != "linking":
            warnings.append(f"{name}: extracts in open mode; only linking mode logs drops (spec §6.8)")
        row = {"domain": name, "mode": mode, "documents": 0, "logged": 0,
               "kept": {"observations": 0, "relationships": 0}, "dropped": 0, "adjusted": 0}
        for folder in document_folders(kg_dir / name):
            row["documents"] += 1
            obs = _read(folder / "observations.json")
            rels = _read(folder / "relationships.json")
            row["kept"]["observations"] += len(obs) if isinstance(obs, list) else 0
            row["kept"]["relationships"] += len(rels) if isinstance(rels, list) else 0
            path = logs_dir / "extraction-debug" / name / folder.name / "drops.json"
            if not path.is_file():
                continue
            log = _read(path)
            raw_counts = log.get("counts") or {} if isinstance(log, dict) else None
            if (not isinstance(raw_counts, dict)
                    or not all(isinstance(n, int) and not isinstance(n, bool) for n in raw_counts.values())):
                warnings.append(f"{name}/{folder.name}: drops.json unreadable, skipped")
                continue
            row["logged"] += 1
            for reason, n in raw_counts.items():
                counts[reason] += n
                docs_with[reason].add(f"{name}/{folder.name}")
                row["adjusted" if reason in ADJUSTING else "dropped"] += n
            for item in log.get("items") or []:
                reason = item.get("reason") if isinstance(item, dict) else None
                if samples and reason and len(picked[reason]) < samples:
                    picked[reason].append({"folder": folder.name, "item": item.get("item")})
        kept_total += row["kept"]["observations"] + row["kept"]["relationships"]
        per_domain.append(row)
    if not per_domain:
        warnings.append(f"{domain}: nothing staged")
    dropped = sum(n for r, n in counts.items() if r not in ADJUSTING)
    adjusted = sum(n for r, n in counts.items() if r in ADJUSTING)
    items = kept_total + dropped
    reasons = []
    for reason, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        entry = {"reason": reason, "count": n, "share": round(n / items, 4) if items else None,
                 "effect": "adjusted" if reason in ADJUSTING else "dropped",
                 "documents": len(docs_with[reason])}
        if samples:
            entry["samples"] = picked[reason]
        reasons.append(entry)
    over = [r["reason"] for r in reasons if r["share"] is not None and r["share"] > WARN_SHARE]
    for r in reasons:
        if r["reason"] in over:
            warnings.append(f"{r['reason']}: {r['share']:.1%} of items, above 5 % (spec §13: explain it)")
    return {"domain": domain, "domains": per_domain, "items": items, "dropped": dropped,
            "adjusted": adjusted, "reasons": reasons, "over_threshold": over, "warnings": warnings}

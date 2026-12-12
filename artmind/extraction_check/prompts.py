"""Prompts, parsing and scoring for the reconstruction check (spec 2026-12-10 §13, design note 3).

The writer sees only the facts extracted from a chunk; the judge sees the chunk text and the
writer's claims. Pure functions: no I/O, no LLM.
"""
from __future__ import annotations

#: Part of every cache key; bump when a prompt or the answer shape changes.
PROMPT_VERSION = 1
#: Cap on the chunk text the judge reads.
CHUNK_CHARS = 12000

WRITER_PROMPT = """You are given facts that a knowledge graph holds about one passage of a document.
You never saw the passage. Write, from these facts only, the plain statements the passage most
likely made: one statement per claim, each a short sentence. Say who did what, where and when
whenever the facts say so. Do not invent anything the facts do not support. A fact marked
[inferred] was not said in the passage; write it as a likely statement anyway.

Facts:
{facts}

Answer with JSON only: {{"claims": ["...", "..."]}}"""

JUDGE_PROMPT = """You compare a passage with statements someone wrote without seeing it.

1. List the passage's own factual claims: each thing it says happened, is, or was decided, as a
   short sentence. Skip headings, greetings and filler.
2. For each passage claim, say whether the statements recover it: "yes" (the same claim),
   "partial" (part of it, or less precisely), "no" (missing or contradicted).
3. For each passage claim, say whether it names a role (who did it or took part, where it
   happened) and, if so, whether the statements name the same one; and whether it carries a date or
   time and, if so, whether the statements carry the same date.

Passage:
{text}

Statements:
{claims}

Answer with JSON only:
{{"claims": [{{"claim": "...", "recovered": "yes|partial|no",
  "role": {{"present": true, "recovered": false}},
  "date": {{"present": false, "recovered": false}}}}]}}"""


def writer_prompt(facts: str) -> str:
    return WRITER_PROMPT.format(facts=facts)


def judge_prompt(text: str, claims: list[str]) -> str:
    listed = "\n".join(f"{i}. {c}" for i, c in enumerate(claims, 1)) or "(none)"
    return JUDGE_PROMPT.format(text=text[:CHUNK_CHARS], claims=listed)


def parse_claims(parsed) -> list[str]:
    items = parsed.get("claims") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        return []
    out = []
    for c in items:
        if isinstance(c, dict):
            c = c.get("claim") or c.get("text")
            if c is None:
                continue
        if str(c).strip():
            out.append(str(c).strip())
    return out


def _truthy(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes"))


def _flag(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    present = _truthy(raw.get("present"))
    return {"present": present, "recovered": present and _truthy(raw.get("recovered"))}


def parse_judged(parsed) -> list[dict]:
    """The judge's claims, normalised; ValueError when the answer has no `claims` list."""
    items = parsed.get("claims") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        raise ValueError("judge answer has no claims list")
    out = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("claim") or "").strip():
            continue
        rec = str(item.get("recovered") or "").strip().lower()
        out.append({"claim": str(item["claim"]).strip(),
                    "recovered": rec if rec in ("yes", "partial", "no") else "no",
                    "role": _flag(item.get("role")), "date": _flag(item.get("date"))})
    return out


def _share(hit: float, n: int) -> float | None:
    return round(hit / n, 4) if n else None


def score_chunk(judged: list[dict]) -> dict:
    n = len(judged)
    hit = sum(1.0 if c["recovered"] == "yes" else 0.5 if c["recovered"] == "partial" else 0.0 for c in judged)
    roles = [c["role"] for c in judged if c["role"]["present"]]
    dates = [c["date"] for c in judged if c["date"]["present"]]
    return {"claims": n, "claims_share": _share(hit, n),
            "roles": len(roles), "roles_share": _share(sum(r["recovered"] for r in roles), len(roles)),
            "dates": len(dates), "dates_share": _share(sum(d["recovered"] for d in dates), len(dates))}


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def summarise(chunks: list[dict]) -> dict:
    """Macro means of the per-chunk shares that are not None; failed and skipped chunks are counted apart."""
    scored = [c for c in chunks if "failed" not in c and "skipped" not in c]
    return {"chunks_scored": len(scored), "failed": sum(1 for c in chunks if "failed" in c),
            "skipped": sum(1 for c in chunks if "skipped" in c),
            "claims": _mean([c["claims_share"] for c in scored if c["claims_share"] is not None]),
            "roles": _mean([c["roles_share"] for c in scored if c["roles_share"] is not None]),
            "dates": _mean([c["dates_share"] for c in scored if c["dates_share"] is not None]),
            "counts": {k: sum(c[k] for c in scored) for k in ("claims", "roles", "dates")}}

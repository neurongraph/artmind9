"""The built-in `names` step (spec 2026-12-05 §5): apply learned corrections, propose the rest.

No LLM. Reads the domain's plan config (`domain_config`) and one read query over the graph. If
the graph cannot be reached, learned corrections still apply and no proposals are made.
"""
from __future__ import annotations

from loguru import logger

from artmind import domain_config
from artmind.name_correction import (
    PROPOSE_MIN_OBSERVATIONS, KnownName, apply_corrections, candidate_phrases, propose,
)

# Known names read per document: enough for a large personal graph, ordered by observations so a
# cap drops the one-note names first.
KNOWN_NAMES_LIMIT = 5000

_KNOWN_NAMES_CYPHER = """
MATCH (node:Entity)
WHERE node.entity_class IN $classes
  AND (node._domain = $domain OR node._domain STARTS WITH ($domain + '.'))
RETURN node.name AS name, node.entity_class AS entity_class,
       coalesce(node.aliases, []) AS aliases,
       coalesce(node._observation_count, 0) AS observations
ORDER BY observations DESC, name
LIMIT $limit
"""


def known_names(session_factory, *, domain: str, schema: dict) -> list[KnownName] | None:
    """`named_classes(schema)` entities of `domain` and its children, with aliases and
    observation counts; None when the graph cannot be read (never raises)."""
    from artmind.identity_classes import named_classes

    classes = named_classes(schema)
    if not classes:
        return []
    try:
        with session_factory() as session:
            rows = session.run(_KNOWN_NAMES_CYPHER, classes=sorted(classes), domain=domain,
                               limit=KNOWN_NAMES_LIMIT).data()
    except Exception as e:  # an unreachable graph costs proposals, never the document
        logger.warning("Preprocess names: graph unavailable, applying learned corrections only ({})", e)
        return None
    return [
        KnownName(r["name"], r["entity_class"], tuple(a for a in (r.get("aliases") or []) if a),
                  int(r.get("observations") or 0))
        for r in rows if r.get("name")
    ]


def _default_session_factory():
    from artmind.graph_query import read_session

    return read_session()


def run_names_step(text: str, *, domain: str, schema: dict, step, session_factory=None) -> tuple[str, dict, dict]:
    """`(text, record, details)`. Learned corrections are applied whatever happens to the graph;
    proposals never change the text. A broken plan config raises `DomainConfigError` (the runner
    keeps the input and records why). `details` carries the correction and proposal records for
    `preprocess.json`, plus `known` (names a later LLM step may show the model)."""
    corrections = domain_config.corrections_index(domain)
    rejected = set(domain_config.name_rejections(domain))
    corrected, applied = apply_corrections(text, corrections)

    known = known_names(session_factory or _default_session_factory, domain=domain, schema=schema)
    if known is None:  # spec §5.1: no graph, no proposals
        record = {"id": step.id, "corrections": len(applied), "proposals": 0,
                  "skipped": "graph unreachable: no proposals"}
        return corrected, record, {"corrections": applied, "proposals": [], "known": []}
    try:
        narrator = domain_config.narrator(domain)
    except domain_config.DomainConfigError:
        narrator = None
    # The narrator and the step's own `names:` are trusted spellings: matched even in an empty
    # graph, so they count as established (PROPOSE_MIN_OBSERVATIONS).
    listed = [(n, "") for n in (getattr(step, "names", ()) or ())]
    if narrator:
        listed += [(n, narrator["entity_class"]) for n in [narrator["name"], *narrator.get("aliases", [])]]
    pool = list(known) + [KnownName(n, cls, (), PROPOSE_MIN_OBSERVATIONS) for n, cls in listed]
    spelled = ({k.name for k in pool} | {a for k in pool for a in k.aliases}
               | {name for name, _cls in corrections.values()})
    proposals = propose(candidate_phrases(corrected, spelled), pool, rejected)
    for p in proposals:
        for c in p["candidates"]:
            c["class"] = c["class"] or None
    record = {"id": step.id, "corrections": len(applied), "proposals": len(proposals), "skipped": None}
    details = {"corrections": applied, "proposals": proposals, "known": sorted({k.name for k in pool})}
    return corrected, record, details

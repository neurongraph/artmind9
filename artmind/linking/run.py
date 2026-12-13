"""The linking steps over one text (spec 2026-12-10 §6.4, §6.8): call 1 (mentions, labels and
occasions linked to the domain vocabulary) and its code checks, then call 2 (relationships) and
its checks. `ingest.extract_kg` runs them chunk by chunk, with its own resume and cache; `artmind
update` and `review reextract` run `extract_text` over a bare text. The LLM call is the caller's:
`step(name, build_prompt) -> (answer, ok)`, where `build_prompt(text)` returns the prompt for the
text (or for a piece of it, when the caller splits a cut-off answer)."""
from __future__ import annotations

from dataclasses import dataclass, field

from loguru import logger

from artmind.linking import candidates as linking_candidates, prompts as linking_prompts
from artmind.linking.check import Drops, check_links, check_relationships


@dataclass
class LinkedText:
    entities: list[dict] = field(default_factory=list)
    #: Role edges from call 1 followed by the call-2 relationships.
    relationships: list[dict] = field(default_factory=list)
    properties: list[dict] = field(default_factory=list)
    drops: Drops = field(default_factory=Drops)
    #: Names of the steps that failed (`entities`, `properties`, `relationships`).
    failed: list[str] = field(default_factory=list)


def answers_of(answer) -> list | None:
    """A linking answer as a list of objects, or None when none of it is an object."""
    answers = answer if isinstance(answer, list) else [answer]
    return answers if any(isinstance(a, dict) for a in answers) else None


def link_entities(text: str, schema: dict, vocab, step, *, anchor: str | None = None, stems=(),
                  interpreted: bool = False, label: str = "") -> tuple[list, list, Drops, bool]:
    """`(entities, role_edges, drops, ok)`: call 1 over `text` and its checks."""
    cands, capped = linking_candidates.build(text, vocab, schema)
    if capped:
        logger.warning("  {}more than {} vocabulary candidates; the rest are left out",
                       f"{label} — " if label else "", linking_candidates.CANDIDATE_CAP)
    answer, ok = step("entities", lambda piece: linking_prompts.call1(piece, schema, cands))
    answers = answers_of(answer) if ok else None
    if answers is None:
        return [], [], Drops(), False
    entities, role_edges, drops = check_links(
        answers, text, schema, cands, anchor=anchor, stems=list(stems), interpreted=interpreted,
    )
    return entities, role_edges, drops, True


def link_relationships(text: str, schema: dict, entities: list[dict], role_edges: list[dict],
                       drops: Drops, step, *, interpreted: bool = False) -> tuple[list, Drops, bool]:
    """`(relationships, drops, ok)`: call 2 over the linked entities and its checks. The result
    holds `role_edges` first, and `drops` is extended with what the checks rejected."""
    answer, ok = step("relationships", lambda piece: linking_prompts.call2(piece, schema, entities))
    answers = answers_of(answer) if ok else None
    if answers is None:
        return [], drops, False
    rels, found = check_relationships(
        answers, text, schema, entities, interpreted=interpreted, existing=role_edges,
    )
    drops.extend(found)
    return [*role_edges, *rels], drops, True


def extract_text(text: str, schema: dict, *, domain: str = "", vocab, step, anchor: str | None = None,
                 stems=(), interpreted: bool = False, properties_step=None) -> LinkedText:
    """Call 1, optionally the properties call, then call 2, over one text. `properties_step(entities)`
    returns `(raw property items, ok)`; it is called only when given and there are entities. A
    failed call 1 returns nothing; a failed call 2 keeps the entities."""
    out = LinkedText()
    entities, role_edges, drops, ok = link_entities(
        text, schema, vocab, step, anchor=anchor, stems=stems, interpreted=interpreted,
        label=domain,
    )
    if not ok:
        out.failed.append("entities")
        return out
    out.entities, out.drops = entities, drops
    if not entities:
        return out
    if properties_step is not None:
        props, ok = properties_step(entities)
        if not ok:
            out.failed.append("properties")
        out.properties = [p for p in props or [] if isinstance(p, dict)] if ok else []
    rels, out.drops, ok = link_relationships(
        text, schema, entities, role_edges, drops, step, interpreted=interpreted,
    )
    if not ok:
        out.failed.append("relationships")
        out.relationships = list(role_edges)
    else:
        out.relationships = rels
    return out

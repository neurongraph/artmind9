"""Assemble extraction prompts at runtime from `domains/meta.yaml` (the shared
prose shell) plus a domain schema's structured `entity_types` map (the
per-class declarations).

Before the redesign, `entities_prompt`/`properties_prompt`/`relationships_prompt`
were hand-written prose stored verbatim in each `*_schema.yaml` -- one source of
truth duplicated three ways (the prompt itself, `harmonizer.py`'s regex-block
sync, `schema_reference.py`'s regex-block parse). Now the schema declares only
the content (kind, description, properties, relates_to); this module renders
that content into the same shape of prompt text extraction.py has always
produced, so `ingest.py`/`update.py` call sites are unaffected.

Two placeholder styles coexist in a template, deliberately:
  - `{{DOUBLE_BRACE}}` tokens are filled in HERE via plain string replacement.
  - `{text}` / `{entities_list}` (single brace) are left untouched -- they are
    filled in later, per chunk, by extraction.py's existing `build_*_prompt`.
str.format() is never used: the OUTPUT FORMAT section of every template
contains literal JSON `{` `}` that must survive unparsed.
"""
from __future__ import annotations

from functools import lru_cache

import yaml

from paths import DOMAIN_META_PATH


@lru_cache(maxsize=1)
def _load_meta_cached(meta_path_str: str) -> dict:
    from pathlib import Path

    return yaml.safe_load(Path(meta_path_str).read_text(encoding="utf-8")) or {}


def load_meta() -> dict:
    """Load and cache `domains/meta.yaml`. Cache keyed on path so tests using a
    different ARTMIND_HOME/meta.yaml don't see a stale module-level value."""
    return _load_meta_cached(str(DOMAIN_META_PATH))


def _fill(template: str, tokens: dict[str, str]) -> str:
    out = template
    for key, value in tokens.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def _render_guidance_section(guidance: str | None, heading: str) -> str:
    """Render an optional domain-wide guidance block, or '' if absent.

    Rendered as its own section between the universal numbered rules and the
    next banner, so a domain's judgment calls (e.g. "capture every rate tier
    for each product") sit alongside -- not mixed into -- the universal rules.
    """
    text = (guidance or "").strip()
    if not text:
        return ""
    return f"\n{heading}\n{text}\n"


def _render_property_block(cls: str, decl: dict) -> str:
    properties = decl.get("properties") or {}
    if not properties:
        return ""
    lines = [f"For {cls}, extract:"]
    for name, prop_decl in properties.items():
        pd = prop_decl if isinstance(prop_decl, dict) else {}
        hint = pd.get("hint", "")
        lines.append(f"  - {name}" + (f" ({hint})" if hint else "")
                     + (" (required when stated)" if pd.get("required") is True else ""))
    guidance = (decl.get("guidance") or "").strip()
    if guidance:
        lines.append(f"  {guidance}")
    return "\n".join(lines)


def _render_anchor_date_section(entity_types: dict, anchor_date: str | None) -> str:
    """The DATES instruction, or '' when no class in `entity_types` has a `temporal:` property.

    Lists the exact `temporal:`-tagged properties so the instruction cannot bleed into
    free-text ones, and the value forms `temporal.parse_valid` reads (spec 2026-11-15 §3.3):
    a day, a range (whenever the text gives one), a month, a quarter, a year, each optionally
    followed by the original wording in parentheses. With the document's own date
    (`anchor_date`) it also anchors relative phrases ("today", "evening") to it; without one
    (fiction has `temporal:` properties but no `relative_anchor`) the forms are still listed.
    Rendered into PROPERTY_BLOCKS rather than as a template token: a vault's `meta.yaml` is
    the user's own file and may predate any new token.
    """
    names = [
        f"{cls}.{prop}"
        for cls, decl in entity_types.items()
        for prop, prop_decl in (decl.get("properties") or {}).items()
        if isinstance(prop_decl, dict) and prop_decl.get("temporal")
    ]
    if not names:
        return ""
    anchor = (
        f"This passage is from a document dated {anchor_date}. Relative time\n"
        'expressions in it ("today", "this evening", "yesterday", "last Tuesday")\n'
        "are relative to that date.\n"
    ) if anchor_date else ""
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "DATES:\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{anchor}"
        f"Only these properties take a date: {', '.join(names)}.\n"
        "Do not add a date property to any other entity or class -- a person,\n"
        "place or object is not dated by appearing in this passage.\n"
        "Start each value with one of these, then the original wording in\n"
        'parentheses if it adds anything, e.g. "2026-01-07 (evening)":\n'
        "  - a date: YYYY-MM-DD\n"
        "  - a range: YYYY-MM-DD to YYYY-MM-DD -- use it whenever the text gives one\n"
        "  - a month: YYYY-MM\n"
        "  - a quarter: YYYY-Qn\n"
        "  - a year: YYYY\n"
        "Use a date the passage states or implies; never invent one. Omit the\n"
        "property when the passage gives no time reference at all."
    )


def assemble_properties_prompt(
    schema: dict,
    meta: dict | None = None,
    anchor_date: str | None = None,
    classes: "set[str] | None" = None,
) -> str:
    """`anchor_date` is the document's own date (`temporal.relative_anchor`, see
    `artmind.temporal.relative_anchor_date`) -- omitted, the DATES section lists the value
    forms without anchoring relative phrases. `classes` limits the
    class blocks and the DATES section to these classes -- the classes of the chunk's entities
    (`extraction.build_properties_prompt`, spec 2026-11-15 §2.1); None renders every class (the
    `domains properties-prompt` command)."""
    meta = meta if meta is not None else load_meta()
    entity_types = {c: d for c, d in (schema.get("entity_types") or {}).items()
                    if classes is None or c in classes}
    blocks = [_render_property_block(cls, decl) for cls, decl in entity_types.items() if decl.get("properties")]
    dates = _render_anchor_date_section(entity_types, anchor_date)
    if dates:
        blocks.append(dates)
    tokens = {
        "SUBJECT": schema.get("subject") or schema.get("description", "")[:120],
        "PROPERTY_BLOCKS": "\n\n".join(blocks),
        # A vault's meta.yaml older than this change still carries the token: blank it.
        "PROPERTY_VOCABULARY": "",
        "GUIDANCE": _render_guidance_section(
            (schema.get("guidance") or {}).get("properties"), "DOMAIN-SPECIFIC GUIDANCE:"
        ),
    }
    return _fill(meta["prompt_templates"]["properties"], tokens)


def relationship_pairs(entity_types: dict) -> list[tuple[str, str, list[str]]]:
    """Flatten every class's relates_to into (a, b, [rel_type, ...]) rows.

    Declared from one side only by convention; a defensive dedupe collapses
    the rare case where both sides of a pair declare it (e.g. a harmonized
    child schema pulling in both parent classes independently), merging their
    rel_type lists rather than emitting the pair twice. Entries are read by
    `schema_validate.relationship_entries`: a string entry verbatim, a map entry by name.
    """
    from artmind.schema_validate import relationship_entries

    seen: dict[frozenset, tuple[str, str, list[str]]] = {}
    for cls, decl in entity_types.items():
        for target, rel_types in (decl.get("relates_to") or {}).items():
            texts = [e.text for e in relationship_entries(rel_types)]
            key = frozenset((cls, target))
            if key in seen:
                a, b, existing = seen[key]
                merged = existing + [t for t in texts if t not in existing]
                seen[key] = (a, b, merged)
            else:
                seen[key] = (cls, target, texts)
    return list(seen.values())

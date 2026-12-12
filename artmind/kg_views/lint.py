"""Advisory warnings on a view's Cypher (spec 2026-12-10 §9.2). Never errors.

Detection is textual on the masked Cypher (`model._mask`): a string literal or comment never
matches a keyword. Schema-dependent checks need the view's domains' schema (family merged).
"""

from __future__ import annotations

import re

from artmind.kg_views.model import _MASK_RE, _mask

_REL_TYPE_ONE = re.compile(
    r"\brel_type\s*(?:=|:)\s*'[^']*'|\brel_type\s+IN\s*\[\s*'[^']*'\s*\]", re.I
)
_NAME_WORDS = re.compile(r"\bname\s*\)?\s*(?:CONTAINS\b|=~)", re.I)

ONE_PREDICATE = "reads one predicate; read the role instead (`r.role = 'where'`)"
WORDS_IN_NAMES = "matches words in names; read the type or its family instead"
INFERRED = "includes inferred facts; add `coalesce(r._derivation,'stated') <> 'inferred'` unless that is intended"


def _schemas(domains) -> list[dict]:
    from artmind import schema_validate

    out = []
    for d in domains:
        try:
            out.append(schema_validate.family_schema(d))
        except Exception:  # noqa: BLE001 - advisory only; an unreadable schema means no warning
            continue
    return out


def view_warnings(cypher: str, domains) -> list[str]:
    from artmind import schema_validate

    masked = _mask(cypher)
    schemas = _schemas(domains)
    roles = any(schema_validate.declares_roles(s) for s in schemas)
    out: list[str] = []
    if roles and any(masked[m.start():m.start() + 8].lower() == "rel_type" for m in _REL_TYPE_ONE.finditer(cypher)):
        out.append(ONE_PREDICATE)
    if _NAME_WORDS.search(masked):
        occasions = {c.upper() for s in schemas for c in schema_validate.classes_with_identity(s, "occasion")}
        literals = {m.group()[1:-1].upper() for m in _MASK_RE.finditer(cypher) if m.group()[:1] in "'\""}
        if occasions & literals:
            out.append(WORDS_IN_NAMES)
    if roles and "RELATES_TO" in masked.upper() and "_derivation" not in masked:
        out.append(INFERRED)
    return out

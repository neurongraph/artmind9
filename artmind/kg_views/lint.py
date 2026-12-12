"""Advisory warnings on a view's Cypher (spec 2026-12-10 §9.2). Never errors.

Detection is textual on the masked Cypher (`model._mask`): a string literal or comment never
matches a keyword. Schema-dependent checks need the view's domains' schema (family merged).
"""

from __future__ import annotations

import re

from artmind.kg_views.model import _mask

_REL_TYPE_ONE = re.compile(
    r"\brel_type\s*(?:=|:)\s*'[^']*'|\brel_type\s+IN\s*\[\s*'[^']*'\s*\]", re.I
)
_NAME_WORDS = re.compile(r"\bname\s*\)*\s*(?:CONTAINS\b|=~)", re.I)
_CLASS_EQ = re.compile(r"\bentity_class\s*(?:=|:)\s*'([^']*)'", re.I)
_CLASS_IN = re.compile(r"\bentity_class\s+IN\s*\[([^\]]*)\]", re.I)
_CLASS_PARAM = re.compile(r"\bentity_class\s*(?:=|:)\s*\$", re.I)
_REL_VAR = re.compile(r"\[\s*([A-Za-z_]\w*)\s*:\s*RELATES_TO\b", re.I)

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


def _class_literals(cypher: str) -> set[str]:
    """Class names written in `entity_class` positions. A class reached only through a
    variable bound elsewhere (`MATCH (e:Entity)` then `e.entity_class` set by a param or
    a path) is not seen: this is textual, not a query planner."""
    names = {m.group(1).upper() for m in _CLASS_EQ.finditer(cypher)}
    for m in _CLASS_IN.finditer(cypher):
        names |= {x.upper() for x in re.findall(r"'([^']*)'", m.group(1))}
    return names


def view_warnings(cypher: str, domains) -> list[str]:
    from artmind import schema_validate

    masked = _mask(cypher)
    schemas = _schemas(domains)
    roles = any(schema_validate.declares_roles(s) for s in schemas)
    out: list[str] = []
    if roles:
        for m in _REL_TYPE_ONE.finditer(cypher):
            if masked[m.start():m.start() + 8].lower() != "rel_type":
                continue
            literal = re.search(r"'([^']*)'", m.group())
            if literal and literal.group(1).upper() == "HAS_MEMBER":
                continue
            out.append(ONE_PREDICATE)
            break
    if _NAME_WORDS.search(masked):
        occasions = {c.upper() for s in schemas for c in schema_validate.classes_with_identity(s, "occasion")}
        if occasions and (occasions & _class_literals(cypher) or _CLASS_PARAM.search(masked)):
            out.append(WORDS_IN_NAMES)
    if roles:
        variables = {m.group(1) for m in _REL_VAR.finditer(masked)}
        if "RELATES_TO" in masked.upper() and not variables:
            out.append(INFERRED)  # an unbound edge cannot be filtered
        elif any(not re.search(rf"coalesce\(\s*{re.escape(v)}\._derivation", masked) for v in variables):
            out.append(INFERRED)
    return out

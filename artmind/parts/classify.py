"""The classification call for part candidates and its checks (spec 2026-12-10 §6.5 item 2).

One call per batch of a section's candidates picks each part's class, declared type and declared
measure / closed-value properties. The prompt is built from the schema only; code names and keys
every part. Pure: no I/O, no LLM.
"""
from __future__ import annotations

import json
import re

from artmind.linking.check import Drops
from artmind.parts.candidates import Candidate
from artmind.schema_validate import class_identifier, class_identity, class_types, type_key
from artmind.structure import PATH_SEP

#: Bump when the prompt changes; part of the answer cache key.
PARTS_PROMPT_VERSION = 1
#: A candidate's shown text is cut to this many characters.
SHOWN_CHARS = 600


def part_classes(schema: dict) -> list[str]:
    """The schema's classes with `identity: part`, in schema order."""
    types = schema.get("entity_types") if isinstance(schema, dict) else None
    return [c for c in (types or {}) if class_identity(schema, c) == "part"]


def _shown(cand: Candidate, body: str) -> str:
    return body[cand.start:cand.end][:SHOWN_CHARS]


def batches(cands: list[Candidate], body: str, *, max_candidates: int = 400,
            max_chars: int = 40_000) -> list[list[Candidate]]:
    """Candidates grouped by their top-level path label (candidates with no path form one group),
    each group split when it passes `max_candidates` or `max_chars` of shown text. Document order."""
    groups: dict[str, list[Candidate]] = {}
    for cand in cands:
        groups.setdefault(cand.path.split(PATH_SEP, 1)[0] if cand.path else "", []).append(cand)
    out: list[list[Candidate]] = []
    for group in groups.values():
        current: list[Candidate] = []
        size = 0
        for cand in group:
            n = len(_shown(cand, body))
            if current and (len(current) >= max_candidates or size + n > max_chars):
                out.append(current)
                current, size = [], 0
            current.append(cand)
            size += n
        if current:
            out.append(current)
    return out


def _properties(decl: dict) -> dict:
    props = decl.get("properties")
    return props if isinstance(props, dict) else {}


def _measure_unit(prop) -> str | None:
    unit = prop.get("unit") if isinstance(prop, dict) else None
    return str(unit) if unit not in (None, "") else None


def _closed_values(prop) -> list[str]:
    values = prop.get("values") if isinstance(prop, dict) else None
    return [str(v) for v in values] if isinstance(values, list) and values else []


def _class_lines(schema: dict, cls: str) -> list[str]:
    decl = schema["entity_types"][cls]
    lines = [f"- {cls}: {str(decl.get('description') or '').strip()}".rstrip(": ").rstrip()]
    types = class_types(decl)
    if types:
        lines.append(f"    types: {', '.join(types)}")
    for key, prop in _properties(decl).items():
        unit, values = _measure_unit(prop), _closed_values(prop)
        about = str(prop.get("description") or "").strip() if isinstance(prop, dict) else ""
        if unit:
            lines.append(f"    property {key} (a measure in {unit}; give the figure as written): {about}".rstrip(": "))
        elif values:
            lines.append(f"    property {key} (one of: {', '.join(values)}): {about}".rstrip(": "))
    identifier = class_identifier(schema, cls)
    if identifier:
        lines.append(f"    identifier {identifier}: copy it exactly as written when the text has one")
    return lines


def prompt(batch: list[Candidate], schema: dict, body: str, context_block: str = "") -> str:
    """The classification prompt for one batch, built from the schema only."""
    lines = ["Below are the parts of a document (clauses, sections, lists, items, table rows), each "
             "marked P<n>. Decide which of them are parts of one of these classes.", "", "Part classes:"]
    for cls in part_classes(schema):
        lines.extend(_class_lines(schema, cls))
    if context_block.strip():
        lines += ["", context_block.strip()]
    lines += ["", "Parts:"]
    for cand in batch:
        text = " ".join(_shown(cand, body).split())
        lines.append(f"P{cand.n} [{cand.kind}] {cand.path}: {text}")
    lines += [
        "",
        "Answer a JSON list with one object per part that belongs to one of the classes above:",
        '{"p": "P3", "class": "<class>", "type": "<one of the class\'s types, or omit>", '
        '"properties": {"<property>": "<value>"}}',
        "Skip the parts that belong to none. Never name or rename anything. Give a property only "
        "when the text states it, and only the properties listed for the class. Answer with the "
        "JSON list only.",
    ]
    return "\n".join(lines)


def _index(value) -> int | None:
    """The candidate number of an answer's `p` (`P3`, `p3`, `P03`, `3`)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    m = re.fullmatch(r"\s*[Pp]?0*(\d+)\s*", str(value)) if value is not None else None
    return int(m.group(1)) if m else None


def _declared_class(raw, classes: list[str]) -> str | None:
    text = str(raw or "").strip()
    if text in classes:
        return text
    return next((c for c in classes if c.casefold() == text.casefold()), None)


def check(answer, batch: list[Candidate], schema: dict) -> tuple[dict[int, dict], Drops]:
    """`(classified, drops)` from one batch's answer: candidate `n` -> `{class, type, properties}`.
    A type outside the class's declared types is dropped (the part is kept), as is a property the
    class does not declare as a measure, closed value or identifier, or whose value fails its
    declaration."""
    drops = Drops()
    classified: dict[int, dict] = {}
    if not isinstance(answer, list):
        drops.add("malformed", item="answer")
        return classified, drops
    in_batch = {c.n for c in batch}
    classes = part_classes(schema)
    for raw in answer:
        if not isinstance(raw, dict):
            drops.add("malformed", item="answer item")
            continue
        if raw.get("p") in (None, ""):
            drops.add("no_id", item=json.dumps(raw, ensure_ascii=False)[:80])
            continue
        n = _index(raw.get("p"))
        if n is None or n not in in_batch:
            drops.add("bad_link", item=str(raw.get("p")))
            continue
        if n in classified:
            drops.add("duplicate_id", item=f"P{n}")
            continue
        cls = _declared_class(raw.get("class"), classes)
        if cls is None:
            drops.add("not_part_class", item=str(raw.get("class")))
            continue
        decl = schema["entity_types"][cls]
        declared_type = None
        if raw.get("type") not in (None, ""):
            declared_type = next((t for t in class_types(decl) if type_key(t) == type_key(raw["type"])), None)
            if declared_type is None:
                drops.add("undeclared_type", item=f"{cls}: {raw['type']}")
        props: dict = {}
        declared_props = _properties(decl)
        identifier = class_identifier(schema, cls)
        given = raw.get("properties")
        if given not in (None, {}) and not isinstance(given, dict):
            drops.add("malformed", item=f"{cls} properties")
        for key, value in (given.items() if isinstance(given, dict) else ()):
            prop = declared_props.get(key)
            if key != identifier and not (_measure_unit(prop) or _closed_values(prop)):
                drops.add("undeclared_property", item=f"{cls}.{key}")
                continue
            text = str(value).strip() if value is not None else ""
            if not text:
                continue
            values = _closed_values(prop)
            if values:
                match = next((v for v in values if v.casefold() == text.casefold()), None)
                if match is None:
                    drops.add("bad_value", item=f"{cls}.{key}")
                    continue
                props[key] = match
            elif _measure_unit(prop):
                if not any(ch.isdigit() for ch in text):
                    drops.add("bad_value", item=f"{cls}.{key}")
                    continue
                props[key] = text
            else:
                props[key] = text
        classified[n] = {"class": cls, "type": declared_type, "properties": props}
    return classified, drops

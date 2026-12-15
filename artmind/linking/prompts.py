"""The linking call and the relationships call (spec 2026-12-10 §6.4), built from the schema
alone. Part classes are never offered (a class is found one way only, §7.1)."""
from __future__ import annotations

from artmind.schema_validate import ROLES, class_identity, class_types, relationship_entries


def _types(schema: dict) -> dict:
    t = schema.get("entity_types") if isinstance(schema, dict) else None
    return t if isinstance(t, dict) else {}


def _by_kind(schema: dict, kind: str) -> list[str]:
    return [c for c in _types(schema) if class_identity(schema, c) == kind]


def _pairs(schema: dict) -> list[tuple[str, str, str, str | None]]:
    """(source class, target class, relationship name, role) for every declared entry."""
    out = []
    for src, decl in _types(schema).items():
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        for dst, entries in (targets.items() if isinstance(targets, dict) else []):
            for e in relationship_entries(entries):
                out.append((src, str(dst), e.name, e.role))
    return out


def role_slots(schema: dict, occasion_class: str) -> dict[str, list[tuple[str, str]]]:
    """For each role, the (other class, relationship name) pairs declared with that role between
    `occasion_class` and another class, declared on either side."""
    slots: dict[str, list[tuple[str, str]]] = {r: [] for r in ROLES}
    for src, dst, name, role in _pairs(schema):
        if role and occasion_class in (src, dst):
            other = dst if src == occasion_class else src
            if (other, name) not in slots[role]:
                slots[role].append((other, name))
    return slots


def _describe(schema: dict, cls: str) -> str:
    decl = _types(schema).get(cls) or {}
    description = str(decl.get("description") or "").strip()
    line = f"  {cls}: {description}" if description else f"  {cls}"
    types = class_types(decl)
    return line + (f"  types: {', '.join(types)}" if types else "")


def call1(text: str, schema: dict, candidates) -> str:
    names = _by_kind(schema, "name")
    categories = _by_kind(schema, "category")
    occasions = _by_kind(schema, "occasion")
    has_narrator = any(c.narrator for c in candidates)
    rows = []
    for c in candidates:
        bits = [f"C{c.number} {c.entity_class}{'/' + c.type if getattr(c, 'type', '') else ''} {c.name}"]
        if c.aliases:
            bits.append("also: " + " | ".join(c.aliases))
        if c.narrator:
            bits.append('[NARRATOR: the writer; "I", "me", "my" refer to this entity]')
        rows.append("  " + "  ".join(bits))
    role_lines = []
    for occ in occasions:
        for role, pairs in role_slots(schema, occ).items():
            if pairs:
                role_lines.append(f"  {occ} {role}: " + "; ".join(f"{other} via {name}" for other, name in pairs))
    sections = [
        "You link mentions in a text to a fixed list of known entities"
        + (", record the occasions the text describes" if occasions else "")
        + (", and label the states it expresses" if categories else "")
        + ". Do not invent names for known entities.",
    ]
    if names:
        sections.append("NAMED CLASSES (mentions of these):\n" + "\n".join(_describe(schema, c) for c in names))
    sections.append("KNOWN ENTITIES (link to these by id):\n" + ("\n".join(rows) or "  (none)"))
    if categories:
        sections.append("LABEL CLASSES (pick a label from the class's list):\n"
                        + "\n".join(_describe(schema, c) for c in categories))
    if occasions:
        sections.append("OCCASION CLASSES (things that happened, or are planned):\n"
                        + "\n".join(_describe(schema, c) for c in occasions))
        if role_lines:
            sections.append("OCCASION ROLES (role: other class via relationship name):\n" + "\n".join(role_lines))
    sections.append(f"TEXT:\n<<<\n{text}\n>>>")
    sections.append(
        "Rules:\n"
        "- A mention is a span copied exactly from TEXT. Link it to a known entity id (C<n>) when it refers to "
        "one: by name, alias, nickname" + (", or \"I/me/my\" for the narrator" if has_narrator else "") + ".\n"
        "- A named thing of a named class that is not in the list is \"proposed\", with its name as written "
        "and its class. Never propose a pronoun, a generic noun or a file name.\n"
        "- A person described but not named (\"a man in a grey suit\") is \"described\", and only as the who "
        "of an occasion.\n"
        "- One entry per distinct entity (its first mention).\n"
        + ("- A label is a state the text expresses, only for a LABEL CLASS; a type of an occasion class "
           "goes on an occasion. Give the class, a value from its list and the mention it belongs to (who "
           "felt it) when the text says.\n" if categories else "")
        + ("- An occasion: what (a short name of what happened, never only its type), type (from its class's "
           "list), when (the date phrase as written, or omit; also your own ISO date for it as when_iso if you "
           "can tell), and its roles who/where/about/why, each a list of {\"ref\": mention or occasion id, "
           "\"rel\": the relationship name for that role}. "
           + ("A first-person occasion's who includes the narrator. " if has_narrator else "")
           + "Something planned for later is an occasion with a future when or none.\n" if occasions else "")
        + "- context: the sentence of TEXT it comes from, copied exactly. derivation: \"stated\" when TEXT "
        "says it, \"inferred\" when you conclude it.\n"
    )
    template = (
        '{"mentions": [{"m": 1, "span": "<exact>", "link": "C1"}, '
        '{"m": 2, "span": "<exact>", "proposed": {"name": "<as written>", "class": "<CLASS>"}}, '
        '{"m": 3, "span": "<exact>", "described": {"class": "<CLASS>"}}]'
    )
    if categories:
        template += ',\n "labels": [{"class": "<CLASS>", "value": "<from its list>", "of": 1, "span": "<exact or omit>"}]'
    if occasions:
        template += (
            ',\n "occasions": [{"o": 1, "class": "<CLASS>", "what": "<short name>", "type": "<from list>", '
            '"when": "<as written>", "when_iso": "<YYYY-MM-DD or omit>", '
            '"who": [{"ref": "m1", "rel": "<REL>"}], "where": [], "about": [], "why": [], '
            '"context": "<sentence>", "derivation": "stated"}]'
        )
    sections.append("Return JSON only:\n" + template + "}")
    return "\n\n".join(sections)


def call2(text: str, schema: dict, entities: list[dict]) -> str:
    rows = []
    for e in entities:
        t = f" ({e['type']})" if e.get("type") else ""
        rows.append(f"  {e['id']} {e['entity_class']} {e['name']}{t}")
    pairs = {}
    for src, dst, name, _role in _pairs(schema):
        pairs.setdefault((src, dst), []).append(name)
    pair_lines = [f"  {a} -> {b}: {', '.join(names)}" for (a, b), names in pairs.items()]
    return "\n\n".join([
        "You record the relationships a text states or clearly implies between the entities and "
        "occasions already found in it.",
        "ENTITIES AND OCCASIONS (by id):\n" + ("\n".join(rows) or "  (none)"),
        "RELATIONSHIP NAMES (source class -> target class: names; use only these, in this direction):\n"
        + ("\n".join(pair_lines) or "  (none)"),
        f"TEXT:\n<<<\n{text}\n>>>",
        "Rules:\n"
        "- Cover every pair the text relates, entity by entity; a pair may have several relationships.\n"
        "- Give at least one relationship for each entity where the text gives one.\n"
        "- Occasions may relate to each other.\n"
        "- context: the sentence of TEXT it comes from, copied exactly. derivation: \"stated\" when TEXT "
        "says it, \"inferred\" when you conclude it.",
        'Return JSON only:\n{"relationships": [{"source": "m1", "target": "o1", "name": "<NAME>", '
        '"derivation": "stated", "context": "<sentence>"}]}',
    ])


def document_call(described: list[dict], ambiguous: list[dict], named: list[tuple[str, str]],
                  context_block: str = "") -> str:
    """The narrowed document call (spec 2026-12-10 §6.7): who each described person is, when the
    document itself says, and which full name an ambiguous short name stands for. `named` is
    `(class, name)` pairs (N1..), `described` rows `{name, class, context}` (D1..), `ambiguous`
    rows `{name, class, options}` (A1..). The answer indices are these numbers."""
    named_lines = [f"  N{i} {cls} {name}" for i, (cls, name) in enumerate(named, start=1)]
    described_lines = [
        f"  D{i} {d['class']} \"{d['name']}\"" + (f"  from: {d['context']}" if d.get("context") else "")
        for i, d in enumerate(described, start=1)]
    ambiguous_lines = [
        f"  A{i} {a['class']} \"{a['name']}\"  could be: " + " | ".join(a["options"])
        for i, a in enumerate(ambiguous, start=1)]
    sections = []
    if context_block:
        sections.append(context_block)
    sections.append(
        "DOCUMENT NAMES. You settle, from what the whole document says, who people are that one chunk "
        "described without a name and which full name a short name stands for. Never guess.")
    sections.append("NAMED IN THIS DOCUMENT:\n" + ("\n".join(named_lines) or "  (none)"))
    if described_lines:
        sections.append("DESCRIBED (not named where they appear):\n" + "\n".join(described_lines))
    if ambiguous_lines:
        sections.append("AMBIGUOUS SHORT NAMES:\n" + "\n".join(ambiguous_lines))
    sections.append(
        "Rules:\n"
        "- For each D, answer the N it is when the document itself says so, else null.\n"
        "- For each A, answer the N of the option it stands for when the document itself says so, "
        "else null.\n"
        "- Answer null unless the document itself says who it is. Never a name outside the list.")
    sections.append(
        'Return JSON only:\n{"described": [{"d": 1, "is": "N3"}], "ambiguous": [{"a": 1, "is": "N2"}]}\n'
        'Use null for "is" when the document does not say.')
    return "\n\n".join(sections)

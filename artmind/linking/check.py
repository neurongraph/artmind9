"""Code checks on the linking and relationships answers (spec 2026-12-10 §6.8): nothing the
model says reaches staging unchecked, and every rejection is counted with its reason."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from artmind.linking.dates import relative_words, resolve
from artmind.schema_validate import (
    class_identity, class_types, relationship_entries, relationship_role, type_key,
)
from artmind.vocabulary.forms import PRONOUNS, is_filename_form, normalise, occurs
from artmind.vocabulary.model import classes

FIRST_PERSON = frozenset({"i", "me", "my", "mine", "myself"})
DERIVATIONS = ("stated", "inferred", "interpreted")


@dataclass
class Drops:
    counts: Counter = field(default_factory=Counter)
    items: list[dict] = field(default_factory=list)

    def add(self, reason: str, **detail) -> None:
        self.counts[reason] += 1
        self.items.append({"reason": reason, **{k: v for k, v in detail.items() if v not in (None, "")}})

    def extend(self, other: "Drops") -> None:
        self.counts.update(other.counts)
        self.items.extend(other.items)

    def to_json(self) -> dict:
        return {"counts": dict(self.counts), "items": list(self.items)}

    @classmethod
    def from_json(cls, raw) -> "Drops":
        raw = raw if isinstance(raw, dict) else {}
        return cls(Counter(raw.get("counts") or {}), list(raw.get("items") or []))


def sentence(text: str, span: str) -> str:
    """The sentence (or line) of `text` holding `span`, at most 400 characters; `span` itself
    when it is not found."""
    i = text.casefold().find(str(span).casefold())
    if i < 0:
        return str(span)
    start = max(text.rfind(".", 0, i), text.rfind("\n", 0, i)) + 1
    ends = [j for j in (text.find(".", i + len(span)), text.find("\n", i)) if j >= 0]
    end = min(ends) + 1 if ends else len(text)
    return text[start:end].strip()[:400]


def declared_direction(schema: dict, class_a: str, class_b: str, name: str) -> tuple[str, str] | None:
    """(source class, target class) as the schema declares relationship `name` between the two
    classes, either way round; None when undeclared."""
    types = schema.get("entity_types") if isinstance(schema, dict) else {}
    wanted = re.sub(r"[^A-Za-z0-9_]", "_", str(name)).upper()
    for src, dst in ((class_a, class_b), (class_b, class_a)):
        decl = (types or {}).get(src)
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        if isinstance(targets, dict) and any(e.name == wanted for e in relationship_entries(targets.get(dst))):
            return src, dst
    return None


def _derivation(item: dict, text_n: str, interpreted: bool, drops: Drops, what: str) -> str:
    said = item.get("derivation")
    value = said if said in ("stated", "inferred") else "inferred"
    if value == "stated":
        quote = normalise(item.get("context") or "")
        if not quote or quote not in text_n:
            drops.add("downgraded", item=what)
            value = "inferred"
    if value == "stated" and interpreted:
        value = "interpreted"
    return value


def _edge(src: dict, dst: dict, name: str, role: str | None, derivation: str, context: str) -> dict:
    return {"source_id": src["id"], "source_name": src["name"], "target_id": dst["id"],
            "target_name": dst["name"], "rel_type": name, "role": role, "_derivation": derivation,
            "context": context}


def check_links(answers: list, chunk_text: str, schema: dict, candidates, *, anchor: str | None,
                stems=(), interpreted: bool = False) -> tuple[list[dict], list[dict], Drops]:
    """`(entities, role_edges, drops)` from the linking answers of one chunk."""
    drops = Drops()
    text_n = normalise(chunk_text)
    name_classes = set(classes(schema))
    by_number = {c.number: c for c in candidates}
    words = relative_words(schema)
    entities: list[dict] = []
    edges: list[dict] = []
    multi = len(answers) > 1
    for a_no, answer in enumerate(answers, start=1):
        if not isinstance(answer, dict):
            drops.add("malformed", item="answer")
            continue
        prefix = f"a{a_no}_" if multi else ""
        mentions: dict[str, dict] = {}
        described: dict[str, dict] = {}
        for raw in _list(answer.get("mentions"), drops):
            ent = _mention(raw, chunk_text, text_n, by_number, name_classes, stems, drops)
            if ent is None:
                continue
            ent["id"] = f"{prefix}m{raw.get('m')}"
            (described if ent.get("_described") else mentions)[str(raw.get("m"))] = ent
        for raw in _list(answer.get("labels"), drops):
            ent = _label(raw, schema, chunk_text, drops)
            if ent is not None:
                ent["id"] = f"{prefix}l{len(entities) + 1}"
                entities.append(ent)
        occasions: dict[str, dict] = {}
        pending_roles = []
        for raw in _list(answer.get("occasions"), drops):
            occ = _occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops)
            if occ is None:
                continue
            occ["id"] = f"{prefix}o{raw.get('o')}"
            occasions[str(raw.get("o"))] = occ
            pending_roles.append((raw, occ))
        used_described: set[str] = set()
        for raw, occ in pending_roles:
            for role in ("who", "where", "about", "why"):
                for ref in _list(raw.get(role), drops):
                    edge = _role_edge(ref, role, occ, mentions, described, occasions, schema, drops)
                    if edge is not None:
                        edges.append(edge)
                        if role == "who" and str(ref.get("ref", "")).lstrip("m") in described:
                            used_described.add(str(ref.get("ref", "")).lstrip("m"))
        for key, ent in described.items():
            if key in used_described:
                entities.append(ent)
            else:
                drops.add("described_not_who", item=ent["name"])
        entities.extend(mentions.values())
        entities.extend(occasions.values())
    return entities, edges, drops


def _list(value, drops: Drops) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        drops.add("malformed", item=type(value).__name__)
        return []
    out = []
    for v in value:
        if isinstance(v, dict):
            out.append(v)
        else:
            drops.add("malformed", item=type(v).__name__)
    return out


def _mention(raw, chunk_text, text_n, by_number, name_classes, stems, drops) -> dict | None:
    span = str(raw.get("span") or "").strip()
    sn = normalise(span)
    if not sn or not occurs(sn, text_n):
        drops.add("span_missing", item=span)
        return None
    context = [sentence(chunk_text, span)]
    link = str(raw.get("link") or "").strip()
    if link:
        m = re.fullmatch(r"C(\d+)", link)
        cand = by_number.get(int(m.group(1))) if m else None
        if cand is None or not (sn in cand.forms or (cand.narrator and sn in FIRST_PERSON)):
            drops.add("bad_link", item=span)
            return None
        return {"name": cand.name, "entity_class": cand.entity_class, "type": "", "context": context,
                "aliases": [span] if sn != normalise(cand.name) and sn not in FIRST_PERSON else [],
                "_vocabulary_id": cand.entry_id}
    for key, extra in (("proposed", {}), ("described", {"_described": True})):
        spec = raw.get(key)
        if isinstance(spec, dict):
            cls = str(spec.get("class") or "").upper()
            name = str(spec.get("name") or span).strip() if key == "proposed" else span
            bad = (cls not in name_classes or sn in PRONOUNS or sn in FIRST_PERSON
                   or (key == "proposed" and (is_filename_form(name, stems) or not occurs(normalise(name), text_n))))
            if bad:
                drops.add("not_admitted", item=name)
                return None
            return {"name": name, "entity_class": cls, "type": "", "context": context, "aliases": [],
                    "_scope": "document", **extra}
    drops.add("malformed", item=span)
    return None


def _label(raw, schema, chunk_text, drops) -> dict | None:
    cls = str(raw.get("class") or "").upper()
    decl = (schema.get("entity_types") or {}).get(cls)
    if class_identity(schema, cls) != "category" or not isinstance(decl, dict):
        drops.add("bad_class", item=cls)
        return None
    wanted = type_key(raw.get("value") or "")
    match = next((v for v in class_types(decl) if type_key(v) == wanted), None)
    if match is None:
        drops.add("undeclared_label", item=str(raw.get("value")))
        return None
    span = str(raw.get("span") or "")
    return {"name": match, "entity_class": cls, "type": "",
            "context": [sentence(chunk_text, span)] if span else [], "aliases": [],
            "_label_of": raw.get("of")}


def _occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops) -> dict | None:
    cls = str(raw.get("class") or "").upper()
    decl = (schema.get("entity_types") or {}).get(cls)
    if class_identity(schema, cls) != "occasion" or not isinstance(decl, dict):
        drops.add("bad_class", item=cls)
        return None
    what = str(raw.get("what") or "").strip()
    if not what:
        drops.add("no_name", item=cls)
        return None
    declared = class_types(decl)
    typ = next((t for t in declared if type_key(t) == type_key(raw.get("type") or "")), "")
    if raw.get("type") and not typ:
        drops.add("undeclared_type", item=str(raw.get("type")))
    when = resolve(raw.get("when"), anchor, model_value=raw.get("when_iso"), words=words)
    context = str(raw.get("context") or "")
    return {"name": what, "entity_class": cls, "type": typ, "aliases": [],
            "context": [context] if context else [],
            "_derivation": _derivation(raw, text_n, interpreted, drops, what),
            "_when": when.to_json(), "_interpreted": interpreted}


def _role_edge(ref, role, occ, mentions, described, occasions, schema, drops) -> dict | None:
    key = str(ref.get("ref") or "")
    other = None
    if key.startswith("o"):
        other = occasions.get(key[1:]) if role in ("about", "why") else None
    else:
        k = key.lstrip("m")
        other = mentions.get(k) or (described.get(k) if role == "who" else None)
    if other is None:
        drops.add("unlinked_endpoint", item=key)
        return None
    name = str(ref.get("rel") or "")
    direction = declared_direction(schema, other["entity_class"], occ["entity_class"], name)
    declared_role = relationship_role(schema, other["entity_class"], occ["entity_class"], name)
    if direction is None or declared_role != role:
        drops.add("undeclared_relationship", item=f"{other['entity_class']}-{name}-{occ['entity_class']}")
        return None
    rel = re.sub(r"[^A-Za-z0-9_]", "_", name).upper()
    if other["entity_class"] == occ["entity_class"]:
        src, dst = occ, other  # occasion -> occasion: the occasion holding the slot is the source
    else:
        src, dst = (other, occ) if direction[0] == other["entity_class"] else (occ, other)
    derivation = occ["_derivation"]
    return _edge(src, dst, rel, role, derivation, occ["context"][0] if occ["context"] else "")


def check_relationships(answers: list, chunk_text: str, schema: dict, entities: list[dict], *,
                        interpreted: bool = False) -> tuple[list[dict], Drops]:
    """`(relationships, drops)` from the relationships answers of one chunk. An id resolves to
    an entity of this chunk as given, or with any answer prefix (`a1_m1` for `m1`)."""
    drops = Drops()
    text_n = normalise(chunk_text)
    by_id: dict[str, dict] = {}
    for e in entities:
        by_id.setdefault(e["id"], e)
        bare = re.sub(r"^a\d+_", "", e["id"])
        by_id.setdefault(bare, e)
    rels: list[dict] = []
    seen: set[tuple] = set()
    for answer in answers:
        if not isinstance(answer, dict):
            drops.add("malformed", item="answer")
            continue
        for raw in _list(answer.get("relationships"), drops):
            a, b = by_id.get(str(raw.get("source") or "")), by_id.get(str(raw.get("target") or ""))
            if a is None or b is None:
                drops.add("unlinked_endpoint", item=f"{raw.get('source')}->{raw.get('target')}")
                continue
            if a["id"] == b["id"]:
                drops.add("self_loop", item=a["name"])
                continue
            name = str(raw.get("name") or "")
            direction = declared_direction(schema, a["entity_class"], b["entity_class"], name)
            if direction is None:
                drops.add("undeclared_relationship", item=f"{a['entity_class']}-{name}-{b['entity_class']}")
                continue
            if a["entity_class"] != b["entity_class"] and direction[0] != a["entity_class"]:
                a, b = b, a
            rel = re.sub(r"[^A-Za-z0-9_]", "_", name).upper()
            key = (a["id"], rel, b["id"])
            if key in seen:
                continue
            seen.add(key)
            role = relationship_role(schema, a["entity_class"], b["entity_class"], rel)
            derivation = _derivation(raw, text_n, interpreted, drops, f"{a['name']} {rel} {b['name']}")
            rels.append(_edge(a, b, rel, role, derivation, str(raw.get("context") or "")))
    return rels, drops

"""Code checks on the linking and relationships answers (spec 2026-12-10 §6.8): nothing the
model says reaches staging unchecked, and every rejection is counted with its reason."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from artmind.linking.dates import relative_words, resolve
from artmind.linking.prompts import role_slots
from artmind.schema_validate import (
    class_identity, class_types, relationship_entries, relationship_role, type_key,
)
from artmind.vocabulary.forms import PRONOUNS, is_filename_form, normalise, occurs
from artmind.vocabulary.model import classes

FIRST_PERSON = frozenset({"i", "me", "my", "mine", "myself"})
DERIVATIONS = ("stated", "inferred", "interpreted")
#: A "stated" claim must quote at least this many words of the chunk.
MIN_QUOTE_WORDS = 4
#: Words that end in a full stop without ending the sentence.
ABBREVIATIONS = frozenset({"dr", "mr", "mrs", "ms", "prof", "st", "mt", "jr", "sr", "vs",
                           "eg", "ie", "fig", "approx"})
_STOP = re.compile(r"[.!?]+(?=\s+[A-Z]|\s*$)|\n")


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
    span = str(span)
    found = re.search(rf"(?<!\w){re.escape(span)}(?!\w)", text, re.IGNORECASE) if span.strip() else None
    if found is None:
        return span
    i, j = found.span()
    starts, ends = [0], [len(text)]
    for m in _STOP.finditer(text):
        if m.group() == "\n":
            starts.append(m.end())
            ends.append(m.start())
            continue
        word = re.search(r"(\w+)$", text[:m.start()])
        if m.group()[0] == "." and word and (word.group(1).casefold() in ABBREVIATIONS
                                             or (len(word.group(1)) == 1 and word.group(1).isupper())):
            continue
        starts.append(m.end())
        ends.append(m.end())
    start = max(s for s in starts if s <= i)
    end = min(e for e in ends if e >= j)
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


def _derivation(item: dict, chunk_text: str, text_n: str, interpreted: bool, drops: Drops, what: str) -> str:
    said = item.get("derivation")
    value = said if said in ("stated", "inferred") else "inferred"
    if value == "stated":
        quote = normalise(item.get("context") or "")
        whole = bool(quote) and normalise(sentence(chunk_text, item.get("context") or "")) == quote
        short_ok = len(quote.split()) >= MIN_QUOTE_WORDS or whole
        if not quote or not short_ok or not occurs(quote, text_n):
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
            key = _key(raw.get("m"), "m")
            if not key:
                drops.add("no_id", item=ent["name"])
            elif key in described or key in mentions:
                drops.add("duplicate_id", item=ent["name"])
            else:
                ent["id"] = f"{prefix}m{key}"
                (described if ent.get("_described") else mentions)[key] = ent
        converted = 0
        for raw in _list(answer.get("labels"), drops):
            occ = _label_as_occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops)
            if occ is not None:
                converted += 1
                occ["id"] = f"{prefix}lo{converted}"  # never an `o<key>` id, so no answer reference reaches it
                entities.append(occ)
                k = _key(raw.get("of"), "m") if raw.get("of") not in (None, "") else ""
                owner = mentions.get(k)
                if owner is not None:
                    about = [(o, n) for o, n in role_slots(schema, occ["entity_class"])["about"]
                             if o == owner["entity_class"]]
                    if len(about) == 1:
                        edge = _role_edge({"ref": k, "rel": about[0][1]}, "about", occ, mentions, {}, {},
                                          schema, drops)
                        if edge is not None:
                            edges.append(edge)
                continue
            ent = _label(raw, schema, chunk_text, drops)
            if ent is None:
                continue
            if raw.get("of") not in (None, ""):
                k = _key(raw.get("of"), "m")
                target = mentions.get(k) or described.get(k)
                if target is None:
                    drops.add("unlinked_endpoint", item=f"of {raw.get('of')}")
                else:
                    ent["_label_of"] = target["id"]
            ent["id"] = f"{prefix}l{len(entities) + 1}"
            entities.append(ent)
            if ent.get("_label_of"):
                edge = _label_edge(target, ent, raw, schema, text_n, drops)
                if edge is not None:
                    edges.append(edge)
        occasions: dict[str, dict] = {}
        pending_roles = []
        for raw in _list(answer.get("occasions"), drops):
            occ = _occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops)
            if occ is None:
                continue
            key = _key(raw.get("o"), "o")
            if not key:
                drops.add("no_id", item=occ["name"])
                continue
            if key in occasions:
                drops.add("duplicate_id", item=occ["name"])
                continue
            occ["id"] = f"{prefix}o{key}"
            occasions[key] = occ
            pending_roles.append((raw, occ))
        described_ids = {e["id"] for e in described.values()}
        used_described: set[str] = set()
        seen_edges: set[tuple] = set()
        for raw, occ in pending_roles:
            for role in ("who", "where", "about", "why"):
                for ref in _list(raw.get(role), drops):
                    edge = _role_edge(ref, role, occ, mentions, described, occasions, schema, drops)
                    if edge is not None:
                        triple = (edge["source_id"], edge["rel_type"], edge["target_id"])
                        if triple in seen_edges:
                            continue
                        seen_edges.add(triple)
                        edges.append(edge)
                        if role == "who":
                            used_described.update({edge["source_id"], edge["target_id"]} & described_ids)
        for ent in described.values():
            if ent["id"] in used_described:
                entities.append(ent)
            else:
                drops.add("described_not_who", item=ent["name"])
        entities.extend(mentions.values())
        entities.extend(occasions.values())
    return entities, edges, drops


def _label_edge(owner: dict, label: dict, raw: dict, schema: dict, text_n: str, drops: Drops) -> dict | None:
    """The one relationship the schema declares between the label's class and its owner's
    (either side); none or several is a drop."""
    types = schema.get("entity_types") or {}
    found: dict[str, tuple[dict, dict, str | None]] = {}
    for src, dst in ((owner, label), (label, owner)):
        decl = types.get(src["entity_class"])
        targets = decl.get("relates_to") if isinstance(decl, dict) else None
        for entry in relationship_entries(targets.get(dst["entity_class"]) if isinstance(targets, dict) else None):
            found.setdefault(entry.name, (src, dst, entry.role))
    item = f"{owner['entity_class']}-{label['entity_class']}"
    if not found:
        drops.add("undeclared_relationship", item=item)
        return None
    if len(found) > 1:
        drops.add("ambiguous_relationship", item=item)
        return None
    (name, (src, dst, role)), = found.items()
    span = normalise(str(raw.get("span") or ""))
    derivation = "stated" if span and occurs(span, text_n) else "inferred"
    return _edge(src, dst, name, role, derivation, label["context"][0] if label["context"] else "")


def _key(value, prefix: str) -> str:
    """An answer's own id for a mention (`m`) or occasion (`o`), normalised: `"M1"`, `"m1"`,
    `1`, `"01"` are all `"1"`; "" when none was given."""
    s = "" if value is None else str(value).strip().lower()
    if s.startswith(prefix):
        s = s[len(prefix):].strip()
    return str(int(s)) if s.isdigit() else s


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

    def linked(cand) -> dict:
        return {"name": cand.name, "entity_class": cand.entity_class, "type": cand.type, "context": context,
                "aliases": [span] if sn != normalise(cand.name) and sn not in FIRST_PERSON else [],
                "_vocabulary_id": cand.entry_id}

    link = str(raw.get("link") or "").strip()
    if link:
        m = re.fullmatch(r"C(\d+)", link)
        cand = by_number.get(int(m.group(1))) if m else None
        if cand is None or not (sn in cand.forms or (cand.narrator and sn in FIRST_PERSON)):
            drops.add("bad_link", item=span)
            return None
        return linked(cand)
    for key, extra in (("proposed", {}), ("described", {"_described": True})):
        spec = raw.get(key)
        if isinstance(spec, dict):
            cls = str(spec.get("class") or "").upper()
            name = str(spec.get("name") or span).strip() if key == "proposed" else span
            if key == "proposed" and sn not in PRONOUNS and sn not in FIRST_PERSON:
                same = next((c for c in by_number.values()
                             if c.entity_class == cls and normalise(name) in c.forms), None)
                if same is not None:
                    return linked(same)
            bad = (cls not in name_classes or sn in PRONOUNS or sn in FIRST_PERSON
                   or (key == "proposed" and (is_filename_form(name, stems) or not occurs(normalise(name), text_n))))
            if bad:
                drops.add("not_admitted", item=name)
                return None
            return {"name": name, "entity_class": cls, "type": "", "context": context, "aliases": [],
                    "_scope": "document", **extra}
    drops.add("malformed", item=span)
    return None


def _label_as_occasion(raw, schema, chunk_text, text_n, anchor, words, interpreted, drops) -> dict | None:
    """A label whose class is an occasion class and whose value is one of its declared types is
    the occasion itself (the model put a type where a label goes): kept as an occasion with no
    date, and recorded as `label_as_occasion`. Any other value of such a class is left to `_label`
    (`bad_class`)."""
    cls = str(raw.get("class") or "").upper()
    decl = (schema.get("entity_types") or {}).get(cls)
    if class_identity(schema, cls) != "occasion" or not isinstance(decl, dict):
        return None
    wanted = type_key(raw.get("value") or "")
    typ = next((t for t in class_types(decl) if wanted and type_key(t) == wanted), None)
    if typ is None:
        return None
    span = str(raw.get("span") or "").strip()
    occ = _occasion({"class": cls, "what": span or typ, "type": typ,
                     "context": sentence(chunk_text, span) if span else "",
                     "derivation": "stated" if span else "inferred"},
                    schema, chunk_text, text_n, anchor, words, interpreted, drops)
    if occ is not None:
        drops.add("label_as_occasion", item=f"{cls}.{typ}")
    return occ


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
    # a category's label is its name and its type: insights' outcome block and `--type` read it
    return {"name": match, "entity_class": cls, "type": match,
            "context": [sentence(chunk_text, span)] if span else [], "aliases": []}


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
            "_derivation": _derivation(raw, chunk_text, text_n, interpreted, drops, what),
            "_when": when.to_json(), "_interpreted": interpreted}


def _role_edge(ref, role, occ, mentions, described, occasions, schema, drops) -> dict | None:
    raw_ref = ref.get("ref")
    key = "" if raw_ref is None else str(raw_ref).strip()
    other = None
    if key.lower().startswith("o"):
        other = occasions.get(_key(key, "o")) if role in ("about", "why") else None
    else:
        k = _key(key, "m")
        other = mentions.get(k) or (described.get(k) if role == "who" else None)
    if other is None:
        drops.add("unlinked_endpoint", item=key)
        return None
    if other is occ:
        drops.add("self_loop", item=occ["name"])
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
                        interpreted: bool = False, existing=None) -> tuple[list[dict], Drops]:
    """`(relationships, drops)` from the relationships answers of one chunk. An id resolves to
    an entity of this chunk as given, or with any answer prefix (`a1_m1` for `m1`). `existing`
    are edges already kept (the call-1 role edges): a relationship with the same
    (source id, rel, target id) is skipped, as is the reverse of a kept same-class pair."""
    drops = Drops()
    text_n = normalise(chunk_text)
    by_id: dict[str, dict] = {}
    for e in entities:
        by_id.setdefault(e["id"], e)
        bare = re.sub(r"^a\d+_", "", e["id"])
        by_id.setdefault(bare, e)
    rels: list[dict] = []
    seen: set[tuple] = {(e.get("source_id"), e.get("rel_type"), e.get("target_id")) for e in existing or []}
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
            if key in seen or (a["entity_class"] == b["entity_class"] and (b["id"], rel, a["id"]) in seen):
                continue
            seen.add(key)
            role = relationship_role(schema, a["entity_class"], b["entity_class"], rel)
            derivation = _derivation(raw, chunk_text, text_n, interpreted, drops, f"{a['name']} {rel} {b['name']}")
            rels.append(_edge(a, b, rel, role, derivation, str(raw.get("context") or "")))
    return rels, drops


def _n_index(value, size: int) -> int | None:
    """The 0-based position of an `N<k>` answer within a list of `size`, else None."""
    m = re.fullmatch(r"\s*N(\d+)\s*", str(value)) if value is not None else None
    if m and 1 <= int(m.group(1)) <= size:
        return int(m.group(1)) - 1
    return None


def check_document(answer, described: list[dict], ambiguous: list[dict],
                   named: list[tuple[str, str]]) -> tuple[dict[str, str], dict[str, str], Drops]:
    """`(reveals, folds, drops)` from the document call's answer (spec 2026-12-10 §6.7).
    `reveals` maps a described raw name to the named canonical name it is; `folds` maps an
    ambiguous raw name to the option chosen. A `null` answer is no answer, not a drop; an index
    outside the lists, an `is` outside the named list, another class, or (ambiguous) a name that
    is not among the options is dropped."""
    drops = Drops()
    reveals: dict[str, str] = {}
    folds: dict[str, str] = {}
    if not isinstance(answer, dict):
        drops.add("malformed", item="document answer")
        return reveals, folds, drops
    for key, rows, label in (("described", described, "d"), ("ambiguous", ambiguous, "a")):
        for raw in _list(answer.get(key), drops):
            if not isinstance(raw, dict):
                drops.add("malformed", item=key)
                continue
            number = raw.get(label)
            pos = int(number) - 1 if isinstance(number, int) and not isinstance(number, bool) else None
            if pos is None or not 0 <= pos < len(rows):
                drops.add("bad_link", item=f"{label} {number}")
                continue
            row = rows[pos]
            if raw.get("is") in (None, ""):
                continue
            n = _n_index(raw.get("is"), len(named))
            if n is None:
                drops.add("bad_link", item=str(raw.get("is")))
                continue
            cls, name = named[n]
            if cls != row["class"] or (key == "ambiguous" and name not in row["options"]):
                drops.add("bad_link", item=str(raw.get("is")))
                continue
            (reveals if key == "described" else folds)[row["name"]] = name
    return reveals, folds, drops

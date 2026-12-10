"""EXPERIMENT ONLY (kg-extraction study, notes 05-07). Not for merge.

Closed-task chunk extraction: one LLM call per chunk links mentions to a fixed vocabulary
(or NEW), states facts with declared predicates, tags happenings with a type from the
schema's list and label classes (EMOTION) from a label list. Validated in code. Returns
entities and relationships in the shape the open steps return, so the rest of `extract_kg`
(ids, properties, observations, commit) is unchanged.

Switched on by ARTMIND_EXPERIMENT_CLOSED=<vocabulary json>, which also makes `extract_kg`
skip the graph vocabulary and `canonicalize_document`.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

from loguru import logger

FIRST = {"i", "me", "my", "mine", "myself"}
PRONOUNS = FIRST | {"we", "us", "our", "he", "him", "his", "she", "her", "hers", "they", "them", "their", "it", "its"}
CAP = 60


def enabled() -> str | None:
    return os.environ.get("ARTMIND_EXPERIMENT_CLOSED") or None


def norm(s) -> str:
    s = re.sub(r"[’']s\b", "", str(s or ""))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s&-]", " ", s)).strip().casefold()


@lru_cache(maxsize=2)
def _vocab(path: str) -> dict:
    v = json.loads(Path(path).read_text(encoding="utf-8"))
    kin = v.get("kin") or []
    v["kin_of"] = {w: set(g) for g in kin for w in g}
    v["entries"] = [p for p in v["entries"] if not _collective(p, v)]
    for p in v["entries"] + ([v["narrator"]] if v.get("narrator") else []):
        p["aliases"] = [a for a in p.get("aliases", []) if norm(a) not in {"", "n"}]  # "\N" = SQL null in seed rows
        p["forms"] = {f for f in (norm(x) for x in [p["name"], *p.get("aliases", [])]) if len(f) >= 3}
    # The author writes a person as first name + surname initial ("Jane Doe" = "Jane D").
    # Add that form where exactly one PERSON entry yields it.
    derived: dict = {}
    for p in v["entries"]:
        if p.get("cls") == "PERSON":
            for d in {_initial_form(x, v["kin_of"]) for x in [p["name"], *p["aliases"]]} - {None}:
                derived.setdefault(d, set()).add(id(p))
    for p in v["entries"]:
        if p.get("cls") == "PERSON":
            for d in {_initial_form(x, v["kin_of"]) for x in [p["name"], *p["aliases"]]} - {None}:
                if derived[d] == {id(p)} and not any(d in q["forms"] for q in v["entries"] if q is not p):
                    p["forms"].add(d)
    return v


NOT_FIRST = {"my", "our", "the", "a", "dr", "mr", "mrs", "ms", "prof", "sir", "shri", "smt"}


def _initial_form(raw: str, kin: dict) -> str | None:
    """'Jane Doe' -> 'jane d'. Both words written capitalised, the first not a title or
    determiner, the last not a kin word and not already an initial; else None."""
    w = re.sub(r"[^\w\s]", " ", str(raw)).split()
    if len(w) < 2 or not all(x[:1].isupper() for x in w):
        return None
    first, last = w[0].casefold(), w[-1].casefold()
    if first in NOT_FIRST or last in kin or last in KIN_NOUNS or len(last) < 2 or not (first.isalpha() and last.isalpha()):
        return None
    return f"{first} {last[0]}"


# Words that name a group or a role, not a person. A PERSON entry made only of these (plus the
# narrator's name as a possessive) is a group the open pipeline invented ("<narrator>'s Child",
# aliases "Kids", "Children"); linking "my son" or "the kids" to it merges different people.
ROLE_WORDS = {"child", "children", "kid", "kids", "parent", "parents", "family", "families",
              "sibling", "siblings", "friends", "colleagues", "team", "relatives", "cousins", "in-laws", "inlaws"}


def _collective(p: dict, v: dict) -> bool:
    if p.get("cls") != "PERSON":
        return False
    narrator = norm((v.get("narrator") or {}).get("name"))
    words = [w for w in norm(p.get("name")).split() if w != narrator]
    return bool(words) and all(w in ROLE_WORDS for w in words)


FILLER = {"my", "our", "the", "a", "his", "her", "their", "dear", "little", "elder", "younger", "older"}
# Kin nouns: a NEW span of only these is a role ("my son"); a vocabulary entry may still be named
# by one ("Mother"), so these are not used to drop entries.
KIN_NOUNS = {"son", "sons", "daughter", "daughters", "wife", "husband", "mother", "father", "mom", "mum",
             "dad", "brother", "brothers", "sister", "sisters", "uncle", "aunt", "cousin", "nephew", "niece",
             "grandmother", "grandfather", "grandma", "grandpa", "boss", "friend", "colleague", "neighbour",
             "neighbor", "doctor", "driver", "maid", "attendant", "baby", "boy", "girl", "boys", "girls"}


def _role_only(span: str, v: dict) -> bool:
    """A NEW PERSON span made only of kin, role and filler words ("my son", "the kids")."""
    words = norm(span).split()
    kin = set(v["kin_of"])
    return bool(words) and all(w in FILLER or w in ROLE_WORDS or w in KIN_NOUNS or w in kin for w in words)


def _candidates(text: str, v: dict, classes=None) -> list[dict]:
    """Known entities whose form occurs in the text. `classes`: only entries of the chunk
    schema's classes (a multi-schema vocabulary, e.g. banking, holds every domain's classes)."""
    t = " " + norm(text) + " "
    words = set(t.split())
    hit = []
    entries = [p for p in v["entries"] if classes is None or p.get("cls") in classes]
    for p in entries:
        if any(f" {f} " in t for f in p["forms"]):
            hit.append((0, -p.get("obs", 0), p))
    for w in words & set(v["kin_of"]):
        group = v["kin_of"][w]
        for p in entries:
            if any(norm(x) in group for x in [*p.get("rel", []), *p.get("aliases", []), p.get("type") or ""]):
                hit.append((1, -p.get("obs", 0), p))
    out, seen = [], set()
    if v.get("narrator"):
        out.append(v["narrator"])
        seen.add((v["narrator"]["cls"], norm(v["narrator"]["name"])))
    for _r, _o, p in sorted(hit, key=lambda x: (x[0], x[1])):
        k = (p["cls"], norm(p["name"]))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out[:CAP]


def _render(text: str, schema: dict, cands: list[dict], labels: dict) -> tuple[str, list, list, dict]:
    from artmind.prompt_builder import relationship_pairs
    from artmind.schema_validate import class_identity

    types = schema.get("entity_types") or {}
    link_cls = [c for c in types if class_identity(schema, c) == "name"]
    occ_cls = [c for c in types if class_identity(schema, c) == "occasion"]
    cat_lists = {c: labels.get(c, []) for c in types if class_identity(schema, c) == "category" and labels.get(c)}
    cl = "\n".join(f"  {c}: {(types[c].get('description') or '')[:110]}" for c in link_cls)
    # Each occasion class with its description: without it the model put every occasion in the
    # first class (pilot arm B: no PLAN, no STATE_CHANGE, few ACTIVITY).
    oc = "\n".join(
        f"  {c}: {' '.join(str(types[c].get('description') or '').split())[:260]}\n"
        f"    types = {', '.join(map(str, types[c].get('type_examples') or []))}"
        for c in occ_cls)
    cat = "\n".join(f"  {c}: {', '.join(v)}" for c, v in cat_lists.items())
    rows = []
    for i, p in enumerate(cands, 1):
        bits = [f"C{i} {p['cls']} {p['name']}"]
        if p.get("aliases"):
            bits.append("also: " + " | ".join(p["aliases"]))
        if p.get("type"):
            bits.append(f"type: {p['type']}")
        if p.get("rel"):
            bits.append(f"relation to narrator: {p['rel'][0]}")
        if p.get("src") == "narrator":
            bits.append('[NARRATOR: the writer; "I", "me", "my" refer to this person]')
        rows.append("  " + "  ".join(bits))
    # A declared relation may carry a property note ("participates_in (properties: {...})"):
    # the predicate is the name before it.
    pairs = [(a, b, [re.split(r"\s*\(", str(r))[0].strip() for r in rs]) for a, b, rs in relationship_pairs(types)]
    pr = "\n".join(f"  {a} -> {b}: {', '.join(r)}" for a, b, r in pairs)
    occ_out = ', "occasions": [{"class": "<CLASS>", "type": "<type>", "date": "<as written>", "who": [1], "where": 2}]' if occ_cls else ""
    lab_out = ', "labels": [{"class": "<CLASS>", "label": "<from its list>"}]' if cat_lists else ""
    prompt = f"""You link mentions in a text to a fixed list of known entities. Do not invent names.

ENTITY CLASSES (mentions of these only):
{cl}

KNOWN ENTITIES (link to these by id):
{chr(10).join(rows) or '  (none)'}

PREDICATES (subject class -> object class: allowed predicates; use only these):
{pr}

{('OCCASION CLASSES (happenings; give each a type from its list):' + chr(10) + oc) if occ_cls else ''}

{('LABEL CLASSES (states the text expresses or clearly implies; pick labels only from these lists, no span needed):' + chr(10) + cat) if cat_lists else ''}

TEXT:
<<<
{text}
>>>

Rules:
- A mention is a span copied exactly from TEXT that refers to a person, place, organisation or other entity of the classes above.
- Link a mention to a known entity id when it refers to it (name, alias, nickname, kinship word, or "I/me/my" for the narrator). Otherwise "NEW" with a class; a NEW mention must be a proper name or a specific named thing, not a pronoun or a generic noun.
- One entry per distinct entity per chunk (use the first mention).
- If a short name (e.g. a first name) fits more than one known entity, choose by context; if the text does not settle it, use "NEW".
- A fact links two mentions with one allowed predicate, only when the text states it.
{'- An occasion is one of the occasion classes above: pick the class whose description fits (something that happened, something intended for later, something that changed), then a type from that class list; date as written (or omit), participants and place as mention numbers. Something intended or planned is never a happening of the past.' if occ_cls else ''}

Return JSON only:
{{"mentions": [{{"m": 1, "text": "<exact span>", "link": "C3"}}, {{"m": 2, "text": "<exact span>", "link": "NEW", "class": "<CLASS>"}}],
 "facts": [{{"subj": 1, "pred": "<predicate>", "obj": 2}}]{occ_out}{lab_out}}}"""
    return prompt, pairs, occ_cls, cat_lists


def _sentence(text: str, span: str) -> str:
    i = text.casefold().find(span.casefold())
    if i < 0:
        return span
    start = max(text.rfind(".", 0, i), text.rfind("\n", 0, i)) + 1
    ends = [j for j in (text.find(".", i), text.find("\n", i)) if j >= 0]
    end = min(ends) + 1 if ends else len(text)
    return text[start:end].strip()[:400]


def extract(chunk_text: str, schema: dict, *, call) -> tuple[list[dict], list[dict], dict]:
    """(raw entities, raw relationships, stats) in the open steps' shape. `call(prompt) -> text`."""
    from artmind.extraction import parse_json_response
    from artmind.schema_validate import class_identity

    v = _vocab(enabled())
    types = schema.get("entity_types") or {}
    cands = _candidates(chunk_text, v, set(types))
    prompt, pairs, occ_cls, cat_lists = _render(chunk_text, schema, cands, v.get("labels") or {})
    raw = {}
    for _attempt in range(2):
        try:
            raw = parse_json_response(call(prompt)) or {}
            if isinstance(raw, dict):
                break
        except Exception as e:  # noqa: BLE001 - experiment: log and retry once
            logger.warning("closed task: call failed ({})", e)
        raw = {}
    if not isinstance(raw, dict) or not raw:
        raise RuntimeError("closed task: no parseable answer")
    allowed: dict = {}
    for a, b, rels in pairs:
        allowed.setdefault((a, b), []).extend(rels)
    text_n = " " + norm(chunk_text) + " "
    stats = {"weak_link": 0, "dropped": 0, "linked": 0, "new": 0, "role_new": 0}
    ents, by_m = [], {}
    for m in raw.get("mentions") or []:
        span = str(m.get("text") or "")
        sn = norm(span)
        if not sn or f" {sn} " not in text_n:
            stats["dropped"] += 1
            continue
        link = str(m.get("link") or "").strip()
        ent = None
        mm = re.fullmatch(r"C(\d+)", link)
        if mm and 1 <= int(mm.group(1)) <= len(cands):
            p = cands[int(mm.group(1)) - 1]
            ok = (sn in p["forms"] or any(sn in f or f in sn for f in p["forms"])
                  or (p.get("src") == "narrator" and sn in FIRST)
                  or (sn in v["kin_of"] and any(norm(x) in v["kin_of"][sn] for x in [*p.get("rel", []), *p.get("aliases", []), p.get("type") or ""])))
            if ok:
                ent = {"name": p["name"], "entity_class": p["cls"], "type": p.get("type") or "",
                       "aliases": [span] if norm(span) != norm(p["name"]) and sn not in PRONOUNS else []}
                stats["linked"] += 1
            else:
                stats["weak_link"] += 1
                cls = p["cls"]
        elif link.upper() == "NEW":
            cls = str(m.get("class") or "").upper()
        else:
            stats["dropped"] += 1
            continue
        if ent is None:
            if cls not in types or class_identity(schema, cls) != "name" or sn in PRONOUNS:
                stats["dropped"] += 1
                continue
            if cls == "PERSON" and _role_only(span, v):
                stats["role_new"] += 1  # "my son", "the kids": a role, not a person's name
                continue
            ent = {"name": span.strip(), "entity_class": cls, "type": "", "aliases": []}
            stats["new"] += 1
        ent["id"] = f"m{len(ents) + 1}"
        ent["context"] = [_sentence(chunk_text, span)]
        ents.append(ent)
        by_m[m.get("m")] = ent
    rels = []

    def rel(a, b, pred):
        rels.append({"source_id": a["id"], "source_name": a["name"], "target_id": b["id"],
                     "target_name": b["name"], "rel_type": pred})

    for f in raw.get("facts") or []:
        a, b = by_m.get(f.get("subj")), by_m.get(f.get("obj"))
        pred = str(f.get("pred") or "")
        if a and b and (pred in allowed.get((a["entity_class"], b["entity_class"]), [])
                        or pred in allowed.get((b["entity_class"], a["entity_class"]), [])):
            rel(a, b, pred)
        else:
            stats["dropped"] += 1
    for i, o in enumerate(raw.get("occasions") or [], 1):
        c = str(o.get("class") or "").upper()
        t = norm(o.get("type"))
        if c not in occ_cls or t not in {norm(x) for x in (types[c].get("type_examples") or [])}:
            stats["dropped"] += 1
            continue
        occ = {"id": f"o{i}", "name": t.replace(" ", "_"), "entity_class": c, "type": t,
               "context": [str(o.get("date") or "")] if o.get("date") else []}
        ents.append(occ)
        parts = [by_m.get(x) for x in (o.get("who") or []) if by_m.get(x)]
        where = by_m.get(o.get("where"))
        for p in parts + ([where] if where else []):
            preds = allowed.get((p["entity_class"], c)) or allowed.get((c, p["entity_class"])) or []
            if preds:
                rel(p, occ, preds[0]) if (p["entity_class"], c) in allowed else rel(occ, p, preds[0])
    for i, t in enumerate(raw.get("labels") or [], 1):
        c, lab = str(t.get("class") or "").upper(), str(t.get("label") or "")
        if norm(lab) in {norm(x) for x in cat_lists.get(c, [])}:
            match = next(x for x in cat_lists[c] if norm(x) == norm(lab))
            ents.append({"id": f"t{i}", "name": match, "entity_class": c, "type": "", "context": []})
        else:
            stats["dropped"] += 1
    stats["candidates"] = len(cands)
    return ents, rels, stats

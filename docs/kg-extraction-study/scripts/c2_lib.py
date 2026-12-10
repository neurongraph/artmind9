"""C2 experiment (note 17): prompts and code validation for one vs two linking calls. Throwaway."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import closed_task_copy as ct
from artmind.prompt_builder import relationship_pairs
from artmind.schema_validate import class_identity

ct.enabled = lambda: os.environ["C2_VOCAB"]  # noqa: E731  (closed_task reads the vocabulary path from here)
norm = ct.norm
STOP = set("the a an and or of to in on at for with by from is was were are be been this that it as into its their his her our my your i we they he she you not no but so if then than".split())


def vocab():
    return ct._vocab(os.environ["C2_VOCAB"])


def schema_info(schema: dict) -> dict:
    types = schema.get("entity_types") or {}
    pairs = [(a, b, [re.split(r"\s*\(", str(r))[0].strip() for r in rs]) for a, b, rs in relationship_pairs(types)]
    allowed: dict = {}
    for a, b, rs in pairs:
        allowed.setdefault((a, b), []).extend(rs)
    return {
        "types": types,
        "name_cls": [c for c in types if class_identity(schema, c) == "name"],
        "occ_cls": [c for c in types if class_identity(schema, c) == "occasion"],
        "cat_cls": [c for c in types if class_identity(schema, c) == "category"],
        "pairs": pairs,
        "allowed": allowed,
        "guidance": ((schema.get("guidance") or {}).get("relationships") or "").strip(),
        "subject": schema.get("subject") or (schema.get("description") or "")[:120],
    }


def declared(si, a_cls, b_cls, name):
    """'fwd' / 'rev' / None: is `name` declared for (a, b) or (b, a)."""
    if name in si["allowed"].get((a_cls, b_cls), []):
        return "fwd"
    if name in si["allowed"].get((b_cls, a_cls), []):
        return "rev"
    return None


# ── prompt blocks ────────────────────────────────────────────────────────────

def _blocks(si, cands, labels):
    t = si["types"]
    cl = "\n".join(f"  {c}: {' '.join(str(t[c].get('description') or '').split())[:160]}" for c in si["name_cls"])
    oc = "\n".join(
        f"  {c}: {' '.join(str(t[c].get('description') or '').split())[:260]}\n"
        f"    types = {', '.join(map(str, t[c].get('type_examples') or []))}" for c in si["occ_cls"])
    cat = "\n".join(f"  {c}: {', '.join(labels.get(c, []))}" for c in si["cat_cls"] if labels.get(c))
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
    pr = "\n".join(f"  {a} -> {b}: {', '.join(r)}" for a, b, r in si["pairs"])
    return cl, oc, cat, "\n".join(rows) or "  (none)", pr


MENTION_RULES = """Mentions:
- A mention is a span copied exactly from TEXT that refers to an entity of the ENTITY CLASSES.
- Link it to a known entity id (C<n>) when it refers to it (name, alias, nickname, kinship word, or "I/me/my" for the narrator). Otherwise "proposed" with a class and a name; a proposed mention must be a proper name or a specific named thing, not a pronoun or a generic noun.
- If a short name fits more than one known entity, choose by context; if the text does not settle it, use "proposed".
- One entry per distinct entity per chunk (the first span).{cat_rule}"""

OCC_RULES = """Occasions (something that happened, is planned, or changed; one of the OCCASION CLASSES):
- "class" by its description, "type" from that class's list, "what": a short name of what happened (never just the type), "when": the date phrase as written or null.
- "who", "where", "about", "why": lists of {{"ref": <mention number, or "o<n>" for another occasion (about/why only)>, "rel": <a relationship name listed for that pair>}}. Give who and where whenever the text gives them; a first-person occasion's who includes the narrator.
- "context": the sentence it comes from; "derivation": "stated" or "inferred".
- Something planned is never a past happening."""

COVERAGE = """Relationships (between mentions; occasions are covered by their who/where/about/why):
- Extract ALL meaningful relationships the text gives between the mentions: go through the mentions one by one and, for each, write every relationship it has with any other mention.
- Both directly stated relationships and those clearly implied by context: tag each "stated" or "inferred".
- MULTIPLE EDGES ALLOWED: if two mentions have several distinct relationships, write one entry per name.
- Use only a name listed for the pair; direction as listed (subject -> object).
- Check before answering: does each mention have AT LEAST one relationship where the text supports one?
- "context": the sentence it comes from."""


def linking_prompt(text, ctx, si, cands, labels, with_rels: bool) -> str:
    cl, oc, cat, rows, pr = _blocks(si, cands, labels)
    cat_rule = ('\n- A label mention names a state of a LABEL CLASS: {"m": n, "class": "<CLASS>", "label": "<from its list>", '
                '"text": "<span or null>"}; it can be an endpoint like any mention (who felt it).') if cat else ""
    out_occ = (', "occasions": [{"o": 1, "class": "<CLASS>", "type": "<type>", "what": "<short name>", "when": "<as written>", '
               '"who": [{"ref": 1, "rel": "<name>"}], "where": [{"ref": 2, "rel": "<name>"}], "about": [], "why": [], '
               '"context": "<sentence>", "derivation": "stated"}]') if si["occ_cls"] else ""
    out_rel = (', "relationships": [{"s": 1, "rel": "<name>", "o": 2, "derivation": "stated", "context": "<sentence>"}]'
               if with_rels else "")
    task = ("You link the mentions in one chunk of a document to a fixed list of known entities, record the occasions it "
            "describes" + (", and state every relationship the text gives between them." if with_rels else "."))
    parts = [task, "", "DOCUMENT CONTEXT:", ctx, "", "ENTITY CLASSES (mentions of these):", cl]
    if cat:
        parts += ["", "LABEL CLASSES (states the text expresses or clearly implies; labels only from these lists):", cat]
    if si["occ_cls"]:
        parts += ["", "OCCASION CLASSES:", oc]
    parts += ["", "KNOWN ENTITIES (link to these by id):", rows, "",
              "RELATIONSHIP NAMES (subject class -> object class: allowed names; use only these):", pr]
    if si["guidance"] and with_rels:
        parts += ["", "DOMAIN-SPECIFIC GUIDANCE (relationships):", si["guidance"]]
    parts += ["", "TEXT:", "<<<", text, ">>>", "", "Rules:", MENTION_RULES.format(cat_rule=cat_rule)]
    if si["occ_cls"]:
        parts += [OCC_RULES]
    if with_rels:
        parts += [COVERAGE]
    parts += ["", "Return JSON only:",
              '{"mentions": [{"m": 1, "text": "<exact span>", "link": "C3"}, {"m": 2, "text": "<exact span>", "link": "proposed", '
              '"class": "<CLASS>", "name": "<name>"}]' + out_occ + out_rel + "}"]
    return "\n".join(parts)


def relationships_prompt(text, ctx, si, entities) -> str:
    """Call 2 of variant 2: shaped like today's relationships prompt (meta.yaml), compact output + derivation."""
    pr = "\n".join(f"- {a} → {b}: {', '.join(r)}" for a, b, r in si["pairs"])
    ents = "\n".join(f"{e['id']} ({e['entity_class']}): {e['name']}" for e in entities)
    g = f"\nDOMAIN-SPECIFIC GUIDANCE:\n{si['guidance']}\n" if si["guidance"] else ""
    return f"""You are a Knowledge Graph extraction engine specialised in {si['subject']}.
Your job is to identify and extract all meaningful relationships between the listed entities in a document chunk.

COMMON rel_type VALUES, BY ENTITY PAIR (subject → object). rel_type must be one of the values named on the pair's line:
{pr}

EXTRACTION RULES:
1. EXPLICIT AND IMPLICIT: extract both directly stated relationships and those clearly implied by context; tag each "stated" or "inferred".
2. MULTIPLE EDGES ALLOWED: if two entities have multiple distinct relationships, create multiple edges.
3. DIRECTION MATTERS: subject → object as the pair is listed.
4. Only entities from the list below, by id.
{g}
Before responding, verify: does each entity have AT LEAST one relationship? rel_type values are from the list for that pair? Direction correct?

DOCUMENT CONTEXT:
{ctx}

__list_of_entities__
{ents}

__text__
{text}

Return only a JSON array, no preamble, no code fences:
[{{"source_id": "m1", "rel_type": "<from the list>", "target_id": "m2", "derivation": "stated", "context": "<sentence>"}}]"""


# ── validation (spec §6.8) ───────────────────────────────────────────────────

def _content_words(s):
    return {w for w in norm(s).split() if len(w) >= 4 and w not in STOP}


def derivation(d, context, text_n, drops):
    d = str(d or "stated").lower()
    d = d if d in ("stated", "inferred") else "stated"
    if d == "stated":
        cw = _content_words(context)
        if cw and sum(f" {w} " in text_n for w in cw) / len(cw) < 0.6:
            drops["downgraded"] += 1
            return "inferred"
    return d


def validate_linking(raw, text, si, cands, labels, drops):
    """-> entities [{id, name, entity_class, key, forms}] (mentions m<n>, occasions o<n>), occasion edges."""
    v = vocab()
    text_n = " " + norm(text) + " "
    ents, by_m = [], {}
    for m in raw.get("mentions") or []:
        if not isinstance(m, dict):
            drops["malformed"] += 1
            continue
        cls = str(m.get("class") or "").upper()
        if cls in si["cat_cls"]:
            lab = norm(m.get("label"))
            match = next((x for x in labels.get(cls, []) if norm(x) == lab), None)
            if not match:
                drops["bad_label"] += 1
                continue
            e = {"name": match, "entity_class": cls, "key": f"{cls}:{norm(match)}", "forms": {norm(match)}}
        else:
            span = str(m.get("text") or "")
            sn = norm(span)
            if not sn or f" {sn} " not in text_n:
                drops["span_missing"] += 1
                continue
            link = str(m.get("link") or "").strip()
            mm = re.fullmatch(r"C(\d+)", link)
            e = None
            if mm:
                if not 1 <= int(mm.group(1)) <= len(cands):
                    drops["bad_link"] += 1
                    continue
                p = cands[int(mm.group(1)) - 1]
                ok = (sn in p["forms"] or any(sn in f or f in sn for f in p["forms"])
                      or (p.get("src") == "narrator" and sn in ct.FIRST)
                      or (sn in v["kin_of"] and any(norm(x) in v["kin_of"][sn] for x in [*p.get("rel", []), *p.get("aliases", []), p.get("type") or ""])))
                if not ok:
                    drops["weak_link"] += 1  # closed task: falls back to proposed of the candidate's class
                    cls = p["cls"]
                else:
                    e = {"name": p["name"], "entity_class": p["cls"], "key": f"{p['cls']}:{norm(p['name'])}",
                         "forms": set(p["forms"]) | {norm(p["name"]), sn}}
            elif link.lower() in ("proposed", "new"):
                pass
            else:
                drops["bad_link"] += 1
                continue
            if e is None:
                if cls not in si["name_cls"]:
                    drops["bad_class"] += 1
                    continue
                if sn in ct.PRONOUNS or (cls == "PERSON" and ct._role_only(span, v)):
                    drops["not_admitted"] += 1
                    continue
                name = str(m.get("name") or span).strip()
                e = {"name": name, "entity_class": cls, "key": f"{cls}:{norm(name)}", "forms": {norm(name), sn}}
        if e["key"] in {x["key"] for x in ents}:
            by_m[m.get("m")] = next(x for x in ents if x["key"] == e["key"])
            continue
        e["id"] = f"m{len(ents) + 1}"
        ents.append(e)
        by_m[m.get("m")] = e
    occs, edges, pending = [], [], []
    for i, o in enumerate(raw.get("occasions") or [], 1):
        if not isinstance(o, dict):
            drops["malformed"] += 1
            continue
        c = str(o.get("class") or "").upper()
        if c not in si["occ_cls"]:
            drops["bad_occasion_class"] += 1
            continue
        tl = {norm(x) for x in (si["types"][c].get("type_examples") or [])}
        if norm(o.get("type")) not in tl:
            drops["undeclared_type"] += 1  # type cleared, occasion kept
        what = str(o.get("what") or o.get("type") or c)
        e = {"id": f"o{i}", "name": what, "entity_class": c, "key": f"{c}:{norm(what)}", "forms": {norm(what)},
             "occasion": True}
        occs.append(e)
        pending.append((e, o))
    by_o = {e["id"]: e for e in occs}
    for e, o in pending:
        for role in ("who", "where", "about", "why"):
            refs = o.get(role) or []
            if isinstance(refs, dict):
                refs = [refs]
            for r in refs if isinstance(refs, list) else []:
                if not isinstance(r, dict):
                    drops["malformed"] += 1
                    continue
                ref = r.get("ref")
                tgt = by_o.get(ref) if isinstance(ref, str) and ref.startswith("o") else by_m.get(ref if not isinstance(ref, str) else (int(ref) if ref.isdigit() else ref))
                if tgt is None or tgt is e:
                    drops["unlinked_endpoint"] += 1
                    continue
                name = str(r.get("rel") or "")
                d = declared(si, tgt["entity_class"], e["entity_class"], name)
                if not d:
                    drops["undeclared_relationship"] += 1
                    continue
                s, t = (tgt, e) if d == "fwd" else (e, tgt)
                edges.append({"s": s, "t": t, "rel": name, "role": role,
                              "derivation": derivation(o.get("derivation"), o.get("context") or "", text_n, drops)})
    return ents + occs, by_m, edges


def validate_rels(items, ents_by_id, text, si, drops, s_key="s", o_key="o", rel_key="rel"):
    text_n = " " + norm(text) + " "
    out = []
    for r in items or []:
        if not isinstance(r, dict):
            drops["malformed"] += 1
            continue
        a, b = ents_by_id(r.get(s_key)), ents_by_id(r.get(o_key))
        if a is None or b is None or a is b:
            drops["unlinked_endpoint"] += 1
            continue
        name = str(r.get(rel_key) or "")
        d = declared(si, a["entity_class"], b["entity_class"], name)
        if not d:
            drops["undeclared_relationship"] += 1
            continue
        s, t = (a, b) if d == "fwd" else (b, a)
        if d == "rev":
            drops["reversed_fixed"] += 1
        out.append({"s": s, "t": t, "rel": name, "role": None,
                    "derivation": derivation(r.get("derivation"), r.get("context") or "", text_n, drops)})
    return out


def dedupe(edges):
    seen, out = set(), []
    for e in edges:
        k = (e["s"]["key"], e["t"]["key"], e["rel"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out

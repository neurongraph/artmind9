"""Pure assembly of every mart table from graph reads and records (spec §7)."""
from __future__ import annotations

from datetime import date as _date

from artmind.mart import rules

PLACE_LEVELS = ("venue", "locality", "city", "region", "country")
PERSON_LEVELS = ("group", "relation", "side")


def _day(value) -> str | None:
    s = str(value or "")[:10]
    try:
        _date.fromisoformat(s)
        return s
    except ValueError:
        return None


def _time_row(day: str, periods: list[dict]) -> dict:
    d = _date.fromisoformat(day)
    iso = d.isocalendar()
    names = [p["name"] for p in periods if p["start"] <= day <= p["end"]]
    return {"date": day, "week": f"{iso[0]}-W{iso[1]:02d}", "month": day[:7], "quarter": f"{d.year}-Q{(d.month - 1) // 3 + 1}",
            "year": str(d.year), "period": names[0] if names else None}


def _schema_family(decl, cls, value) -> str | None:
    """The family the schema's `types:` map gives a class's type; with no class (a type row), the one family every
    declaring class agrees on."""
    from artmind.schema_validate import type_key

    fams = getattr(decl, "schema_families", None) or {}
    key = type_key(value) if value not in (None, "") else None
    if key is None:
        return None
    if cls is not None:
        return (fams.get(cls) or {}).get(key)
    found = {m[key] for m in fams.values() if key in m}
    return next(iter(found)) if len(found) == 1 else None


def assemble(decl, happenings, mentions, bridges, recs, periods, *, members, same_chunk=None) -> dict[str, list[dict]]:
    """`bridges`: edge rows (`graph.bridges`). With `from_properties` / `same_chunk` declared on a dimension, a fact's
    members also come from its properties and its chunks (`links.link_all`, spec 2026-11-19); the fact's one
    `place_key` is its first place by source order (edge, property, same chunk)."""
    from artmind.mart import links

    facts = [{"key": h["key"], "class": h.get("class"), "dim_props": h.get("dim_props") or {}} for h in happenings]
    linked = links.link_all(facts, list(bridges), same_chunk or {}, decl.person, decl.place, members)
    place_of: dict[str, str] = {}
    bridge_person, bridge_place = [], []
    for b in linked:
        role = str(b.get("role") or "").lower()
        if b["member_class"] == decl.person.entity_class:
            bridge_person.append({"entity_key": b["fact_key"], "person_key": b["member_key"], "role": role,
                                  "derivation": b.get("derivation") or "stated"})
        elif b["member_class"] == decl.place.entity_class:
            bridge_place.append({"entity_key": b["fact_key"], "place_key": b["member_key"], "role": role,
                                 "derivation": b.get("derivation") or "stated"})
            place_of.setdefault(b["fact_key"], b["member_key"])

    def place_levels(key):
        return (recs.get(("place", key)) or {}).get("levels") or {}

    def family(value, name=None, cls=None):
        by_name = decl.type.family_by_name(name) if name else None
        if by_name:
            return by_name
        rec = recs.get(("type", f"type:{str(value or '').lower()}"))
        found = (rec or {}).get("levels", {}).get("family") or decl.type.family_of(value)
        return found or _schema_family(decl, cls, value)

    place_types = {p["key"]: (p.get("props") or {}).get("place_type") for p in members.get(decl.place.entity_class, [])}

    def ha(pk):
        return rules.home_away(place_levels(pk), decl.home_city, place_types.get(pk), decl.away_place_types) if pk else None

    # a fact's participants: its own `participants` property (open mode), else the names of its `who` links
    member_names = {p["key"]: (p.get("props") or {}).get("name") for p in members.get(decl.person.entity_class, [])}
    who_of: dict[str, list[str]] = {}
    for b in bridge_person:
        name = member_names.get(b["person_key"])
        if name and b["role"] == "who" and name not in who_of.setdefault(b["entity_key"], []):
            who_of[b["entity_key"]].append(name)

    fact_happening = []
    for h in happenings:
        pk = place_of.get(h["key"])
        # an undated occasion (precision none) carries a default date, never its own: no date in the mart
        date = None if h.get("precision") == "none" else _day(h.get("date"))
        fact_happening.append({
            "entity_key": h["key"], "name": h.get("name"), "class": h.get("class"), "date": date,
            "type": h.get("type"), "type_family": family(h.get("type"), h.get("name"), h.get("class")), "place_key": pk,
            "home_away": ha(pk), "participants": [str(x) for x in (h.get("participants") or [])] or who_of.get(h["key"], []),
            "outcome": h.get("outcome"), "derivation": h.get("derivation") or "stated", "first_mention": _day(h.get("first")), "last_mention": _day(h.get("last")),
            "mention_count": len(h.get("obs") or []), "observation_ids": list(h.get("obs") or []),
            "chunk_ids": list(h.get("chunks") or []), "doc_ids": list(h.get("docs") or [])})
    fact_mention = []
    for m in mentions:
        pk = place_of.get(m["entity_key"])
        fact_mention.append({
            "observation_id": m["id"], "entity_key": m["entity_key"], "class": m.get("class"),
            "date": _day(m.get("date")), "type": m.get("type"), "type_family": family(m.get("type"), None, m.get("class")),
            "derivation": m.get("derivation") or "stated", "place_key": pk, "home_away": ha(pk),
            "doc_id": m.get("doc_id"), "chunk_id": m.get("chunk_id"), "sentence": m.get("sentence")})
    dim_person = [{"person_key": p["key"], "name": (p.get("props") or {}).get("name"),
                   "aliases": [str(a) for a in ((p.get("props") or {}).get("aliases") or [])],
                   **{lv: ((recs.get(("person", p["key"])) or {}).get("levels") or {}).get(lv) for lv in PERSON_LEVELS}}
                  for p in members.get(decl.person.entity_class, [])]
    dim_place = []
    for p in members.get(decl.place.entity_class, []):
        lv = place_levels(p["key"])
        dim_place.append({"place_key": p["key"], "name": (p.get("props") or {}).get("name"),
                          "place_type": place_types.get(p["key"]), **{k: lv.get(k) for k in PLACE_LEVELS},
                          "home_away": ha(p["key"])})
    days = sorted({r["date"] for r in fact_happening + fact_mention if r["date"]})
    dim_time = [_time_row(d, periods) for d in days]
    types = sorted({str(r["type"]) for r in fact_happening + fact_mention if r.get("type")})
    dim_type = [{"type": t, "family": family(t)} for t in types]
    return {"fact_happening": fact_happening, "fact_mention": fact_mention, "bridge_person": bridge_person,
            "bridge_place": bridge_place, "dim_person": dim_person, "dim_place": dim_place, "dim_time": dim_time,
            "dim_type": dim_type}

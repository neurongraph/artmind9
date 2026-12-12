"""Wholes by rule (spec §7): trips and life events over assembled facts. Pure."""
from __future__ import annotations

import hashlib
import re
from datetime import date


def _d(s):
    return date.fromisoformat(s)


def _wid(kind, key):
    return hashlib.sha256(f"{kind}|{key}".encode()).hexdigest()[:16]


def _people(tables, collectives: dict | None = None):
    """Fact -> person keys, from graph edges and from the fact's `participants` names
    matched against each person's name and aliases (names of 4+ characters)."""
    by_fact: dict[str, set] = {}
    for b in tables.get("bridge_person") or []:
        by_fact.setdefault(b["entity_key"], set()).add(b["person_key"])
    names: dict[str, set] = {}
    for p in tables.get("dim_person") or []:
        for n in [p.get("name"), *(p.get("aliases") or [])]:
            n = str(n or "").strip().lower()
            if len(n) >= 4:
                names.setdefault(n, set()).add(p["person_key"])
    groups: dict[str, set] = {}
    for phrase, members in (collectives or {}).items():
        keys = set()
        for m in members:
            k = names.get(str(m).strip().lower())
            if k and len(k) == 1:
                keys |= k
        if keys:
            groups[phrase.lower()] = keys
    for f in tables.get("fact_happening") or []:
        for who in f.get("participants") or []:
            w = str(who).strip().lower()
            keys = names.get(w)
            if keys and len(keys) == 1:  # an ambiguous name links nobody
                by_fact.setdefault(f["entity_key"], set()).update(keys)
            for phrase, gkeys in groups.items():
                if re.search(rf"\b{re.escape(phrase)}\b", w):
                    by_fact.setdefault(f["entity_key"], set()).update(gkeys)
    return by_fact


def _day_states(facts):
    """Per date: 'away' (away evidence, no home), 'home', 'mixed' (both: a travel day), or None."""
    seen: dict[str, set] = {}
    for f in facts:
        if f.get("date") and f.get("home_away") in ("home", "away"):
            seen.setdefault(f["date"], set()).add(f["home_away"])
    return {d: ("mixed" if len(s) == 2 else next(iter(s))) for d, s in seen.items()}


def _trips(w, tables, collectives=None):
    """Trips at day level (spec §7): a run of consecutive days that are away (or a travel day
    at either end), plus days between them with listed-family facts and no home evidence;
    at least one fully away day. Members are the run's listed-family and away facts."""
    facts = [f for f in tables["fact_happening"] if f.get("date")]
    state = _day_states(facts)
    fam_days = {f["date"] for f in facts if f.get("type_family") in w.families}
    candidate = sorted(d for d in set(state) | fam_days if state.get(d) in ("away", "mixed")
                       or (state.get(d) is None and d in fam_days))
    runs: list[list[str]] = []
    for d in candidate:
        if runs and (_d(d) - _d(runs[-1][-1])).days <= w.consecutive_days:
            runs[-1].append(d)
        else:
            runs.append([d])
    city_of = {p["place_key"]: p.get("city") for p in tables.get("dim_place") or []}
    people = _people(tables, collectives)
    selfish = {p["person_key"] for p in tables.get("dim_person") or [] if p.get("group") == "self"}
    by_day_people: dict[str, set] = {}
    by_day_city: dict[str, set] = {}
    for f in facts:
        by_day_people.setdefault(f["date"], set()).update(people.get(f["entity_key"], set()) - selfish)
        if city_of.get(f.get("place_key")):
            by_day_city.setdefault(f["date"], set()).add(city_of[f["place_key"]])
    split_runs = []
    for run in runs:  # consecutive days with different companions and different cities are different trips
        cur = [run[0]]
        for prev, d in zip(run, run[1:]):
            pa, pb = by_day_people.get(prev, set()), by_day_people.get(d, set())
            ca, cb = by_day_city.get(prev, set()), by_day_city.get(d, set())
            if pa and pb and not (pa & pb) and not (ca & cb):  # same known city keeps them together
                split_runs.append(cur)
                cur = [d]
            else:
                cur.append(d)
        split_runs.append(cur)
    groups = []
    for run in split_runs:
        while run and state.get(run[0]) is None:      # a trip starts and ends on known days
            run = run[1:]
        while run and state.get(run[-1]) is None:
            run = run[:-1]
        if not any(state.get(d) == "away" for d in run):
            continue
        edge = _edge_days(run, state, by_day_people, w.consecutive_days, fam_days)
        days = set(run) | edge
        members = sorted((f for f in facts if f["date"] in edge or (f["date"] in days and (
            f.get("type_family") in w.families or f.get("home_away") == "away"))), key=lambda f: f["date"])
        if members:
            groups.append(members)
    return groups


def _edge_days(run, state, by_day_people, gap, fam_days) -> set:
    """The day just before and just after a trip, when it has no home/away evidence, holds a
    happening of the trip's families (an outing) and shares a companion with the trip's first or
    last day: the drive out or back."""
    edge: set = set()
    for step, end in ((-1, run[0]), (1, run[-1])):  # one day each side: they do not chain
        nxt = next((d for d in sorted(by_day_people, reverse=step < 0)
                    if 0 < (_d(d) - _d(end)).days * step <= gap), None)
        if (nxt and state.get(nxt) is None and nxt in fam_days
                and by_day_people.get(nxt, set()) & by_day_people.get(end, set())):
            edge.add(nxt)
    return edge


def _life_events(w, tables):
    people = _people(tables)
    dims = {p["person_key"]: p for p in tables.get("dim_person") or []}
    out = []
    for pk, person in dims.items():
        name = str(person.get("name") or "").lower()
        mine = [f for f in tables["fact_happening"] if f.get("date") and f.get("type_family") in w.families and (
            ("edge" in w.match and pk in people.get(f["entity_key"], set()))
            or ("name" in w.match and name and name in str(f.get("name") or "").lower()))]
        mine.sort(key=lambda f: f["date"])
        group: list[dict] = []
        for f in mine:
            if group and (_d(f["date"]) - _d(group[-1]["date"])).days > (w.window_gap_days or 0):
                out.append((pk, group))
                group = []
            group.append(f)
        if group:
            out.append((pk, group))
    return out


def compute(decl, tables) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {"fact_whole": []}
    for kind, w in decl.wholes.items():
        collectives = getattr(getattr(decl, 'person', None), 'collectives', None)
        groups = [(None, g) for g in _trips(w, tables, collectives)] if w.anchor is None else _life_events(w, tables)
        people = _people(tables, collectives)
        selfish = {p["person_key"] for p in tables.get("dim_person") or [] if p.get("group") == "self"}
        place_name = {p["place_key"]: p.get("name") for p in tables.get("dim_place") or []}
        city_of = {p["place_key"]: p.get("city") for p in tables.get("dim_place") or []}
        places_of: dict[str, list[str]] = {}  # every place a fact links, edge first (spec 2026-11-19), not only its first
        for b in tables.get("bridge_place") or []:
            places_of.setdefault(b["entity_key"], [])
            if b["place_key"] not in places_of[b["entity_key"]]:
                places_of[b["entity_key"]].append(b["place_key"])

        def fact_places(f):
            return list(dict.fromkeys([*([f["place_key"]] if f.get("place_key") else []),
                                       *places_of.get(f["entity_key"], [])]))
        rows = []
        for anchor, g in groups:
            wid = _wid(kind, f"{anchor or ''}|{g[0]['entity_key']}")
            start, end = g[0]["date"], g[-1]["date"]
            rows.append({"whole_id": wid, "start": start, "end": end, "days": (_d(end) - _d(start)).days + 1,
                         "member_count": len(g), "anchor_key": anchor,
                         "derivation": "stated" if any(f.get("derivation", "stated") != "inferred" for f in g) else "inferred",
                         "participant_keys": sorted(set().union(*(people.get(f["entity_key"], set()) for f in g)) - selfish),
                         "place_keys": sorted({pk for f in g for pk in fact_places(f)}),
                         "part_names": list(dict.fromkeys(f["name"] for f in g if f.get("name"))),
                         "families": sorted({f["type_family"] for f in g if f.get("type_family")}),
                         "place_names": list(dict.fromkeys(place_name[pk] for f in g for pk in fact_places(f)
                                                           if place_name.get(pk))),
                         "cities": list(dict.fromkeys(city_of[pk] for f in g for pk in fact_places(f)
                                                      if city_of.get(pk)))})
            last_health = max((f["date"] for f in g if f.get("type_family") == "health"), default=None)
            for i, f in enumerate(g):
                if kind == "life_event" or w.anchor:
                    role = "aftermath" if last_health and f["date"] > last_health and f.get("type_family") != "health" else "during"
                else:
                    role = "start" if i == 0 else ("end" if i == len(g) - 1 else "during")
                result["fact_whole"].append({"kind": kind, "whole_id": wid, "entity_key": f["entity_key"], "role": role,
                                           "derivation": f.get("derivation") or "stated"})
        result[f"whole_{kind}"] = rows
    return result

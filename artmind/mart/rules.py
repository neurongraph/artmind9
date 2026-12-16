"""Pure deciders for dimension members (spec §6.2 steps 2-3). Each returns the level
values it can decide, or None when it cannot; no I/O, no LLM."""
from __future__ import annotations

import re

_LEVELS = ("group", "relation", "side")


def _full(d: dict) -> dict:
    return {k: d.get(k) for k in _LEVELS}


def decide_person(text, word_list: dict) -> dict | None:
    t = str(text or "").strip().lower()
    if not t:
        return None
    patterns = sorted((word_list.get("patterns") or {}).items(), key=lambda kv: -len(kv[0]))
    for pattern, levels in patterns:
        if pattern.startswith("-") and pattern in t:
            return _full(levels)
        if re.search(rf"\b{re.escape(pattern)}\b", t):
            return _full(levels)
    exact = word_list.get("exact") or {}
    if t in exact:
        return _full(exact[t])
    for word in sorted(exact, key=len, reverse=True):
        if re.search(rf"\b{re.escape(word)}\b", t):
            return _full(exact[word])
    return None


def decide_type(value, type_dim, schema_families: dict | None = None) -> dict | None:
    """The declaration's families override; then the schema's `types:` families (any class, when they agree)."""
    family = type_dim.family_of(value)
    if not family and schema_families:
        from artmind.schema_validate import type_key

        found = {m[type_key(value)] for m in schema_families.values() if type_key(value) in m}
        family = next(iter(found)) if len(found) == 1 else None
    return {"family": family} if family else None


def place_type(props: dict) -> str | None:
    """A place's kind, lower-case: its `place_type` property (v1 schemas) or else its `type`
    (v2: the vocabulary entry's type, e.g. city, venue, transit)."""
    value = props.get("place_type") or props.get("type")
    return str(value).strip().lower() or None if value else None


def decide_place(props: dict, seed_property: str | None, cities: set | None = None) -> dict | None:
    """Graph seeds for a place. The `location` text sets the city only when it names a known
    city (`cities`: the home city and city-level places, lower-case); any other text is kept as
    the locality, and the city is left for the LLM (brain01: 'near Hanuman Mandir', '7th floor,
    Tech Park One, Pune', a locality name)."""
    name = props.get("name")
    if place_type(props) == "city":
        return {"city": name}
    parent = props.get(seed_property) if seed_property else None
    if isinstance(parent, list):
        parent = parent[0] if parent else None
    if not parent:
        return None
    text = str(parent).strip()
    for city in sorted(cities or (), key=len, reverse=True):
        if re.search(rf"\b{re.escape(city)}\b", text.lower()):
            levels = {"venue": name, "city": city.title() if city.islower() else city}
            if text.lower() != city:
                levels["locality"] = text
            return levels
    return {"venue": name, "locality": text}


def home_away(place_levels: dict, home_city: str | None, place_type: str | None = None,
              away_types: list | None = None) -> str | None:
    city = (place_levels or {}).get("city")
    if not city:
        # a stay somewhere with no known city (a resort, villa, hotel) is itself evidence of being away
        return "away" if place_type and str(place_type).lower() in set(away_types or []) else None
    if not home_city:
        return "away"
    return "home" if city.strip().lower() == home_city.strip().lower() else "away"


def chain_places(seeded: dict, names: dict) -> dict:
    """Second seed pass: a place whose locality is itself a place with a city is in that city."""
    by_name = {str(n).strip().lower(): k for k, n in names.items() if n}
    out = dict(seeded)
    for key, levels in seeded.items():
        if not levels or levels.get("city") or not levels.get("locality"):
            continue
        parent = seeded.get(by_name.get(str(levels["locality"]).strip().lower()) or "")
        if parent and parent.get("city"):
            out[key] = {**levels, "city": parent["city"]}
    return out

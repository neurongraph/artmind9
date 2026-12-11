"""Variant folding by code within one document (spec 2026-12-10 §6.7). Pure: no I/O, no LLM."""
from artmind.vocabulary.forms import normalise

DEFAULT_TITLES = ("mr", "mrs", "ms", "miss", "dr", "prof", "sir", "lady", "lord")


def title_words(schema: dict | None) -> tuple[str, ...]:
    """The schema's `name_titles:` (lowercased) or `DEFAULT_TITLES`."""
    value = (schema or {}).get("name_titles")
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(v.strip().casefold() for v in value if v.strip())
    return DEFAULT_TITLES


def _strip_title(name: str, titles: tuple[str, ...]) -> str:
    words = str(name).split()
    while len(words) > 1 and normalise(words[0]) in titles:
        words = words[1:]
    return " ".join(words)


def _rank(name: str):
    """Longest first: most words, most characters, a mixed-case spelling over an all-caps or
    all-lowercase one, then alphabetical."""
    return (-len(name.split()), -len(name), name.isupper() or name.islower(), name)


def fold_variants(entities: list[dict], schema: dict | None) -> tuple[dict[str, str], list[dict]]:
    """Fold the document-scoped, unlinked, non-described entities' name variants class by class.
    Surname folding (a one-word name onto the full name ending in it) applies only to the schema's
    `surname_classes`. Returns (raw name -> fold target, omitting names that map to themselves; ambiguous one-word
    names whose surname matches two or more longer names)."""
    titles = title_words(schema)
    surname_classes = set((schema or {}).get("surname_classes") or ())
    by_class: dict[str, list[str]] = {}
    for e in entities:
        if e.get("_scope") != "document" or e.get("_described") or e.get("_vocabulary_id"):
            continue
        name = e.get("name")
        if name:
            by_class.setdefault(e.get("entity_class", ""), []).append(str(name))
    mapping: dict[str, str] = {}
    ambiguous: list[dict] = []
    for cls in sorted(by_class):
        groups: dict[str, list[str]] = {}
        for raw in sorted(set(by_class[cls])):
            groups.setdefault(normalise(_strip_title(raw, titles)), []).append(raw)
        rep = {k: min((_strip_title(r, titles) for r in members), key=_rank)
               for k, members in groups.items()}
        final = dict(rep)
        for key, name in rep.items() if cls in surname_classes else ():
            if len(name.split()) != 1:
                continue
            last = {r for r in rep.values() if len(r.split()) > 1 and normalise(r.split()[-1]) == key}
            first = {r for r in rep.values() if len(r.split()) > 1 and normalise(r.split()[0]) == key}
            options = sorted(last | first)
            if len(last) == 1 and not first:
                final[key] = options[0]
            elif last and len(options) > 1:
                ambiguous.append({"name": name, "class": cls, "options": options})
        for key, members in groups.items():
            for raw in members:
                if final[key] != raw:
                    mapping[raw] = final[key]
    return mapping, ambiguous

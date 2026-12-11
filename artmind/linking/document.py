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
    """Longest first: most words, most characters, then alphabetical."""
    return (-len(name.split()), -len(name), name)


def fold_variants(entities: list[dict], schema: dict | None) -> tuple[dict[str, str], list[dict]]:
    """Fold the document-scoped, unlinked, non-described entities' name variants class by class.
    Returns (raw name -> fold target, omitting names that map to themselves; ambiguous one-word
    names whose surname matches two or more longer names)."""
    titles = title_words(schema)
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
        for key, name in rep.items():
            if len(key.split()) != 1:
                continue
            longer = sorted({rep[k] for k in rep if len(k.split()) > 1 and k.split()[-1] == key})
            if len(longer) == 1:
                final[key] = longer[0]
            elif len(longer) > 1:
                ambiguous.append({"name": name, "class": cls, "options": longer})
        for key, members in groups.items():
            for raw in members:
                if final[key] != raw:
                    mapping[raw] = final[key]
    return mapping, ambiguous

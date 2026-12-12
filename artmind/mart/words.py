"""Word lists for the person dimension: built-in, plus an optional vault-local
`<DOMAIN_MART_DIR>/words/<name>.yaml` whose entries override built-in ones."""
from __future__ import annotations

from importlib import resources

import yaml

import paths


def load(name: str) -> dict:
    base = yaml.safe_load(resources.files("artmind.mart").joinpath("data", f"{name}.yaml").read_text()) or {}
    local = paths.DOMAIN_MART_DIR / "words" / f"{name}.yaml"
    if local.is_file():
        extra = yaml.safe_load(local.read_text(encoding="utf-8")) or {}
        for part in ("exact", "patterns"):
            base.setdefault(part, {}).update(extra.get(part) or {})
    return {"exact": base.get("exact") or {}, "patterns": base.get("patterns") or {}}


def add_vocabulary_aliases(word_list: dict, entries) -> dict:
    """The shipped words plus the vocabulary's accepted entries' aliases (spec 2026-12-10 §10.1, C11): an entry whose
    own name or an alias is already a kinship word (`Mother`) gives its other aliases (`Mummy`) the same levels.
    An alias that is already a word keeps its shipped levels. Returns a new list; `entries` hold `name`, `aliases`,
    `status`."""
    shipped = dict(word_list.get("exact") or {})
    exact = dict(shipped)
    for e in entries:
        if getattr(e, "status", "accepted") != "accepted":
            continue
        forms = [e.name, *e.aliases]
        levels = next((shipped[k] for k in (str(f).strip().lower() for f in forms) if k in shipped), None)
        if not levels:
            continue
        levels = {k: v for k, v in levels.items() if v}
        for f in e.aliases:  # aliases only: the entry's own name is never a kin word
            key = str(f).strip().lower()
            if key and key not in exact and key not in (word_list.get("patterns") or {}):
                exact[key] = dict(levels)
    return {"exact": exact, "patterns": word_list.get("patterns") or {}}


def load_with_vocabulary(name: str, domain: str, entity_class: str) -> dict:
    """`load(name)` extended with the domain's accepted vocabulary entries of the person class."""
    from artmind.vocabulary import model as vocabulary

    base = load(name)
    try:
        entries = [e for e in vocabulary.load_for(domain).entries
                   if e.entity_class == entity_class and e.status == "accepted"]
    except vocabulary.VocabularyError:
        return base
    return add_vocabulary_aliases(base, entries)

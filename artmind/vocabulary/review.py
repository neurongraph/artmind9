"""Review decisions on a domain vocabulary (spec 2026-12-10 §10.3). Pure: each takes a
`Vocabulary` and returns a new one plus a one-line description for the effect sample.
Every result passes `model.check`; a decision that would break it raises `VocabularyError`.

Rekeying staged observations after a decision is P4's: the links it writes carry entry ids,
and `merged_ids` / `split_from` say which ids a decision folded or split."""
from __future__ import annotations

from artmind.vocabulary.forms import normalise
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError, alias_conflicts, check


def _add_unique(target: list[str], values, *, exclude=()) -> list[str]:
    seen = {normalise(x) for x in [*target, *exclude]}
    out = list(target)
    for value in values:
        text = " ".join(str(value or "").split())
        if text and normalise(text) not in seen:
            seen.add(normalise(text))
            out.append(text)
    return out


def _done(v: Vocabulary, line: str, *, before: Vocabulary | None = None) -> tuple[Vocabulary, str]:
    check(v)
    if before is not None:  # an alias equal to another entry's name: refuse only what is new
        known = set(alias_conflicts(before))
        added = [c for c in alias_conflicts(v) if c not in known]
        if added:
            raise VocabularyError("; ".join(added))
    return v, line


def accept(vocab: Vocabulary, entry_id: str, *, aliases=(), narrator: bool = False, type: str | None = None) -> tuple[Vocabulary, str]:
    if isinstance(aliases, str):
        aliases = [aliases]
    v = vocab.copy()
    e = v.get(entry_id)
    e.status = "accepted"
    before = len(e.aliases)
    e.aliases = _add_unique(e.aliases, aliases, exclude=[e.name])
    chosen = {normalise(a) for a in aliases}
    e.proposed_aliases = [a for a in e.proposed_aliases if normalise(a) not in chosen]
    added = e.aliases[before:]
    note = f" (+ aliases: {', '.join(added)})" if added else ""
    if type is not None and " ".join(str(type).split()) != e.type:
        e.type = " ".join(str(type).split())
        note += f" (type: {e.type or 'none'})"
    if narrator:
        previous = next((o for o in v.entries if o.narrator and o.id != e.id), None)
        for other in v.entries:
            other.narrator = other.id == e.id
        note += f" (narrator; was {previous.id} {previous.name})" if previous else " (narrator)"
    return _done(v, f"{e.id} {e.name} -> accepted{note}", before=vocab)


def reject(vocab: Vocabulary, entry_id: str) -> tuple[Vocabulary, str]:
    v = vocab.copy()
    e = v.get(entry_id)
    if e.narrator:
        raise VocabularyError(f"{e.id} is the narrator; make another entry the narrator first")
    e.status = "rejected"
    return _done(v, f"{e.id} {e.name} -> rejected")


def rename(vocab: Vocabulary, entry_id: str, new_name: str) -> tuple[Vocabulary, str]:
    new_name = " ".join(str(new_name or "").split())
    if not new_name:
        raise VocabularyError("the new name is empty")
    v = vocab.copy()
    e = v.get(entry_id)
    old = e.name
    e.aliases = _add_unique([a for a in e.aliases if normalise(a) != normalise(new_name)], [old],
                            exclude=[new_name])
    e.name = new_name
    e.proposed_aliases = [a for a in e.proposed_aliases if normalise(a) != normalise(new_name)]
    return _done(v, f"{e.id} {old} -> {new_name}", before=vocab)


def merge(vocab: Vocabulary, keep_id: str, drop_id: str) -> tuple[Vocabulary, str]:
    if keep_id == drop_id:
        raise VocabularyError("an entry cannot be merged into itself")
    v = vocab.copy()
    keep, drop = v.get(keep_id), v.get(drop_id)
    if keep.entity_class != drop.entity_class:
        raise VocabularyError(f"{keep_id} is {keep.entity_class} and {drop_id} is {drop.entity_class}: "
                              "only entries of one class merge")
    if (keep.status == "rejected") != (drop.status == "rejected"):
        bad, other = (keep, drop) if keep.status == "rejected" else (drop, keep)
        raise VocabularyError(f"{bad.id} is rejected; accept it or reject {other.id} first")
    keep.aliases = _add_unique(keep.aliases, [drop.name, *drop.aliases], exclude=[keep.name])
    keep.proposed_aliases = _add_unique(keep.proposed_aliases, drop.proposed_aliases,
                                        exclude=[keep.name, *keep.aliases])
    keep.documents = max(keep.documents, drop.documents)
    keep.merged_ids = [*keep.merged_ids, drop.id, *drop.merged_ids]
    keep.narrator = keep.narrator or drop.narrator
    keep.type = keep.type or drop.type
    if "accepted" in (keep.status, drop.status):
        keep.status = "accepted"
    v.entries = [e for e in v.entries if e.id != drop.id]
    return _done(v, f"{drop.id} {drop.name} merged into {keep.id} {keep.name}", before=vocab)


def reclass(vocab: Vocabulary, entry_id: str, new_class: str) -> tuple[Vocabulary, str]:
    """Move an entry to another class, keeping its id, aliases, status and counts. Refused when the new
    class already holds an entry of that name (merge them instead) or the entry is the narrator."""
    new_class = str(new_class or "").strip()
    if not new_class.replace("_", "").isalnum() or new_class != new_class.upper():
        raise VocabularyError(f"{new_class!r} is not a class name (capital letters, as in the schema)")
    v = vocab.copy()
    e = v.get(entry_id)
    if e.entity_class == new_class:
        raise VocabularyError(f"{e.id} {e.name} is already {new_class}")
    if e.narrator:
        raise VocabularyError(f"{e.id} is the narrator; it stays a PERSON")
    old = e.entity_class
    e.entity_class = new_class
    dropped = f" (type {e.type} cleared)" if e.type else ""
    e.type = ""  # a type belongs to its class's list
    return _done(v, f"{e.id} {e.name} class {old} -> {new_class}{dropped}", before=vocab)


def retype(vocab: Vocabulary, entry_id: str, new_type: str) -> tuple[Vocabulary, str]:
    """Set an entry's `type` (empty clears it). Whether the type is one the class declares is the
    caller's check: this module knows no schema."""
    new_type = " ".join(str(new_type or "").split())
    v = vocab.copy()
    e = v.get(entry_id)
    old = e.type
    if old == new_type:
        raise VocabularyError(f"{e.id} {e.name} already has type {new_type or 'none'}")
    e.type = new_type
    return _done(v, f"{e.id} {e.name} type {old or 'none'} -> {new_type or 'none'}")


def split(vocab: Vocabulary, entry_id: str, alias: str, *, name: str | None = None,
          disambiguator: str = "") -> tuple[Vocabulary, str]:
    v = vocab.copy()
    e = v.get(entry_id)
    match = next((a for a in e.aliases if normalise(a) == normalise(alias)), None)
    if match is None:
        raise VocabularyError(f"{alias!r} is not an alias of {e.id} {e.name}")
    e.aliases = [a for a in e.aliases if a is not match]
    new_name = " ".join(str(name or match).split())
    new = Entry(id=v.new_id(e.entity_class, new_name), name=new_name, entity_class=e.entity_class,
                status="pending", type=e.type, aliases=[match] if normalise(match) != normalise(new_name) else [],
                source="user", disambiguator=" ".join(str(disambiguator or "").split()), split_from=e.id,
                split_alias=match)
    v.entries.append(new)
    return _done(v, f"{match} split from {e.id} {e.name} as {new.id} {new.name}")


def set_narrator(vocab: Vocabulary, name: str, entity_class: str, aliases=()) -> tuple[Vocabulary, str]:
    """Make the entry of `entity_class` that has `name` among its forms the narrator (accepted, extra
    `aliases` added), or create an accepted entry for it (`source: user`). Several matching entries
    are refused, naming them. The previous narrator loses its flag (`accept` does that)."""
    name = " ".join(str(name or "").split())
    entity_class = str(entity_class or "").strip()
    if not name:
        raise VocabularyError("the narrator's name is empty")
    wanted = normalise(name)
    matches = [e for e in vocab.entries
               if e.entity_class == entity_class and e.status in ("accepted", "pending") and wanted in e.forms()]
    if len(matches) > 1:
        raise VocabularyError(f"{name!r} matches {len(matches)} {entity_class} entries "
                              f"({', '.join(f'{e.id} {e.name}' for e in matches)}); "
                              "merge them or run `vocabulary accept ID --narrator`")
    if matches:
        return accept(vocab, matches[0].id, aliases=aliases, narrator=True)
    v = vocab.copy()
    entry = Entry(id=v.new_id(entity_class, name), name=name, entity_class=entity_class, status="accepted",
                  aliases=_add_unique([], aliases, exclude=[name]), source="user", narrator=True)
    previous = next((o for o in v.entries if o.narrator), None)
    for other in v.entries:
        other.narrator = False
    v.entries.append(entry)
    note = f" (narrator; was {previous.id} {previous.name})" if previous else " (narrator)"
    return _done(v, f"{entry.id} {entry.name} created, accepted{note}", before=vocab)

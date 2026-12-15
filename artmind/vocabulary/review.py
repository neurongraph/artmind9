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


def accept(vocab: Vocabulary, entry_id: str, *, aliases=(), narrator: bool = False) -> tuple[Vocabulary, str]:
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
    return _done(v, f"{e.id} {e.name} class {old} -> {new_class}", before=vocab)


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
                status="pending", aliases=[match] if normalise(match) != normalise(new_name) else [],
                source="user", disambiguator=" ".join(str(disambiguator or "").split()), split_from=e.id,
                split_alias=match)
    v.entries.append(new)
    return _done(v, f"{match} split from {e.id} {e.name} as {new.id} {new.name}")

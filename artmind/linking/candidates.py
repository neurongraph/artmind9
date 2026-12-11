"""Candidate names for one chunk (spec 2026-12-10 §6.3): the domain-vocabulary entries the
linking call may link a mention to. Deterministic for a given vocabulary and chunk text, which
is what keeps re-extraction stable. No retrieval, no I/O."""
from __future__ import annotations

from dataclasses import dataclass

from artmind.vocabulary.forms import initial_form, normalise, occurs
from artmind.vocabulary.model import Entry, Vocabulary, classes

#: Most candidates offered to one call (spec §6.3 item 4; tuned in V3).
CANDIDATE_CAP = 60
_LIVE = ("accepted", "pending")


@dataclass(frozen=True)
class Candidate:
    number: int
    entry_id: str
    name: str
    entity_class: str
    aliases: tuple[str, ...]
    narrator: bool
    forms: frozenset[str]


def _forms(entry: Entry) -> set[str]:
    forms = set(entry.forms())
    derived = initial_form(entry.name)
    if derived:
        forms.add(derived)
    return forms


def build(chunk_text: str, vocab: Vocabulary, schema: dict, *, cap: int = CANDIDATE_CAP
          ) -> tuple[list[Candidate], bool]:
    """`(candidates, capped)`: the narrator first (when its class is a vocabulary class), then
    every accepted or pending entry of a `name` class one of whose forms occurs in the chunk as
    whole words, longest matching form first, accepted before pending, then by name. Numbered
    from 1. `capped` says entries were left out by `cap`."""
    allowed = set(classes(schema))
    text = normalise(chunk_text)
    chosen: list[Entry] = []
    narrator = vocab.narrator()
    if narrator and narrator.entity_class in allowed:
        chosen.append(narrator)
    hits = []
    for entry in vocab.entries:
        if entry.status not in _LIVE or entry.entity_class not in allowed or entry in chosen:
            continue
        matched = [f for f in _forms(entry) if occurs(f, text)]
        if matched:
            hits.append((-max(len(f) for f in matched), _LIVE.index(entry.status), entry.name.casefold(), entry))
    hits.sort(key=lambda h: h[:3])
    room = max(cap - len(chosen), 0)
    chosen += [h[3] for h in hits[:room]]
    return [
        Candidate(i, e.id, e.name, e.entity_class, tuple(e.aliases), e.narrator, frozenset(_forms(e)))
        for i, e in enumerate(chosen, start=1)
    ], len(hits) > room

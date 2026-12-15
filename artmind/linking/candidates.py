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
    type: str = ""


def _forms(entry: Entry) -> set[str]:
    forms = set(entry.forms())
    derived = initial_form(entry.name)
    if derived:
        forms.add(derived)
    return forms


def _configured_narrator(vocab: Vocabulary) -> Entry | None:
    """Safety net: no entry carries the narrator flag but the domain's plan config names one. Use
    the single accepted or pending entry of that class whose forms hold the configured name. No
    synthetic candidate is made for a name with no entry: every link carries an entry id that
    rekey and promotion look up in the vocabulary, and one that is not there would be rejected."""
    from artmind import domain_config

    try:
        configured = domain_config.plan_narrator(vocab.domain)
    except (domain_config.DomainConfigError, ValueError):
        return None
    if not configured:
        return None
    wanted = normalise(configured["name"])
    matches = [e for e in vocab.entries
               if e.entity_class == configured["entity_class"] and e.status in _LIVE and wanted in e.forms()]
    return matches[0] if len(matches) == 1 else None


def build(chunk_text: str, vocab: Vocabulary, schema: dict, *, cap: int = CANDIDATE_CAP
          ) -> tuple[list[Candidate], bool]:
    """`(candidates, capped)`: the narrator first (when its class is a vocabulary class), then
    every accepted or pending entry of a `name` class one of whose forms occurs in the chunk as
    whole words, longest matching form first, accepted before pending, then by name. Numbered
    from 1. `capped` says entries were left out by `cap`."""
    allowed = set(classes(schema))
    text = normalise(chunk_text)
    chosen: list[Entry] = []
    narrator = vocab.narrator() or _configured_narrator(vocab)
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
        Candidate(i, e.id, e.name, e.entity_class, tuple(e.aliases), e is narrator or e.narrator, frozenset(_forms(e)), e.type)
        for i, e in enumerate(chosen, start=1)
    ], len(hits) > room

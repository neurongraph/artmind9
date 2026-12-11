"""Proposal core (spec 2026-12-10 §10.2): model answers -> checked candidates -> groups of
variants -> admitted vocabulary entries. Pure: no file, no LLM.

Admission: every form must occur in the text it came from (span check); file-name forms and
pronouns are dropped; kin words never group names and only become `proposed_aliases`; a group
seen in >= 2 documents (counted by whole-word search, not by the model) becomes `pending`, or
in one document when its class says `admit: always`; a group matching a rejected entry is not
proposed again; a group matching an existing entry updates its count and adds new forms
(as aliases of a pending entry, as proposed aliases of an accepted one). The vocabulary
`admit` returns always passes `model.check`."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from artmind.schema_validate import class_admit
from artmind.vocabulary.forms import PRONOUNS, initial_form, is_filename_form, kin_words, normalise, occurs
from artmind.vocabulary.model import Entry, Vocabulary, check

MIN_FORM_CHARS = 3        # shorter forms never join two candidates


@dataclass(frozen=True)
class Document:
    id: str
    stem: str
    text: str

    @property
    def normalised(self) -> str:
        return normalise(self.text)


@dataclass
class Candidate:
    entity_class: str
    name: str
    forms: list[str]                       # raw forms that passed the checks (name first when it did)
    kin_forms: list[str] = field(default_factory=list)


@dataclass
class Group:
    entity_class: str
    name: str
    forms: dict[str, str]                  # normalised -> first raw spelling seen
    kin_forms: dict[str, str]


@dataclass
class ProposalResult:
    vocabulary: Vocabulary
    stats: dict[str, int]
    sample: list[str]


def candidates_from_answer(answer, *, classes, documents, stems) -> tuple[list[Candidate], Counter]:
    """Checked candidates from one model answer about `documents` (the window it read)."""
    drops: Counter = Counter()
    texts = [d.normalised for d in documents]
    kin = kin_words()
    out: list[Candidate] = []
    things = answer.get("things") if isinstance(answer, dict) else None
    for thing in things if isinstance(things, list) else []:
        if not isinstance(thing, dict) or not isinstance(thing.get("name"), str):
            drops["malformed"] += 1
            continue
        cls = str(thing.get("class") or "").strip().upper()
        if cls not in classes:
            drops["undeclared_class"] += 1
            continue
        raw_forms = [thing["name"], *[f for f in (thing.get("forms") or []) if isinstance(f, str)]]
        kept, kin_kept, reason = [], [], None
        for raw in raw_forms:
            raw = " ".join(raw.split())
            n = normalise(raw)
            if not n or n in PRONOUNS:
                reason = reason or "pronoun"
            elif is_filename_form(raw, stems):
                reason = reason or "filename_form"
            elif not any(occurs(n, t) for t in texts):
                reason = reason or "not_in_text"
            elif n in kin:
                kin_kept.append(raw)
            else:
                kept.append(raw)
        if kept:
            out.append(Candidate(cls, kept[0], kept, kin_kept))
        else:
            drops[reason or "no_form"] += 1
    return out, drops


def group(candidates: list[Candidate], documents: list[Document]) -> list[Group]:
    """Join candidates of one class that share a normalised form of >= MIN_FORM_CHARS (kin words
    never join), plus a derived first-name + initial form that occurs in the documents and that
    exactly one candidate's name yields."""
    texts = [d.normalised for d in documents]
    derived_by: dict[tuple[str, str], set[int]] = {}
    for i, c in enumerate(candidates):
        for raw in c.forms:
            d = initial_form(raw)
            if d and any(occurs(d, t) for t in texts):
                derived_by.setdefault((c.entity_class, d), set()).add(i)
    parent = list(range(len(candidates)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    owner: dict[tuple[str, str], int] = {}
    extra: dict[int, set[str]] = {}
    for (cls, d), members in derived_by.items():
        if len({normalise(candidates[i].name) for i in members}) == 1:
            for i in members:
                extra.setdefault(i, set()).add(d)
    for i, c in enumerate(candidates):
        keys = {normalise(f) for f in c.forms} | extra.get(i, set())
        for k in sorted(keys):
            if len(k) < MIN_FORM_CHARS:
                continue
            if (c.entity_class, k) in owner:
                parent[find(i)] = find(owner[(c.entity_class, k)])
            else:
                owner[(c.entity_class, k)] = i
    buckets: dict[int, list[int]] = {}
    for i in range(len(candidates)):
        buckets.setdefault(find(i), []).append(i)
    groups = []
    for members in buckets.values():
        names = Counter(candidates[i].name for i in members)
        name = max(sorted(names), key=lambda n: (names[n], len(n)))
        forms: dict[str, str] = {}
        kin: dict[str, str] = {}
        for i in members:
            for raw in candidates[i].forms:
                forms.setdefault(normalise(raw), raw)
            for raw in candidates[i].kin_forms:
                kin.setdefault(normalise(raw), raw)
        groups.append(Group(candidates[members[0]].entity_class, name, forms, kin))
    return sorted(groups, key=lambda g: (g.entity_class, normalise(g.name)))


def _document_count(g: Group, documents: list[Document]) -> int:
    return sum(1 for d in documents if any(occurs(f, d.normalised) for f in g.forms))


def admit(groups: list[Group], documents: list[Document], schema: dict, vocab: Vocabulary) -> ProposalResult:
    v = vocab.copy()
    stats = {"added": 0, "updated": 0, "previously_rejected": 0, "document_scoped": 0}
    sample: list[str] = []
    for g in groups:
        df = _document_count(g, documents)
        keys = set(g.forms)
        matches = [e for e in v.entries if e.entity_class == g.entity_class and e.forms() & keys]
        if any(e.status == "rejected" for e in matches):
            stats["previously_rejected"] += 1
            continue
        if matches:
            e = sorted(matches, key=lambda x: x.id)[0]
            new = [raw for n, raw in g.forms.items() if n not in e.forms()]
            if e.status == "pending":
                e.aliases = e.aliases + [r for r in new if normalise(r) != normalise(e.name)]
            else:
                known = {normalise(x) for x in e.proposed_aliases}
                e.proposed_aliases = e.proposed_aliases + [r for r in new if normalise(r) not in known]
            known = {normalise(x) for x in [e.name, *e.aliases, *e.proposed_aliases]}
            e.proposed_aliases = e.proposed_aliases + [r for n, r in g.kin_forms.items() if n not in known]
            e.documents = df
            stats["updated"] += 1
            sample.append(f"{e.id} {e.name}: {df} documents")
            continue
        if df < 2 and class_admit(schema, g.entity_class) != "always":
            stats["document_scoped"] += 1
            continue
        e = Entry(id=v.new_id(g.entity_class, g.name), name=g.name, entity_class=g.entity_class,
                  aliases=[raw for n, raw in g.forms.items() if n != normalise(g.name)],
                  proposed_aliases=list(g.kin_forms.values()), documents=df)
        v.entries.append(e)
        stats["added"] += 1
        sample.append(f"{e.id} {e.name} ({e.entity_class}) -> pending, {df} documents")
    # A group's name is always one of its forms, so a same-class entry with that name matched
    # above; check() is the backstop that the result is a file `save` will accept.
    check(v)
    return ProposalResult(v, stats, sample)

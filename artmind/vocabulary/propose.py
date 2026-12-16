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

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from artmind.schema_validate import class_admit
from artmind.vocabulary.forms import PRONOUNS, TITLES, initial_form, is_filename_form, kin_words, normalise, occurs
from artmind.vocabulary.model import Entry, Vocabulary, check

MIN_FORM_CHARS = 3        # shorter forms never join two candidates
_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Document:
    id: str
    stem: str
    text: str
    normalised: str = field(init=False, repr=False, compare=False)
    words: frozenset = field(init=False, repr=False, compare=False)
    capitalised: frozenset = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        # Computed once: admission looks every form up in every document.
        object.__setattr__(self, "normalised", normalise(self.text))
        found = _WORD.findall(self.text)
        object.__setattr__(self, "words", frozenset(found))
        object.__setattr__(self, "capitalised", frozenset(w.casefold() for w in found if w[:1].isupper()))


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


def _is_kin(n: str, kin: frozenset) -> bool:
    """A kin word, with any leading title words (`my dad`) set aside."""
    words = n.split()
    while len(words) > 1 and words[0] in TITLES:
        words.pop(0)
    return " ".join(words) in kin


def candidates_from_answer(answer, *, classes, documents, stems) -> tuple[list[Candidate], Counter]:
    """Checked candidates from one model answer about `documents` (the window it read)."""
    drops: Counter = Counter()
    texts = [d.normalised for d in documents]
    kin = kin_words()
    out: list[Candidate] = []
    things = answer.get("things") if isinstance(answer, dict) else None
    if not isinstance(things, list):
        drops["malformed"] += 1
        return out, drops
    for thing in things:
        if not isinstance(thing, dict) or not isinstance(thing.get("name"), str) or not normalise(thing["name"]):
            drops["malformed"] += 1
            continue
        cls = str(thing.get("class") or "").strip().upper()
        if cls not in classes:
            drops["undeclared_class"] += 1
            continue
        extra = thing.get("forms")
        if extra is None:
            extra = []
        elif not isinstance(extra, list):
            drops["malformed"] += 1
            extra = []
        raw_forms = [thing["name"], *[f for f in extra if isinstance(f, str)]]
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
            elif _is_kin(n, kin):
                kin_kept.append(raw)
            else:
                kept.append(raw)
        if kept:
            out.append(Candidate(cls, kept[0], kept, kin_kept))
        elif kin_kept and reason is None:
            drops["kin_only"] += 1
        else:
            drops[reason or "no_form"] += 1
    return out, drops


def group(candidates: list[Candidate], documents: list[Document]) -> list[Group]:
    """Group candidates of one class that name the same thing.

    Pass 1 joins on a shared multi-word form, plus a derived first-name + initial form that
    occurs in the documents and that exactly one candidate's name yields. Pass 2 places each
    one-word form: with the one pass-1 group that owns the word (it is the first or last word of
    one of its multi-word forms, or listed beside one); with other one-word-only candidates when
    no group owns it; nowhere when two or more do (left for review). A shared surname or first
    name alone never joins two people."""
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

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    extra: dict[int, set[str]] = {}
    for (cls, d), members in derived_by.items():
        if len({normalise(candidates[i].name) for i in members}) == 1:
            for i in members:
                extra.setdefault(i, set()).add(d)
    owner: dict[tuple[str, str], int] = {}
    multi: dict[int, set[str]] = {}
    for i, c in enumerate(candidates):
        norms = {normalise(f) for f in c.forms}
        multi[i] = {n for n in norms if len(n.split()) >= 2}
        for k in sorted(multi[i] | extra.get(i, set())):
            if len(k) < MIN_FORM_CHARS:
                continue
            if (c.entity_class, k) in owner:
                union(i, owner[(c.entity_class, k)])
            else:
                owner[(c.entity_class, k)] = i
    # Pass 2, from a snapshot of the pass-1 groups.
    owners: dict[tuple[str, str], set[int]] = defaultdict(set)
    for i, c in enumerate(candidates):
        if not multi[i]:
            continue
        root = find(i)
        for m in multi[i]:
            words = m.split()
            owners[(c.entity_class, words[0])].add(root)
            owners[(c.entity_class, words[-1])].add(root)
        for f in c.forms:
            n = normalise(f)
            if len(n.split()) == 1:
                owners[(c.entity_class, n)].add(root)
    first_bare: dict[tuple[str, str], int] = {}
    unions: list[tuple[int, int]] = []
    for i, c in enumerate(candidates):
        for w in sorted({normalise(f) for f in c.forms}):
            if len(w.split()) != 1 or len(w) < MIN_FORM_CHARS:
                continue
            found = owners.get((c.entity_class, w), set())
            if len(found) == 1:
                unions.append((i, next(iter(found))))
            elif not multi[i]:                # bare-only: same word, one group (owned or not)
                if (c.entity_class, w) in first_bare:
                    unions.append((i, first_bare[(c.entity_class, w)]))
                else:
                    first_bare[(c.entity_class, w)] = i
    for a, b in unions:
        union(a, b)
    buckets: dict[int, list[int]] = {}
    for i in range(len(candidates)):
        buckets.setdefault(find(i), []).append(i)
    groups = []
    for members in buckets.values():
        names = Counter(normalise(candidates[i].name) for i in members)
        pool = Counter({n: k for n, k in names.items() if len(n.split()) >= 2})
        if not pool:
            pool = Counter(normalise(f) for i in members for f in candidates[i].forms
                           if len(normalise(f).split()) >= 2)
        if not pool:
            pool = names
        best = min(pool, key=lambda n: (-pool[n], -len(n), n))
        spellings: dict[str, Counter] = defaultdict(Counter)
        kin_spellings: dict[str, Counter] = defaultdict(Counter)
        for i in members:
            for raw in candidates[i].forms:
                spellings[normalise(raw)][raw] += 1
            for raw in candidates[i].kin_forms:
                kin_spellings[normalise(raw)][raw] += 1
        forms = {n: min(sp, key=lambda r: (-sp[r], r != r.title(), -len(r) if n == best else 0, r))
                 for n, sp in sorted(spellings.items())}
        kin = {n: min(sp, key=lambda r: (-sp[r], r != r.title(), r)) for n, sp in sorted(kin_spellings.items())}
        groups.append(Group(candidates[members[0]].entity_class, forms[best], forms, kin))
    return sorted(groups, key=lambda g: (g.entity_class, normalise(g.name), g.name))


def _document_count(g: Group, documents: list[Document]) -> int:
    """Documents that carry the group: a multi-word form (normalised, whole words), or a
    one-word form written capitalised in any case -- `Will` is not every `will`."""
    multi = [n for n in g.forms if len(n.split()) >= 2]
    bare = [n for n in g.forms if len(n.split()) == 1]
    plain = {n for n in bare if _WORD.fullmatch(n)}
    other = [re.compile(rf"(?<!\w){re.escape(n)}(?!\w)", re.IGNORECASE) for n in bare if n not in plain]
    count = 0
    for d in documents:
        if (any(f in d.capitalised for f in plain) or any(f" {m} " in f" {d.normalised} " for m in multi)
                or any(m.group()[:1].isupper() for rx in other for m in rx.finditer(d.text))):
            count += 1
    return count


def window_documents(documents: list[Document], *, size: int) -> list[Document]:
    """Each window of each document as a document of its own (`<id>#wN`), for counting recurrence
    inside one long document. A document of one window stays itself."""
    from artmind.vocabulary import sources

    out: list[Document] = []
    for d in documents:
        pieces = [w.body for w in sources.windows([d], size=size)]
        if len(pieces) <= 1:
            out.append(d)
            continue
        out.extend(Document(f"{d.id}#w{n}", d.stem, body) for n, body in enumerate(pieces, 1))
    return out


def _owned(e: Entry) -> set[str]:
    """Every normalised form an entry holds: name, aliases and proposed aliases."""
    return {f for f in (normalise(x) for x in [e.name, *e.aliases, *e.proposed_aliases]) if f}


def admit(groups: list[Group], documents: list[Document], schema: dict, vocab: Vocabulary) -> ProposalResult:
    v = vocab.copy()
    stats = {"added": 0, "updated": 0, "previously_rejected": 0, "document_scoped": 0}
    sample: list[str] = []
    # A one-word form that two groups of a class both carry names no one thing: it is left out
    # of matching, counting and aliases (review settles it).
    seen: Counter = Counter((g.entity_class, n) for g in groups for n in g.forms if len(n.split()) == 1)
    for g in groups:
        name_key = normalise(g.name)
        forms = {n: r for n, r in g.forms.items() if n == name_key or seen[(g.entity_class, n)] < 2}
        g = Group(g.entity_class, g.name, forms, g.kin_forms)
        df = _document_count(g, documents)
        keys = set(g.forms)
        same_class = [e for e in v.entries if e.entity_class == g.entity_class]
        matches = [e for e in same_class if _owned(e) & keys]
        if any(e.status == "rejected" for e in matches):
            stats["previously_rejected"] += 1
            continue
        if matches:
            name_key = normalise(g.name)
            rank = {"accepted": 0, "pending": 1}
            e = min(matches, key=lambda x: (normalise(x.name) != name_key, rank.get(x.status, 2), x.id))
            others: set[str] = set()
            for o in same_class:
                if o is not e:
                    others |= _owned(o)
            taken = _owned(e) | others
            new = [raw for n, raw in g.forms.items() if n not in taken]
            if e.status == "pending":
                e.aliases = e.aliases + new
            else:
                e.proposed_aliases = e.proposed_aliases + new
            taken |= {normalise(r) for r in new}
            e.proposed_aliases = e.proposed_aliases + [r for n, r in g.kin_forms.items() if n not in taken]
            # Count over every form the entry itself holds (a merged entry's other forms too).
            own = {normalise(x): x for x in [e.name, *e.aliases]}
            e.documents = _document_count(Group(g.entity_class, g.name, {**own, **g.forms}, {}), documents)
            stats["updated"] += 1
            sample.append(f"{e.id} {e.name}: {e.documents} documents")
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



"""Deterministic name correction for the preprocess stage (spec
`docs/superpowers/specs/2026-12-05-preprocess-stage-design.md` §5).

Pure functions: no I/O, no Neo4j, no LLM. Two separate jobs:

- `apply_corrections` rewrites the text, but only with *decisions*: heard spellings a person
  approved (`name_corrections` in the domain's plan config). Whole word, case-folded.
- `propose` only *suggests*: capitalised phrases that look like a known name. It never changes the
  text, because spelling alone cannot tell a mis-hearing from a different person (§5.3).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

# Starting values (spec §12, open point 3); tuned on real transcripts outside the repo.
PROPOSE_MIN_RATIO = 0.80
PROPOSE_SKELETON_MIN_RATIO = 0.60
PROPOSE_MIN_OBSERVATIONS = 2
PROPOSE_CANDIDATES = 3
MIN_PHRASE_CHARS = 3
MAX_PHRASE_WORDS = 3

# Capitalised only because they open a sentence (or are always capitalised): never a name to propose.
COMMON_WORDS = frozenset("""
a about after again all also an and another any are as at back be because been before being both but
by can could did do does doing done down during each even every few first for from had has have having
he her here hers him his how however i if in into is it its just last later let like many may me might
mine more most much my never next no nor not now of off oh ok okay on once one only or other our ours
out over perhaps please quite rather really she should since so some still such than thank thanks that
the their theirs them then there these they this those though through to today tomorrow too under
until up upon us very was we well were what when where whether which while who whom whose why will
with would yes yesterday yet you your yours monday tuesday wednesday thursday friday saturday sunday
january february march april may june july august september october november december
""".split())

_STRIP = " .,;:!?()[]{}\"'`*_#>-"
_SENTENCE_END = (".", "!", "?", ";", ":", ",", ")", "]", "\"", "”")
_DIGRAPHS = (("bh", "b"), ("dh", "d"), ("kh", "k"), ("ph", "f"), ("th", "t"), ("sh", "s"))


@dataclass(frozen=True)
class KnownName:
    """An existing entity a phrase may be a mis-hearing of."""

    name: str
    entity_class: str
    aliases: tuple[str, ...] = ()
    observations: int = 0


@dataclass
class _Phrase:
    text: str
    at: list[int] = field(default_factory=list)


def _match_case(replacement: str, matched: str) -> str:
    if not replacement or not matched:
        return replacement
    first = replacement[0].upper() if matched[0].isupper() else replacement[0].lower()
    return first + replacement[1:]


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def apply_corrections(text: str, corrections: dict[str, tuple[str, str]]) -> tuple[str, list[dict]]:
    """Replace every approved heard spelling by its canonical name.

    `corrections` is `{heard (case-folded): (canonical name, entity class)}`. Whole word only
    (`Marlo` never rewrites `Marlowe`), case-folded, internal whitespace flexible; a possessive
    stays (`Marlo's` -> `Marlowe's`). One pass, longest spelling first, so a replacement is never
    replaced again. The replacement takes the case of the first letter it replaces. Returns the new
    text and `[{from, to, class, at}]`, `at` being the offset in the input text."""
    keys = sorted({_norm(k) for k in corrections if k and k.strip()}, key=len, reverse=True)
    if not text or not keys:
        return text, []
    table = {_norm(k): v for k, v in corrections.items() if k and k.strip()}
    alternation = "|".join(r"\s+".join(re.escape(w) for w in k.split()) for k in keys)
    pattern = re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)
    records: list[dict] = []

    def _sub(m: re.Match) -> str:
        name, cls = table[_norm(m.group(0))]
        records.append({"from": m.group(0), "to": name, "class": cls, "at": m.start()})
        return _match_case(name, m.group(0))

    return pattern.sub(_sub, text), records


def skeleton(text: str) -> str:
    """A consonant key that ranks near-spellings: case-folded, `bh dh kh ph th sh` reduced,
    `w`->`v`, `z`->`s`, vowels and `h` dropped, letters only, repeats collapsed."""
    s = (text or "").casefold()
    for a, b in _DIGRAPHS:
        s = s.replace(a, b)
    s = s.replace("w", "v").replace("z", "s")
    s = "".join(c for c in s if c.isalpha() and c not in "aeiouh")
    return re.sub(r"(.)\1+", r"\1", s)


def _without_possessive(word: str) -> str:
    low = word.lower()
    for suffix in ("'s", "’s"):
        if low.endswith(suffix):
            return word[: -len(suffix)]
    if low.endswith("s'") or low.endswith("s’"):
        return word[:-1]
    return word


def candidate_phrases(text: str, known: set[str] = frozenset()) -> dict[str, _Phrase]:
    """`{case-folded phrase: _Phrase(as first written, [offsets])}`: every run of 1-3 capitalised
    words (the shape `canonicalize.note_phrases` looks names up by), trimmed of punctuation and a
    trailing possessive, not crossing punctuation. Dropped: a phrase opening with a common word
    (`Then`, `Today`), one shorter than MIN_PHRASE_CHARS, and one equal to a `known` name or
    alias (case-folded)."""
    known_cf = {_norm(k) for k in known}
    tokens = [(m.group(0), m.start()) for m in re.finditer(r"\S+", text or "")]
    out: dict[str, _Phrase] = {}
    for i in range(len(tokens)):
        words: list[str] = []
        start = None
        for j in range(i, min(i + MAX_PHRASE_WORDS, len(tokens))):
            raw, pos = tokens[j]
            lead = len(raw) - len(raw.lstrip(_STRIP))
            if j > i and lead:
                break  # punctuation opens this word: the phrase ends before it
            word = raw.strip(_STRIP)
            if not word or not word[0].isupper() or not any(c.isalpha() for c in word):
                break
            if start is None:
                start = pos + lead
            words.append(_without_possessive(word))
            last = j == len(tokens) - 1 or raw.endswith(_SENTENCE_END) or _without_possessive(word) != word
            phrase = " ".join(words)
            key = _norm(phrase)
            if (len(phrase) >= MIN_PHRASE_CHARS and words[0].casefold() not in COMMON_WORDS
                    and key not in known_cf):
                entry = out.setdefault(key, _Phrase(phrase))
                if start not in entry.at:
                    entry.at.append(start)
            if last:
                break
    return out


def _forms(known: KnownName) -> list[str]:
    forms = [known.name, *known.aliases]
    if len(known.name.split()) > 1:
        forms.append("".join(known.name.split()))
    return [f.casefold() for f in forms if f and f.strip()]


def _score(phrase: str, form: str) -> tuple[float, bool]:
    """(difflib ratio, skeleton match) of two case-folded spellings."""
    a, b = phrase.replace(" ", ""), form.replace(" ", "")
    ratio = SequenceMatcher(None, phrase, form).ratio()
    if a != phrase or b != form:
        ratio = max(ratio, SequenceMatcher(None, a, b).ratio())
    sk_a, sk_b = skeleton(a), skeleton(b)
    return ratio, bool(sk_a) and sk_a == sk_b


def propose(
    phrases: dict[str, _Phrase], known_names: list[KnownName], rejected: set[str] = frozenset(),
) -> list[dict]:
    """Proposals for `phrases` (`candidate_phrases`) against `known_names`; never a rewrite.

    A candidate qualifies at a ratio of at least PROPOSE_MIN_RATIO, or at PROPOSE_SKELETON_MIN_RATIO
    when the consonant skeletons match, and only for an entity with at least
    PROPOSE_MIN_OBSERVATIONS observations. Skeleton matches rank first, then the ratio, then the
    observations. At most PROPOSE_CANDIDATES per phrase. A rejected spelling is never proposed.
    Returns `[{heard, candidates: [{name, class, score}], at: [offsets]}]` in text order."""
    rejected_cf = {_norm(r) for r in rejected}
    eligible = [k for k in known_names if int(k.observations or 0) >= PROPOSE_MIN_OBSERVATIONS]
    proposals: list[dict] = []
    for key, phrase in phrases.items():
        if key in rejected_cf:
            continue
        best: dict[tuple[str, str], tuple[bool, float, int]] = {}
        for k in eligible:
            for form in _forms(k):
                if 2 * min(len(key), len(form)) / (len(key) + len(form)) < PROPOSE_SKELETON_MIN_RATIO:
                    continue
                ratio, sk = _score(key, form)
                if not (ratio >= PROPOSE_MIN_RATIO or (sk and ratio >= PROPOSE_SKELETON_MIN_RATIO)):
                    continue
                ident = (k.entity_class, k.name)
                rank = (sk, ratio, int(k.observations or 0))
                if ident not in best or rank > best[ident]:
                    best[ident] = rank
        if not best:
            continue
        ranked = sorted(best.items(), key=lambda kv: (kv[1], kv[0][1]), reverse=True)[:PROPOSE_CANDIDATES]
        proposals.append({
            "heard": phrase.text,
            "candidates": [{"name": name, "class": cls, "score": round(rank[1], 3)}
                           for (cls, name), rank in ranked],
            "at": sorted(phrase.at),
        })
    proposals.sort(key=lambda p: p["at"][0] if p["at"] else 0)
    return proposals

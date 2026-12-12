"""Clause citations found and classified by code (spec 2026-12-10 §8.3; plan P5b task 3).

Pure: no I/O, no LLM. `find` locates "Clause 12.3", "Clauses 3 and 4", "Schedule A" in a body,
`kind` says whether the citing sentence amends the cited part, `resolve` names the cited part's key.

Resolution order of `resolve`, first rule that applies:
1. an explicit document reference code just after the citation, introduced by of|to|in|under
   (+ optional "the"): that document (the citing document itself when the code is one of its own);
2. of|to|in|under "this <Word>": the citing document;
3. of|to|in|under "the <Capitalised word>" with no code: the single other document referenced in
   the citing document's opening, else unresolved;
4. no qualifier: the citing document when its own parts include the number, else the single other
   document referenced in its opening, else unresolved.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from artmind.document_entity import DOCUMENT_TYPE_WORDS, _normalise_reference, _reference_matches
from artmind.schema_validate import DEFAULT_CITATION_AMEND_PHRASES

REFERENCE_WINDOW = 80

#: Phrases that make a citation an amendment when they follow it in its sentence (lower case).
AMEND_PHRASES = DEFAULT_CITATION_AMEND_PHRASES

_NUMBER = r"(?:\d+(?:\.\d+)*|[A-Z](?![A-Za-z]))"
_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+")
_NUMBER_AT = re.compile(_NUMBER)
_QUALIFIER = re.compile(r"\s*(?:of|to|in|under)\s+(?:(?i:the)\s+|)", re.I)
_THIS = re.compile(r"\s*(?:of|to|in|under)\s+this\s+[A-Za-z]+", re.I)
_THE_WORD = re.compile(r"\s*(?:[Oo]f|[Tt]o|[Uu]nder)\s+[Tt]he\s+([A-Z][A-Za-z]*)(\s+[A-Z0-9])?")
_RANGE = re.compile(r"\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)*)")
_LIST_NUMBER = re.compile(r"\d+(?:\.\d+)*")
_SENTENCE_END = re.compile(r"[.!?](?:\s|$)|\n")
_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”')
_ABBREVIATIONS = frozenset({"e.g", "i.e", "etc", "no", "ltd", "inc", "plc", "vs", "cf", "approx", "co", "st", "nos"})
MAX_RANGE = 20


@dataclass(frozen=True)
class Citation:
    start: int            # span of the citation phrase in the body
    end: int
    word: str             # Clause | Section | Schedule | ... as written
    number: str           # "12.3", "2", "A"
    reference: str | None  # normalised document reference within REFERENCE_WINDOW after it
    #: how the citation names its document: "this" (of this Agreement), "the" (of the Agreement,
    #: a document-type word), "other" (of the Data Protection Act: named, not resolvable), None
    qualifier: str | None = None
    #: where the text `kind` reads stops: the start of the next citation outside this list (-1: none)
    limit: int = -1


def _word_pattern(words: list[str]) -> re.Pattern:
    alts = "|".join(re.escape(w) for w in sorted({w for w in words if w}, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z])((?i:{alts}))(?:(?i:e?s))?(?![A-Za-z])\s*(?={_NUMBER})")


def _expand(first: str, last: str) -> list[str] | None:
    if first.isdigit() and last.isdigit() and int(first) <= int(last) and int(last) - int(first) < MAX_RANGE:
        return [str(n) for n in range(int(first), int(last) + 1)]
    return None


def find(body: str, words: list[str], *, reference_window: int = REFERENCE_WINDOW) -> list[Citation]:
    """Every `<word> <number>` in `body`, one per number for plural lists ("Clauses 3 and 4",
    "Clauses 3-5": a range of plain integers up to 20 long is expanded, any other keeps its first)."""
    if not words or not body:
        return []
    out: list[Citation] = []
    group_starts: list[int] = []
    pos = 0
    pattern = _word_pattern(words)
    while (m := pattern.search(body, pos)) is not None:
        word = m.group(1)
        first = _NUMBER_AT.match(body, m.end())
        if first is None:
            pos = m.end()
            continue
        items: list[tuple[int, int, str]] = []
        end = first.end()
        numbers = [first.group()]
        if (rng := _RANGE.match(body, end)) is not None:
            numbers = _expand(first.group(), rng.group(1)) or numbers
            end = rng.end()
        items += [(first.start(), end, n) for n in numbers]
        while (sep := _SEPARATOR.match(body, end)) is not None:
            nxt = _LIST_NUMBER.match(body, sep.end())
            if nxt is None:
                break
            start, end = nxt.start(), nxt.end()
            numbers = [nxt.group()]
            if (rng := _RANGE.match(body, end)) is not None:
                numbers = _expand(nxt.group(), rng.group(1)) or numbers
                end = rng.end()
            items += [(start, end, n) for n in numbers]
        reference, qualifier = _qualifier(body, end, reference_window)
        group_starts.append(len(out))
        for i, (s, e, n) in enumerate(items):
            out.append(Citation(m.start() if i == 0 else s, e, word, n, reference, qualifier))
        pos = end
    # each group's `kind` text stops where the next group's citation begins
    for gi, gstart in enumerate(group_starts):
        gend = group_starts[gi + 1] if gi + 1 < len(group_starts) else len(out)
        limit = out[gend].start if gend < len(out) else -1
        for i in range(gstart, gend):
            out[i] = replace(out[i], limit=limit)
    return out


def _qualifier(body: str, end: int, window: int) -> tuple[str | None, str | None]:
    tail = body[end:end + window]
    q = _QUALIFIER.match(tail)
    if q is not None:
        for m in _reference_matches(tail[q.end():]):
            return _normalise_reference(m.group(1), m.group(3)), None
    if _THIS.match(tail):
        return None, "this"
    if (t := _THE_WORD.match(tail)) is not None:
        if t.group(1).casefold() in DOCUMENT_TYPE_WORDS and not t.group(2):
            return None, "the"
        return None, "other"
    return None, None


def _sentence_end(text: str) -> int:
    """Index where the sentence `text` starts ends: quoted spans are blanked, and an abbreviation's
    full stop ("e.g.", "Ltd.", "No.") does not end it."""
    masked = _QUOTED.sub(lambda m: " " * len(m.group()), text)
    for m in _SENTENCE_END.finditer(masked):
        if masked[m.start()] == ".":
            before = re.search(r"([A-Za-z]+(?:\.[A-Za-z]+)*)$", masked[:m.start()])
            if before and before.group(1).casefold() in _ABBREVIATIONS:
                continue
        return m.start()
    return len(text)


def kind(body: str, citation: Citation, phrases: tuple[str, ...] | list[str] = AMEND_PHRASES) -> str:
    """`AMENDS` when an amend phrase follows the citation in its sentence (up to the next citation
    outside its own list), else `REFERS_TO`."""
    stop = citation.limit if citation.limit >= 0 else len(body)
    rest = body[citation.end:stop]
    sentence = rest[:_sentence_end(rest)].casefold()
    return "AMENDS" if any(p.casefold() in sentence for p in phrases) else "REFERS_TO"


def resolve(
    citation: Citation, *, own_identity: str, own_references: set[str], own_numbers: set[str],
    opening_references: set[str],
) -> str | None:
    """The cited part's key `<document identity>#<number>`, or None when it cannot be told."""
    number = citation.number
    others = set(opening_references) - set(own_references)
    if citation.reference is not None:
        if citation.reference in own_references:
            return f"{own_identity}#{number}"
        return f"{citation.reference}#{number}"
    if citation.qualifier == "other":
        return None
    if citation.qualifier == "this":
        return f"{own_identity}#{number}"
    if citation.qualifier == "the":
        return f"{next(iter(others))}#{number}" if len(others) == 1 else None
    if number in own_numbers:
        return f"{own_identity}#{number}"
    return f"{next(iter(others))}#{number}" if len(others) == 1 else None

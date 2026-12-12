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
from dataclasses import dataclass

from artmind.document_entity import _normalise_reference, _reference_matches
from artmind.schema_validate import DEFAULT_CITATION_AMEND_PHRASES

REFERENCE_WINDOW = 80

#: Phrases that make a citation an amendment when they follow it in its sentence (lower case).
AMEND_PHRASES = DEFAULT_CITATION_AMEND_PHRASES

_NUMBER = r"(?:\d+(?:\.\d+)*|[A-Z](?![A-Za-z]))"
_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+")
_NUMBER_AT = re.compile(_NUMBER)
_QUALIFIER = re.compile(r"\s*(?:of|to|in|under)\s+(?:(?i:the)\s+|)", re.I)
_THIS = re.compile(r"\s*(?:of|to|in|under)\s+this\s+[A-Za-z]+", re.I)
_THE_WORD = re.compile(r"\s*(?:[Oo]f|[Tt]o|[Ii]n|[Uu]nder)\s+[Tt]he\s+[A-Z][A-Za-z]+")
_SENTENCE_END = re.compile(r"[.!?](?:\s|$)|\n")


@dataclass(frozen=True)
class Citation:
    start: int            # span of the citation phrase in the body
    end: int
    word: str             # Clause | Section | Schedule | ... as written
    number: str           # "12.3", "2", "A"
    reference: str | None  # normalised document reference within REFERENCE_WINDOW after it
    qualifier: str | None = None  # "this" | "the" | None: how the citation names its document


def _word_pattern(words: list[str]) -> re.Pattern:
    alts = "|".join(re.escape(w) for w in sorted({w for w in words if w}, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z])((?i:{alts}))(?:(?i:e?s))?(?![A-Za-z])\s*(?={_NUMBER})")


def find(body: str, words: list[str], *, reference_window: int = REFERENCE_WINDOW) -> list[Citation]:
    """Every `<word> <number>` in `body`, one per number for plural lists ("Clauses 3 and 4")."""
    if not words or not body:
        return []
    out: list[Citation] = []
    pos = 0
    pattern = _word_pattern(words)
    while (m := pattern.search(body, pos)) is not None:
        word = m.group(1)
        spans: list[tuple[int, int]] = []
        first = _NUMBER_AT.match(body, m.end())
        if first is None:
            pos = m.end()
            continue
        spans.append((first.start(), first.end()))
        end = first.end()
        while (sep := _SEPARATOR.match(body, end)) is not None:
            nxt = re.compile(r"\d+(?:\.\d+)*").match(body, sep.end())
            if nxt is None:
                break
            spans.append((nxt.start(), nxt.end()))
            end = nxt.end()
        reference, qualifier = _qualifier(body, end, reference_window)
        for i, (s, e) in enumerate(spans):
            out.append(Citation(m.start() if i == 0 else s, e, word, body[s:e], reference, qualifier))
        pos = end
    return out


def _qualifier(body: str, end: int, window: int) -> tuple[str | None, str | None]:
    tail = body[end:end + window]
    q = _QUALIFIER.match(tail)
    if q is not None:
        for m in _reference_matches(tail[q.end():]):
            return _normalise_reference(m.group(1), m.group(3)), None
    if _THIS.match(tail):
        return None, "this"
    if _THE_WORD.match(tail):
        return None, "the"
    return None, None


def kind(body: str, citation: Citation, phrases: tuple[str, ...] | list[str] = AMEND_PHRASES) -> str:
    """`AMENDS` when an amend phrase follows the citation in its sentence, else `REFERS_TO`."""
    rest = body[citation.end:]
    stop = _SENTENCE_END.search(rest)
    sentence = (rest[:stop.start()] if stop else rest).casefold()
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
    if citation.qualifier == "this":
        return f"{own_identity}#{number}"
    if citation.qualifier == "the":
        return f"{next(iter(others))}#{number}" if len(others) == 1 else None
    if number in own_numbers:
        return f"{own_identity}#{number}"
    return f"{next(iter(others))}#{number}" if len(others) == 1 else None

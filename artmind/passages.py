"""Passages: the retrieval unit under a DocChunk (spec 2026-10-31 §2.1).

A DocChunk (~6000 chars) is the extraction and provenance unit; its passages
(~1200 chars) carry every text-retrieval vector. `split` is a pure function of
the chunk text and `split_key()`, so every machine derives identical passages.
Passages follow the chunk's structure tree when it has one (`artmind.structure`),
else the plain cut. No I/O, no Neo4j, no embedding calls.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from artmind import structure
from artmind.md_tables import reattach_table_headers

#: Bump whenever the splitting rules change; passages cut under another
#: version are rebuilt by the sweep (`_split_key` on each passage).
#: 2: cuts follow the structure tree (spec 2026-12-10 §6.2)
SPLIT_VERSION = 2
DEFAULT_CHARS = 1200
OVERLAP_CHARS = 150

_SENTENCE_END = re.compile(r"[.!?][\"')\]]?\s")


@dataclass(frozen=True)
class Passage:
    seq: int          # 1-based
    char_start: int   # offset in the parent chunk's text
    char_end: int
    text: str         # chunk_text[char_start:char_end], with a table header reattached when cut mid-table
    path: str | None = None        # the structure path (within the chunk) of the node it starts in
    number: str | None = None      # the number of the innermost numbered section it starts in
    numbers: tuple[str, ...] = ()  # that number, then every numbered section starting inside it


def passage_chars() -> int:
    from utils.functions import load_env

    try:
        value = int(load_env().get("ARTMIND_KG_PASSAGE_CHARS", DEFAULT_CHARS))
    except (TypeError, ValueError):
        return DEFAULT_CHARS
    return max(value, 2 * OVERLAP_CHARS)


def split_key() -> str:
    """What a passage was cut under: the rules' version and the target size."""
    return f"{SPLIT_VERSION}:{passage_chars()}"


def passage_id(chunk_id: str, seq: int) -> str:
    return f"{chunk_id}_p{seq:02d}"


def _cut(text: str, start: int, hard_end: int) -> int:
    """Best end in the second half of [start, hard_end): paragraph, line, sentence, word.
    A line break ranks above a sentence so table rows and list items stay whole."""
    lo = start + (hard_end - start) // 2
    window = text[lo:hard_end]
    i = window.rfind("\n\n")
    if i != -1:
        return lo + i + 2
    i = window.rfind("\n")
    if i != -1:
        return lo + i + 1
    last = None
    for m in _SENTENCE_END.finditer(window):
        last = m
    if last is not None:
        return lo + last.end()
    i = max(window.rfind(" "), window.rfind("\n"))
    if i != -1:
        return lo + i + 1
    return hard_end


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _next_start(text: str, start: int, end: int) -> int:
    """Start of the next passage, up to OVERLAP_CHARS before `end`: at a line start
    when the overlap holds one (a table row, so its header can be reattached), else
    at a word start."""
    s = max(end - OVERLAP_CHARS, start + 1)
    nl = text.find("\n", s, end)
    if nl != -1:
        return nl + 1
    while s < end and not text[s - 1].isspace():
        s += 1
    return s


def _plain_spans(chunk_text: str, target: int) -> list[tuple[int, int]]:
    """The plain cut: windows of `target` ending at a paragraph, line, sentence or word, with overlap."""
    n = len(chunk_text)
    spans: list[tuple[int, int]] = []
    start = 0
    while start < n:
        hard_end = min(start + target, n)
        end = n if hard_end == n else _cut(chunk_text, start, hard_end)
        s, e = _trim(chunk_text, start, end)
        if e > s:
            spans.append((s, e))
        if end >= n:
            break
        start = _next_start(chunk_text, start, end)
    return spans


#: Node kinds a passage may start at (spec 2026-12-10 §6.2); items and rows stay inside their list
#: or table, and `_cut` already prefers line breaks there.
_BOUNDARY_KINDS = (structure.SECTION, structure.NUMBERED, structure.TITLED_LIST, structure.TITLED_ITEM,
                   structure.TABLE)


def _structured_spans(chunk_text: str, target: int, nodes) -> list[tuple[int, int]]:
    """Cut at node starts; pack consecutive pieces while they fit `target`; split a piece longer
    than `target` the plain way."""
    starts = sorted({n.start for n in nodes if n.kind in _BOUNDARY_KINDS} | {0})
    bounds = starts + [len(chunk_text)]
    pieces = [(a, b) for a, b in zip(bounds, bounds[1:]) if chunk_text[a:b].strip()]
    spans: list[tuple[int, int]] = []
    current: tuple[int, int] | None = None
    for a, b in pieces:
        if _trim(chunk_text, a, b)[1] - _trim(chunk_text, a, b)[0] > target:
            if current:
                spans.append(current)
                current = None
            spans.extend((a + s, a + e) for s, e in _plain_spans(chunk_text[a:b], target))
            continue
        if current and _trim(chunk_text, current[0], b)[1] - _trim(chunk_text, current[0], b)[0] <= target:
            current = (current[0], b)
        else:
            if current:
                spans.append(current)
            current = (a, b)
    if current:
        spans.append(current)
    trimmed = (_trim(chunk_text, s, e) for s, e in spans)
    return [(s, e) for s, e in trimmed if e > s]


def _section_of(nodes, start: int, end: int) -> tuple[str | None, str | None, tuple[str, ...]]:
    """(path, number, numbers) of a passage spanning [start, end)."""
    enclosing = [n for n in nodes if n.start <= start < n.end]
    path = next((n.path for n in reversed(enclosing) if n.path), None)
    numbered = [n for n in enclosing if n.kind == structure.NUMBERED]
    number = numbered[-1].number if numbered else None
    numbers = [number] if number else []
    numbers += [n.number for n in nodes
                if n.kind == structure.NUMBERED and start <= n.start < end and n.number not in numbers]
    return path, number, tuple(numbers)


def _split_plain(chunk_text: str, target: int) -> list[Passage]:
    spans = _plain_spans(chunk_text, target)
    texts = reattach_table_headers([chunk_text[s:e] for s, e in spans])
    return [Passage(i, s, e, t) for i, ((s, e), t) in enumerate(zip(spans, texts), start=1)]


def split(chunk_text: str, chars: int | None = None) -> list[Passage]:
    """The chunk's passages: along its structure tree when it has one (spec 2026-12-10 §6.2),
    else the plain cut."""
    target = chars or passage_chars()
    nodes = structure.parse(chunk_text)
    if not any(n.kind in _BOUNDARY_KINDS for n in nodes):
        return _split_plain(chunk_text, target)
    spans = _structured_spans(chunk_text, target, nodes)
    texts = reattach_table_headers([chunk_text[s:e] for s, e in spans])
    return [Passage(i, s, e, t, *_section_of(nodes, s, e))
            for i, ((s, e), t) in enumerate(zip(spans, texts), start=1)]


def embedding_text(text: str) -> str:
    """The text a passage is embedded as (before the model's task prefix): the text
    alone. `context` (title > header path) is kept for display only -- prepended, it
    is shared by every passage of a document and repeats the heading the text
    already opens with, so siblings embed alike and the one holding the answer
    loses rank (banking_corpus retrieval eval, 2026-11-01)."""
    return text


# The chunk's date fields every passage copies (spec 2026-11-15 §5.1), with `_valid_to_by`:
# a passage re-split from a chunk a supersession closed is closed by the same record (§7.2).
PASSAGE_DATE_KEYS = ("_valid_from", "_valid_to", "_valid_to_by", "_valid_precision", "_doc_valid_from",
                     "_doc_valid_to")


def passage_rows(chunk: dict, title: str | None) -> list[dict]:
    """One chunk's passages as write rows for `passage_store.write_chunk_passages`."""
    context = " > ".join(p for p in (title, chunk.get("header_path")) if p)
    key = split_key()
    rows = []
    for p in split(chunk.get("text") or ""):
        pid = passage_id(chunk["id"], p.seq)
        props = {
            "id": pid, "chunk_id": chunk["id"], "doc_id": chunk.get("doc_id"),
            "_domain": chunk.get("_domain"), "seq": p.seq,
            "char_start": p.char_start, "char_end": p.char_end, "text": p.text,
            "context": context, "_split_key": key,
        }
        for field in PASSAGE_DATE_KEYS:
            if chunk.get(field) is not None:
                props[field] = chunk[field]
        if p.path:
            props["section_path"] = p.path
        if p.number:
            props["section_number"] = p.number
        if p.numbers:
            props["section_numbers"] = list(p.numbers)
        rows.append({"id": pid, "chunk_id": chunk["id"], "props": props})
    return rows

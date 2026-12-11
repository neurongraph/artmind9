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
#: 2: cuts follow the structure tree (spec 2026-12-10 §6.2). Part of `split_key()` beside
#: `structure.STRUCTURE_VERSION`.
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
    """What a passage was cut under: the splitting rules' and the structure parser's versions, and
    the target size (a parser change moves node boundaries, so it re-cuts too)."""
    return f"{SPLIT_VERSION}.{structure.STRUCTURE_VERSION}:{passage_chars()}"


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


def _trimmed_len(text: str, start: int, end: int) -> int:
    s, e = _trim(text, start, end)
    return e - s


def _widest_by_start(nodes: list[structure.Node]) -> dict[int, int]:
    """For each position a boundary node starts at, the end of the widest one."""
    widest: dict[int, int] = {}
    for n in nodes:
        if n.kind in _BOUNDARY_KINDS:
            widest[n.start] = max(widest.get(n.start, 0), n.end)
    return widest


def _node_holds(text: str, widest: dict[int, int], start: int, end: int) -> bool:
    """Does the widest node starting at `start` reach the end of the piece ending at `end`?
    Node ends are trimmed and piece ends are not, so compare with the trimmed end."""
    return widest.get(start, 0) >= _trim(text, start, end)[1]


def _units(text: str, target: int, widest: dict[int, int]) -> list[tuple[int, int, bool]]:
    """The pieces between node starts as (start, end, opens): where the widest node starting at a
    piece fits `target` the unit is that whole node (never split); `opens` marks a unit that only
    begins a node too big to fit."""
    bounds = sorted(set(widest) | {0}) + [len(text)]
    units: list[tuple[int, int, bool]] = []
    skip_to = 0
    for a, b in zip(bounds, bounds[1:]):
        if a < skip_to or not text[a:b].strip():
            continue
        node_end = widest.get(a, 0)
        end = b
        if node_end > b and _trimmed_len(text, a, node_end) <= target:
            end = node_end
            skip_to = node_end
        units.append((a, end, node_end > end))
    return units


def _short_lead(length: int, target: int) -> bool:
    """Is `length` chars of text before a unit only a lead-in (a heading and its label lines)? At
    most a quarter of `target`, so a plain cut that starts there still reaches into the unit."""
    return length <= target // 4


def _structured_spans(text: str, target: int, nodes: list[structure.Node]) -> list[tuple[int, int]]:
    """Cut at node starts and pack by node: a unit (see `_units`) starts a new passage when it does
    not fit beside the passage being built. A unit longer than `target` is split the plain way,
    from the start of the heading that opened it when that is in the passage being built and only a
    short lead-in (`_short_lead`, so the heading leads the first plain passage); its last fragment
    may take following small pieces."""
    widest = _widest_by_start(nodes)
    spans: list[tuple[int, int]] = []
    current: tuple[int, int] | None = None
    #: start of the outermost node, opened in `current`, that is too big to fit
    lead: int | None = None
    for a, end, opens in _units(text, target, widest):
        if _trimmed_len(text, a, end) > target:
            begin = a
            if current:
                if _node_holds(text, widest, current[0], end) and _short_lead(a - current[0], target):
                    begin = current[0]       # the heading travels with the long piece
                elif (lead is not None and lead > current[0] and _node_holds(text, widest, lead, end)
                      and _short_lead(a - lead, target)):
                    begin = lead
                    spans.append((current[0], lead))
                else:
                    spans.append(current)
            plain = [(begin + s, begin + e) for s, e in _plain_spans(text[begin:end], target)]
            spans.extend(plain[:-1])
            current, lead = (plain[-1] if plain else None), None
        elif current and _trimmed_len(text, current[0], end) <= target:
            current = (current[0], end)
            if not (lead is not None and a < widest.get(lead, 0) and _short_lead(a - lead, target)):
                lead = a if opens else None
        else:
            begin = a
            if current:
                if lead is not None and lead > current[0] and _trimmed_len(text, lead, end) <= target:
                    begin = lead             # the lead-in goes on with the node it opens
                    spans.append((current[0], lead))
                else:
                    spans.append(current)
            current = (begin, end)
            lead = begin if (opens or (begin < a and a < widest.get(begin, 0))) else None
    if current:
        spans.append(current)
    trimmed = (_trim(text, s, e) for s, e in spans)
    return [(s, e) for s, e in trimmed if e > s]


def _section_of(nodes: list[structure.Node], start: int, end: int
                ) -> tuple[str | None, str | None, tuple[str, ...]]:
    """(path, number, numbers) of a passage spanning [start, end): the path and number of the
    node it starts in (the innermost with a path / the innermost numbered one; None before the
    first heading), and `numbers` = that number then every numbered section starting inside the
    passage, so a later sibling packed into it is found by number but never sets `number`.
    Relies on `structure.parse` order (outer before inner)."""
    enclosing = [n for n in nodes if n.start <= start < n.end]
    path = next((n.path for n in reversed(enclosing) if n.path), None)
    numbered = [n for n in enclosing if n.kind == structure.NUMBERED]
    number = numbered[-1].number if numbered else None
    numbers = [number] if number else []
    numbers += [n.number for n in nodes
                if n.kind == structure.NUMBERED and start <= n.start < end and n.number not in numbers]
    return path, number, tuple(numbers)


def _split_plain(chunk_text: str, target: int) -> list[Passage]:
    """Passages from the plain cut alone, with no section fields (text without structure)."""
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


_HEADER_SEP = re.compile(r"\s+>\s+")


_MD_HEADING = re.compile(r"\s*#{1,6}[ \t]")


def _norm_label(text: str | None) -> str:
    """A heading label compared loosely: lowercase, markdown emphasis and every non-alphanumeric
    character dropped (`12. Liability`, `**12 Liability**` and `12 Liability` agree)."""
    return re.sub(r"[\W_]+", "", (text or "").casefold())


def _header_prefix(chunk_text: str, header_path: str | None, nodes: list[structure.Node]) -> list[str]:
    """The breadcrumb elements above what the chunk's own structure paths already say. header_path
    joins only the h1-h4 headings present, so levels cannot index it; elements are matched to the
    chunk's own headings by normalised label (number + title, or the title alone). The prefix is the
    elements before the first one that names an in-chunk heading. With no match: a chunk that does
    not open with a heading is a char-split piece of one header document, so the whole header_path is
    the section it continues; one that opens with a heading starts at its deepest element, so all
    but the last."""
    elements = [e for e in _HEADER_SEP.split(header_path or "") if e]
    names = {_norm_label(x) for n in nodes if n.kind in structure.PATH_KINDS for x in (n.label(), n.title)} - {""}
    for i, element in enumerate(elements):
        if _norm_label(element) in names:
            return elements[:i]
    return elements[:-1] if _MD_HEADING.match(chunk_text) else elements


def _section_paths(nodes: list[structure.Node], p: Passage, prefix: list[str]) -> list[str]:
    """The path the passage starts in and that of every heading-type node starting inside it, each
    behind the chunk's header prefix, joined by one separator (so `--path` finds a section packed
    into a passage with others without every passage of the chunk matching the first one)."""
    # A passage before the chunk's first heading continues the section the header_path names.
    paths = [p.path] if p.path else ([structure.PATH_SEP.join(prefix)] if prefix else [])
    paths += [n.path for n in nodes
              if n.kind in structure.PATH_KINDS and n.path and p.char_start <= n.start < p.char_end]
    out: list[str] = []
    for i, path in enumerate(paths):
        full = path if (i == 0 and not p.path) else structure.PATH_SEP.join([*prefix, path])
        if full not in out:
            out.append(full)
    return out


def passage_rows(chunk: dict, title: str | None) -> list[dict]:
    """One chunk's passages as write rows for `passage_store.write_chunk_passages`."""
    context = " > ".join(p for p in (title, chunk.get("header_path")) if p)
    key = split_key()
    rows = []
    text = chunk.get("text") or ""
    nodes = structure.parse(text)
    prefix = _header_prefix(text, chunk.get("header_path"), nodes)
    for p in split(text):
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
        section_paths = _section_paths(nodes, p, prefix)
        if section_paths:
            props["section_paths"] = section_paths
        rows.append({"id": pid, "chunk_id": chunk["id"], "props": props})
    return rows

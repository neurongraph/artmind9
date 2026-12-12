"""Part candidates from the structure tree (spec 2026-12-10 §6.5 items 1 and 3). Pure."""
from __future__ import annotations

import re
from dataclasses import dataclass

from artmind.structure import ITEM, NUMBERED, ROW, SECTION, TITLED_ITEM, TITLED_LIST, Node

#: A part's name is at most this many words when taken from its text.
MAX_NAME_WORDS = 12
_MARKER = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


@dataclass(frozen=True)
class Candidate:
    n: int              # 1-based, document order
    node_id: int        # structure.Node.id
    kind: str           # numbered_section | section | titled_list | titled_item | item | row
    start: int
    end: int
    number: str | None
    title: str | None
    path: str
    name: str           # computed by part_name


def _leading_phrase(text: str) -> str:
    line = next((ln for ln in text.splitlines() if ln.strip()), "").strip()
    m = _SENTENCE_END.search(line)
    if m:
        line = line[:m.start()]
    return line.strip()


def part_name(node: Node, body: str) -> str:
    """The node's title; else its leading phrase (to the first sentence end, list marker and
    number stripped, at most 12 words); a row without a title has its first non-empty cell."""
    if node.title:
        title = node.title.replace("**", "").replace("__", "").strip().rstrip(":").strip()
        if title:
            return title
    text = body[node.start:node.end].strip()
    if node.kind == ROW:
        cells = [c.strip() for c in text.strip("|").split("|")]
        return next((c for c in cells if c), "")
    if node.kind == ITEM:
        text = _MARKER.sub("", text, count=1)
    elif node.number and text.startswith(node.number):
        text = text[len(node.number):].lstrip(" \t.)")
    text = text.replace("**", "").replace("__", "")
    return " ".join(_leading_phrase(text).split()[:MAX_NAME_WORDS])


def _inside_titled_list(node: Node, by_id: dict[int, Node]) -> bool:
    parent = by_id.get(node.parent) if node.parent is not None else None
    while parent is not None:
        if parent.kind == TITLED_LIST:
            return True
        parent = by_id.get(parent.parent) if parent.parent is not None else None
    return False


def candidates(nodes: list[Node], body: str) -> list[Candidate]:
    """Every numbered section, section, titled list, titled item and table row, and every item
    not inside a titled list (a titled list is one candidate; its items become its members).
    A heading that introduces a titled list is skipped: the list covers the same text. Tables
    are not candidates, their rows are. Document order."""
    by_id = {n.id: n for n in nodes}
    intro_spans = {(n.start, n.end) for n in nodes if n.kind == TITLED_LIST and n.parent is not None
                   and by_id[n.parent].kind in (SECTION, NUMBERED)
                   and (by_id[n.parent].start, by_id[n.parent].end) == (n.start, n.end)}
    out: list[Candidate] = []
    for node in nodes:
        if node.kind not in (NUMBERED, SECTION, TITLED_LIST, TITLED_ITEM, ITEM, ROW):
            continue
        if node.kind == ITEM and _inside_titled_list(node, by_id):
            continue
        if node.kind in (NUMBERED, SECTION) and (node.start, node.end) in intro_spans:
            continue
        out.append(Candidate(len(out) + 1, node.id, node.kind, node.start, node.end, node.number,
                             node.title, node.path, part_name(node, body)))
    return out


def chunk_for(start: int, chunks: list[dict]) -> dict | None:
    """The chunk whose `[char_start, char_end)` holds `start`; None when none does."""
    for chunk in chunks:
        lo, hi = chunk.get("char_start"), chunk.get("char_end")
        if isinstance(lo, int) and isinstance(hi, int) and lo <= start < hi:
            return chunk
    return None

"""The structure tree of a markdown body (spec 2026-12-10 §6.2).

One deterministic pass over a document's markdown body: sections (headings), numbered sections
(a heading with a leading number, or a plain line opening with a multi-part clause number such as
`12.3`, or a short plain `1. DEFINITIONS` line followed by `1.1` clauses), titled lists (a heading or a line ending in `:` directly followed by list items), titled
items (a list item or paragraph opening with a bold title), items, tables and their rows. Each node
records its kind, span in the text, number, title, parent and path. No text is stored: the body
holds it. Pure: no I/O, no LLM.

Callers pass the markdown body (a leading YAML front-matter block and fenced code are skipped;
offsets still refer to the text given). An ordered-list line is a numbered section only when it reads
as a short title and `N.<k>` clauses follow it before the next ordered-list line; any other
numbered list stays a list.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

#: Bump whenever the recognition rules change; a reader (plans P3/P5) must rebuild a
#: `structure.json` staged under another version.
STRUCTURE_VERSION = 2

#: The staging file holding a document's tree, beside `chunks.json` (spec 2026-12-10 §6.2).
STRUCTURE_FILE = "structure.json"

SECTION, NUMBERED, TITLED_LIST, TITLED_ITEM, ITEM, TABLE, ROW = (
    "section", "numbered_section", "titled_list", "titled_item", "item", "table", "row")
#: Kinds that carry a label into a node's path.
PATH_KINDS = (SECTION, NUMBERED, TITLED_LIST, TITLED_ITEM)
PATH_SEP = " › "

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_LIST = re.compile(r"^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$")
_CLAUSE = re.compile(r"^(\d{1,3}(?:\.\d{1,3})+)\.?[ \t]+(?=[A-Z(\"\u201c])(\S.*)$")
_LEADING_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?[ \t]+(\S.*)$")
_TABLE = re.compile(r"^[ \t]*\|")
_TABLE_RULE = re.compile(r"^[ \t]*\|?[ \t]*:?-{3,}")
_BOLD_TITLE = re.compile(r"^\*\*(.+?)\*\*[ \t]*[.:\-–—]?")
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_FRONT_MATTER_KEY = re.compile(r"^[A-Za-z_][\w-]*:")
_BREAK = re.compile(r"^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$")
#: A wholly bold single line is a title when it has at most this many words, or ends in `:` or `?`.
MAX_BARE_TITLE_WORDS = 8


@dataclass(frozen=True)
class Node:
    id: int                 # 1-based, document order
    kind: str
    start: int              # span in the body: body[start:end]
    end: int
    parent: int | None
    number: str | None
    title: str | None
    path: str               # labels of the path-carrying ancestors and itself, joined by PATH_SEP

    def label(self) -> str:
        """The node's number and title, as shown in a path."""
        return _label(self.number, self.title)


@dataclass
class _Line:
    start: int
    end: int                # end of the line's text, newline excluded
    text: str


def _label(number: str | None, title: str | None) -> str:
    return " ".join(p for p in (number, title) if p)


def _is_list(text: str) -> bool:
    return bool(_LIST.match(text)) and not _BREAK.match(text)


def _lines(body: str) -> list[_Line]:
    out, pos = [], 0
    for raw in body.split("\n"):
        out.append(_Line(pos, pos + len(raw), raw))
        pos += len(raw) + 1
    return out


def _clean_title(text: str) -> str:
    """A title without emphasis markers inside it."""
    return re.sub(r"\*\*|__", "", text).strip()


def _bold_title(text: str) -> str | None:
    m = _BOLD_TITLE.match(text.strip())
    if not m:
        return None
    return _clean_title(m.group(1).strip().rstrip(".:")) or None


def _wholly_bold(text: str) -> bool:
    stripped = text.strip()
    m = _BOLD_TITLE.match(stripped)
    return bool(m) and not stripped[m.end():].strip()


def _bare_paragraph_title(text: str, single_line: bool) -> str | None:
    """Title of a paragraph opening with bold. A wholly bold single line is a title only when it
    is short or ends in a colon or question mark inside the bold (a long bold sentence is prose)."""
    m = _BOLD_TITLE.match(text.strip())
    title = _bold_title(text)
    if not m or not title:
        return None
    if single_line and _wholly_bold(text):
        inner = m.group(1).strip()
        if len(inner.split()) > MAX_BARE_TITLE_WORDS and not inner.endswith((":", "?")):
            return None
    return title


def _fence_end(lines: list["_Line"], i: int) -> int:
    """Index of the line closing the fence opened at line `i` (the last line when never closed):
    the same character repeated at least as many times, nothing else. An unclosed indented fence
    ends before the first non-blank line indented less than it (it ends with its list item)."""
    run = _FENCE.match(lines[i].text).group(1)
    opening_indent = _indent(lines[i].text)
    for j in range(i + 1, len(lines)):
        closing = lines[j].text.strip()
        if closing and set(closing) == {run[0]} and len(closing) >= len(run):
            return j
        if opening_indent and closing and _indent(lines[j].text) < opening_indent:
            return j - 1
    return len(lines) - 1


def _skip_fence(lines: list["_Line"], i: int) -> int:
    """Index after the fenced block opening at line `i`."""
    return _fence_end(lines, i) + 1


def _trim_end(body: str, start: int, end: int) -> int:
    while end > start and body[end - 1].isspace():
        end -= 1
    return end


def parse(body: str) -> list[Node]:
    """The body's structure nodes in document order."""
    lines = _lines(body)
    raw: list[dict] = []   # {kind, start, end, rank, number, title, indent}
    containers: list[dict] = []
    i, n = 0, len(lines)
    if lines[0].text.rstrip() == "---" and n > 1 and _FRONT_MATTER_KEY.match(lines[1].text):  # YAML front matter
        for j in range(1, n):
            if lines[j].text.rstrip() == "---":
                i = j + 1
                break
    while i < n:
        line = lines[i]
        text = line.text
        if not text.strip():
            i += 1
            continue
        if _FENCE.match(text):
            i = _skip_fence(lines, i)
            continue
        heading = _HEADING.match(text)
        if heading:
            level = len(heading.group(1))
            label = heading.group(2).strip()
            num = _LEADING_NUMBER.match(label)
            number, title = (num.group(1), num.group(2).strip()) if num else (None, label or None)
            node = {"kind": NUMBERED if number else SECTION, "start": line.start, "rank": level,
                    "number": number, "title": title}
            raw.append(node)
            containers.append(node)
            nxt = _next_nonblank(lines, i + 1)
            if nxt is not None and _is_list(lines[nxt].text) and not _titled_clause_opener(lines, nxt):
                end_idx = _list_block_end(lines, nxt)
                raw.append({"kind": TITLED_LIST, "start": line.start, "end": lines[end_idx].end,
                            "number": number, "title": title, "intro": True})
                _add_list(raw, lines, nxt, end_idx)
                i = end_idx + 1
                continue
            i += 1
            continue
        if _TABLE.match(text):
            j = i
            while j + 1 < n and _TABLE.match(lines[j + 1].text):
                j += 1
            raw.append({"kind": TABLE, "start": line.start, "end": lines[j].end, "number": None, "title": None})
            for k in range(i, j + 1):
                row_text = lines[k].text
                if k == i or _TABLE_RULE.match(row_text):
                    continue   # header row and rule
                cells = [c.strip() for c in row_text.strip().strip("|").split("|")]
                raw.append({"kind": ROW, "start": lines[k].start, "end": lines[k].end, "number": None,
                            "title": next((c for c in cells if c), None)})
            i = j + 1
            continue
        opener = _titled_clause_opener(lines, i)
        if opener:
            node = {"kind": NUMBERED, "start": line.start, "rank": 7,
                    "number": opener[0], "title": opener[1], "opener": True}
            raw.append(node)
            containers.append(node)
            i += 1
            continue
        if _is_list(text):
            end_idx = _list_block_end(lines, i)
            _add_list(raw, lines, i, end_idx)
            i = end_idx + 1
            continue
        clause = _CLAUSE.match(text)
        if clause:
            node = {"kind": NUMBERED, "start": line.start, "rank": 6 + clause.group(1).count(".") + 1,
                    "number": clause.group(1), "title": None}
            raw.append(node)
            containers.append(node)
            i += 1
            continue
        # a paragraph: up to the next blank line or structural line
        j = i
        while j + 1 < n and lines[j + 1].text.strip() and not _starts_block(lines[j + 1].text):
            j += 1
        nxt = _next_nonblank(lines, j + 1)
        bare = text.strip().strip("*_").strip()     # a bold label before a list is a title too
        wholly = _wholly_bold(text)
        if ((bare.endswith(":") or wholly) and j == i and nxt is not None and _is_list(lines[nxt].text)
                and not _titled_clause_opener(lines, nxt)):
            end_idx = _list_block_end(lines, nxt)
            raw.append({"kind": TITLED_LIST, "start": line.start, "end": lines[end_idx].end, "number": None,
                        "title": _clean_title(bare.rstrip(".:" if wholly else ":")) or None})
            _add_list(raw, lines, nxt, end_idx)
            i = end_idx + 1
            continue
        title = _bare_paragraph_title(text, j == i)
        if title:
            raw.append({"kind": TITLED_ITEM, "start": line.start, "end": lines[j].end, "number": None,
                        "title": title})
        i = j + 1

    # container ends: the next container of the same or a higher rank, else the body's end
    for k, node in enumerate(containers):
        end = len(body)
        for m in range(k + 1, len(containers)):
            other = containers[m]
            closes = (other.get("opener") and node["kind"] == NUMBERED and node["number"]
                      and "." not in node["number"] and not node.get("opener"))
            if other["rank"] <= node["rank"] or closes:
                end = containers[m]["start"]
                break
        node["end"] = end

    raw.sort(key=lambda r: (r["start"], -(r["end"] - r["start"])))
    nodes: list[Node] = []
    stack: list[Node] = []
    for idx, r in enumerate(raw, start=1):
        start, end = r["start"], _trim_end(body, r["start"], r["end"])
        while stack and not _contains(stack[-1], start, end, bool(r.get("intro"))):
            stack.pop()
        parent = stack[-1] if stack else None
        label = _label(r.get("number"), r.get("title"))
        parent_path = parent.path if parent else ""
        path = parent_path
        if r["kind"] in PATH_KINDS and label and not r.get("intro"):
            path = f"{parent_path}{PATH_SEP}{label}" if parent_path else label
        node = Node(idx, r["kind"], start, end, parent.id if parent else None, r.get("number"),
                    r.get("title"), path)
        nodes.append(node)
        stack.append(node)
    return nodes


def _contains(parent: Node, start: int, end: int, intro: bool) -> bool:
    """Whether `parent` is the parent of a node spanning start:end. An equal span nests only for the
    titled list a heading introduces: it covers the same text as the heading's own node."""
    if (parent.start, parent.end) == (start, end):
        return intro
    return parent.start <= start and end <= parent.end


_ORDERED = re.compile(r"^(\d{1,3})[.)][ \t]+(\S.*)$")
_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}


def _title_like(text: str) -> str | None:
    """The title a short ordered-list line reads as (`DEFINITIONS`, `Cap on Liability`), else None.
    At most MAX_BARE_TITLE_WORDS words; no `.`, `;` or `:` before the end. A line ending in `.` is a
    title only when each of its content words is capitalised (a sentence is not)."""
    t = _clean_title(text)
    ended = t.endswith(".")
    t = t.rstrip(".").strip()
    words = t.split()
    if not t or len(words) > MAX_BARE_TITLE_WORDS or any(c in t for c in ".;:"):
        return None
    if ended and any(w.lower() not in _SMALL_WORDS and not (w[0].isupper() or w[0].isdigit()) for w in words):
        return None
    return t


def _titled_clause_opener(lines: list[_Line], i: int) -> tuple[str, str] | None:
    """(number, title) when line `i` is an unindented `N.` / `N)` line with a short title followed,
    before the next ordered-list line, by a clause numbered `N.<k>`."""
    m = _ORDERED.match(lines[i].text)
    if not m or _BREAK.match(lines[i].text):
        return None
    title = _title_like(m.group(2))
    if not title:
        return None
    number = str(int(m.group(1)))
    for j in range(i + 1, len(lines)):
        text = lines[j].text
        if _ORDERED.match(text):
            return None
        c = _CLAUSE.match(text)
        if c and c.group(1).split(".")[0] == number:
            return number, title
    return None


def _starts_block(text: str) -> bool:
    return bool(_HEADING.match(text) or _TABLE.match(text) or _is_list(text) or _CLAUSE.match(text)
                or _FENCE.match(text))


def _next_nonblank(lines: list[_Line], i: int) -> int | None:
    while i < len(lines):
        if lines[i].text.strip():
            return i
        i += 1
    return None


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip(" \t"))


def _list_block_end(lines: list[_Line], i: int) -> int:
    """Index of the last line of the list block starting at line `i`: list lines, their indented
    continuations, and blank lines between them."""
    last = i
    j = i + 1
    while j < len(lines):
        text = lines[j].text
        if not text.strip():
            nxt = _next_nonblank(lines, j)
            if nxt is None or not (_is_list(lines[nxt].text) or _indent(lines[nxt].text) > 0):
                break
            j = nxt
            continue
        if _FENCE.match(text):
            if _indent(text) == 0:
                break
            last = j = _fence_end(lines, j)     # an indented fence stays with its list item
            j += 1
            continue
        if _titled_clause_opener(lines, j):
            break
        if _is_list(text) or (_indent(text) > 0 and not _HEADING.match(text)):
            last = j
            j += 1
            continue
        break
    return last


def _add_list(raw: list[dict], lines: list[_Line], first: int, last: int) -> None:
    items = []
    k = first
    while k <= last:
        if _FENCE.match(lines[k].text):
            k = _fence_end(lines, k) + 1      # list-looking lines inside code are not items
            continue
        m = _LIST.match(lines[k].text)
        if m and not _BREAK.match(lines[k].text):
            items.append((k, _indent(lines[k].text), m.group(2), m.group(3)))
        k += 1
    for pos, (k, indent, marker, rest) in enumerate(items):
        end_line = last
        for k2, indent2, _, _ in items[pos + 1:]:
            if indent2 <= indent:
                end_line = k2 - 1
                break
        title = _bold_title(rest)
        number = marker.rstrip(".)") if marker[0].isdigit() else None
        raw.append({"kind": TITLED_ITEM if title else ITEM, "start": lines[k].start + indent,
                    "end": lines[end_line].end, "number": number, "title": title})


def to_json(nodes: list[Node]) -> dict:
    """The tree as staged in `structure.json`: versioned, spans and labels, no body text."""
    return {"structure_version": STRUCTURE_VERSION, "nodes": [asdict(n) for n in nodes]}

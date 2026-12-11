# Schema-led extraction P2: structure tree, structure-aware passages, `query part` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Parse every document's markdown body into a structure tree (sections, numbered sections, titled lists, titled items, items, tables, rows), stage it as `structure.json`, cut retrieval passages along that structure so a short clause is one passage, and add `artmind query part` to fetch a clause's text by document and number or path.

**Architecture:** A new pure module `artmind/structure.py` parses markdown text into `Node`s (kind, span, number, title, parent, path); no text stored, no I/O. `extract_kg` stages the whole-body tree beside the other staging files (P5 builds parts from it). `passages.split` parses the *chunk* text with the same module (passages are cut per chunk, at commit and by the sweep, from text the graph already holds), cuts at node starts, packs small neighbours, and falls back to today's splitter for unstructured text and for nodes longer than a passage. Each passage records its section path, number and the clause numbers it contains; `SPLIT_VERSION` bumps so the sweep re-cuts existing passages with no LLM. `query part` reads those passage properties.

**Tech Stack:** Python 3.14 (stdlib `re`, `dataclasses`), Neo4j via `graph_query._run_read_query`, Click, pytest.

Spec: `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.2, §9.3 (clause lookup). Roadmap: `docs/superpowers/plans/2026-12-11-schema-led-extraction-roadmap.md` (P2). Builds on P1 (no P1 API is needed here).

**Decisions made in this plan (not in the spec):**
- Passages parse their own chunk text, not `structure.json`: the passage sweep (`embed_sweep.reconcile_passages`) has only the chunk text from the graph, and `split` must stay a pure function of chunk text + `split_key()`. A passage's `section_path` is therefore the path *within its chunk*; the chunk's `header_path` already carries the breadcrumb above it.
- `query part --path` matches a path fragment (case-insensitive containment), so `--path "12.3 Cap on Liability"` finds the clause whatever the chunk boundary. Exact part identity (keys, members, citations, versions) arrives with P5.
- Packing is greedy across siblings while the passage stays within the size target; retrieval eval (P9) decides whether to stop packing at higher-level headings.

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `artmind/structure.py` | create | `parse(text) -> list[Node]`, `STRUCTURE_VERSION`, kind constants, `to_json`, `STRUCTURE_FILE` |
| `artmind/ingest.py` | modify | `extract_kg` stages `structure.json` with the other files |
| `artmind/passages.py` | modify | structure-aware `split`; `Passage` gains `path`, `number`, `numbers`; `passage_rows` writes `section_path`, `section_number`, `section_numbers`; `SPLIT_VERSION = 2` |
| `artmind/graph_query.py` | modify | `part_passages(domains, document, number=None, path=None)` |
| `artmind/cli.py` | modify | `query part` command; `COMMAND_GROUPS` entry; `query` group docstring |
| `artmind/skills/artmind-query/SKILL.md` | modify | one line on `query part` |
| `test/test_structure.py` | create | parser |
| `test/test_passages.py` | modify | structured split |
| `test/test_query_part.py` | create | `part_passages` + CLI |
| `CLAUDE.md` | modify | rows for structure tree and passages |

---

### Task 1: The structure parser

**Files:**
- Create: `artmind/structure.py`
- Test: `test/test_structure.py`

- [ ] **Step 1: Write the failing tests**

Create `test/test_structure.py`:

```python
"""The structure tree (spec 2026-12-10 §6.2). Synthetic text only."""
from artmind import structure as S

BODY = """# Master Services Agreement

## 12 Liability

12.1 Neither party limits liability for death.

12.2 The Supplier's total liability is capped.
It continues here.

### 12.3 Cap on Liability

The cap is £500,000.

## Approved subprocessors

- Acme Hosting Ltd
- **Beta Analytics.** Processes usage data.
  - Sub item
- Gamma Mail

Escalation contacts:

1. Duty manager
2. Director

**Termination for Convenience.** Either party may terminate on 90 days' notice.

| Threshold | Approver |
|---|---|
| < £500 | Team lead |
| ≥ £500 | Director |
"""

NODES = S.parse(BODY)


def by(kind, **want):
    return [n for n in NODES if n.kind == kind and all(getattr(n, k) == v for k, v in want.items())]


def text(node):
    return BODY[node.start:node.end]


def test_sections_and_numbered_headings():
    (root,) = by(S.SECTION, title="Master Services Agreement")
    (liab,) = by(S.NUMBERED, number="12")
    assert liab.title == "Liability" and liab.parent == root.id
    assert liab.path == "Master Services Agreement › 12 Liability"
    (cap,) = by(S.NUMBERED, number="12.3")
    assert cap.title == "Cap on Liability" and cap.parent == liab.id
    assert text(cap).startswith("### 12.3 Cap on Liability") and text(cap).endswith("£500,000.")


def test_plain_clause_lines_are_numbered_sections():
    (c1,) = by(S.NUMBERED, number="12.1")
    (c2,) = by(S.NUMBERED, number="12.2")
    assert c1.title is None and c1.parent == by(S.NUMBERED, number="12")[0].id
    assert text(c1) == "12.1 Neither party limits liability for death."
    assert text(c2).endswith("It continues here.")   # runs to the next clause or heading


def test_titled_lists_items_and_titled_items():
    (subs,) = by(S.TITLED_LIST, title="Approved subprocessors")
    members = [n for n in NODES if n.parent == subs.id]
    assert [n.kind for n in members] == [S.ITEM, S.TITLED_ITEM, S.ITEM]
    assert members[1].title == "Beta Analytics"
    (nested,) = [n for n in NODES if n.parent == members[1].id]
    assert nested.kind == S.ITEM and text(nested) == "- Sub item"
    (contacts,) = by(S.TITLED_LIST, title="Escalation contacts")
    assert [n.number for n in NODES if n.parent == contacts.id] == ["1", "2"]
    (term,) = by(S.TITLED_ITEM, title="Termination for Convenience")
    assert term.path.endswith("› Termination for Convenience")


def test_tables_and_rows():
    (table,) = by(S.TABLE)
    rows = [n for n in NODES if n.parent == table.id]
    assert [r.title for r in rows] == ["< £500", "≥ £500"]     # header and rule rows are not rows
    assert all(r.kind == S.ROW for r in rows)


def test_spans_slice_the_body_and_nest():
    by_id = {n.id: n for n in NODES}
    for n in NODES:
        assert 0 <= n.start < n.end <= len(BODY)
        assert not BODY[n.end - 1].isspace()
        if n.parent:
            p = by_id[n.parent]
            assert p.start <= n.start and n.end <= p.end


def test_plain_prose_has_no_nodes():
    assert S.parse("Just a paragraph.\n\nAnd another one, with 2024 in it.") == []


def test_a_year_or_single_number_line_is_not_a_clause():
    assert S.parse("2024 was a good year.\n\n3 apples.") == []


def test_to_json_is_versioned_and_textless():
    data = S.to_json(S.parse("## 1 Scope\n\nText."))
    assert data["structure_version"] == S.STRUCTURE_VERSION
    (node,) = data["nodes"]
    assert set(node) == {"id", "kind", "start", "end", "parent", "number", "title", "path"}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --group dev pytest test/test_structure.py -v`
Expected: FAIL — `ImportError: cannot import name 'structure' from 'artmind'`.

- [ ] **Step 3: Implement**

Create `artmind/structure.py` with exactly this content:

```python
"""The structure tree of a markdown body (spec 2026-12-10 §6.2).

One deterministic pass over a document's markdown body: sections (headings), numbered sections
(a heading with a leading number, or a plain line opening with a multi-part clause number such as
`12.3`), titled lists (a heading or a line ending in `:` directly followed by list items), titled
items (a list item or paragraph opening with a bold title), items, tables and their rows. Each node
records its kind, span in the text, number, title, parent and path. No text is stored: the body
holds it. Pure: no I/O, no LLM.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

#: Bump whenever the recognition rules change; a staged `structure.json` under another version is
#: rebuilt from the body.
STRUCTURE_VERSION = 1

SECTION, NUMBERED, TITLED_LIST, TITLED_ITEM, ITEM, TABLE, ROW = (
    "section", "numbered_section", "titled_list", "titled_item", "item", "table", "row")
#: Kinds that carry a label into a node's path.
PATH_KINDS = (SECTION, NUMBERED, TITLED_LIST, TITLED_ITEM)
PATH_SEP = " › "

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_LIST = re.compile(r"^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$")
_CLAUSE = re.compile(r"^(\d+(?:\.\d+)+)\.?[ \t]+(\S.*)$")
_LEADING_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?[ \t]+(\S.*)$")
_TABLE = re.compile(r"^[ \t]*\|")
_TABLE_RULE = re.compile(r"^[ \t]*\|?[ \t]*:?-{3,}")
_BOLD_TITLE = re.compile(r"^\*\*(.+?)\*\*[ \t]*[.:\-–—]?")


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
        return " ".join(p for p in (self.number, self.title) if p)


@dataclass
class _Line:
    start: int
    end: int                # end of the line's text, newline excluded
    text: str


def _lines(body: str) -> list[_Line]:
    out, pos = [], 0
    for raw in body.split("\n"):
        out.append(_Line(pos, pos + len(raw), raw))
        pos += len(raw) + 1
    return out


def _bold_title(text: str) -> str | None:
    m = _BOLD_TITLE.match(text.strip())
    if not m:
        return None
    title = m.group(1).strip().rstrip(".:").strip()
    return title or None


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
    while i < n:
        line = lines[i]
        text = line.text
        if not text.strip():
            i += 1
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
            if nxt is not None and _LIST.match(lines[nxt].text):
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
        if _LIST.match(text):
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
        if text.rstrip().endswith(":") and j == i and nxt is not None and _LIST.match(lines[nxt].text):
            end_idx = _list_block_end(lines, nxt)
            raw.append({"kind": TITLED_LIST, "start": line.start, "end": lines[end_idx].end, "number": None,
                        "title": text.strip().rstrip(":").strip() or None})
            _add_list(raw, lines, nxt, end_idx)
            i = end_idx + 1
            continue
        title = _bold_title(text)
        if title:
            raw.append({"kind": TITLED_ITEM, "start": line.start, "end": lines[j].end, "number": None,
                        "title": title})
        i = j + 1

    # container ends: the next container of the same or a higher rank, else the body's end
    for k, node in enumerate(containers):
        end = len(body)
        for later in containers[k + 1:]:
            if later["rank"] <= node["rank"]:
                end = later["start"]
                break
        node["end"] = end

    raw.sort(key=lambda r: (r["start"], -(r["end"] - r["start"])))
    nodes: list[Node] = []
    stack: list[Node] = []
    for idx, r in enumerate(raw, start=1):
        start, end = r["start"], _trim_end(body, r["start"], r["end"])
        while stack and not (stack[-1].start <= start and end <= stack[-1].end and
                             (stack[-1].start, stack[-1].end) != (start, end) or
                             (stack[-1].start, stack[-1].end) == (start, end) and r.get("intro")):
            stack.pop()
        parent = stack[-1] if stack else None
        label = " ".join(p for p in (r.get("number"), r.get("title")) if p)
        parent_path = parent.path if parent else ""
        path = parent_path
        if r["kind"] in PATH_KINDS and label and not r.get("intro"):
            path = f"{parent_path}{PATH_SEP}{label}" if parent_path else label
        node = Node(idx, r["kind"], start, end, parent.id if parent else None, r.get("number"),
                    r.get("title"), path)
        nodes.append(node)
        stack.append(node)
    return nodes


def _starts_block(text: str) -> bool:
    return bool(_HEADING.match(text) or _TABLE.match(text) or _LIST.match(text) or _CLAUSE.match(text))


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
            if nxt is None or not (_LIST.match(lines[nxt].text) or _indent(lines[nxt].text) > 0):
                break
            j = nxt
            continue
        if _LIST.match(text) or (_indent(text) > 0 and not _HEADING.match(text)):
            last = j
            j += 1
            continue
        break
    return last


def _add_list(raw: list[dict], lines: list[_Line], first: int, last: int) -> None:
    items = []
    for k in range(first, last + 1):
        m = _LIST.match(lines[k].text)
        if m:
            items.append((k, _indent(lines[k].text), m.group(2), m.group(3)))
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
    return {"structure_version": STRUCTURE_VERSION, "nodes": [asdict(n) for n in nodes]}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --group dev pytest test/test_structure.py -v`
Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
git add artmind/structure.py test/test_structure.py
git commit -m "feat(structure): parse a markdown body into its structure tree"
```

---

### Task 2: Stage `structure.json`

**Files:**
- Modify: `artmind/ingest.py` (`extract_kg`: the `staged_files` dict, ~line 5029-5043)
- Test: the existing `extract_kg` staging tests (find them in Step 1)

- [ ] **Step 1: Find the test to extend and write the failing test**

Run: `git grep -ln "summaries.json\|SUMMARIES_FILE" test/ | head` and `git grep -ln "def test.*extract_kg\|extract_kg(" test/ | head`. Pick the test module that runs `ingest.extract_kg` end to end with a mocked provider and inspects the staged folder (it reads `summaries.json` or `chunks.json` from `doc_kg_dir`). Add a test there, modelled on its nearest neighbour, asserting after a successful `extract_kg`:

```python
    data = json.loads((doc_kg_dir / "structure.json").read_text(encoding="utf-8"))
    assert data["structure_version"] == structure.STRUCTURE_VERSION
    assert data["nodes"] == [asdict(n) for n in structure.parse(body)]
```

where `body` is the markdown body the test ingests (give it at least one heading so the tree is non-empty; `from dataclasses import asdict`; `from artmind import structure`). If the module has a chunks-only (`graph_extraction: false`) variant of the staging test, add the same assertion there.

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --group dev pytest <that test file> -k structure -v`
Expected: FAIL — `FileNotFoundError: ... structure.json`.

- [ ] **Step 3: Implement**

In `artmind/structure.py` add after `STRUCTURE_VERSION`:

```python
#: The staging file holding a document's tree, beside `chunks.json` (spec 2026-12-10 §6.2).
STRUCTURE_FILE = "structure.json"
```

In `artmind/ingest.py` `extract_kg`, `current_body` is set only when `md_file.exists()` (~line 4310). Initialise `current_body = None` just before that `if md_file.exists():`. Then, where `staged_files` is assembled (after `staged_files[summary_tree.SUMMARIES_FILE] = summaries`), add:

```python
    if current_body is not None:
        # The document's structure tree (spec 2026-12-10 §6.2): positions only, no text.
        from artmind import structure

        staged_files[structure.STRUCTURE_FILE] = structure.to_json(structure.parse(current_body))
```

Check the chunks-only path (`graph_extraction: false`, `git grep -n "graph_extraction_enabled\|chunks-only" artmind/ingest.py`) reaches the same `write_staging(doc_kg_dir, staged_files)`; if it stages through a different call, add the file there too.

Check that nothing fingerprints every staged file by glob (`git grep -n "fingerprint" artmind/vault_sync.py artmind/ingest.py | head`): if a fingerprint lists files explicitly, leave `structure.json` out of it (it is derived from the body, like the chunk cache); if it globs `*.json`, report it in your summary rather than changing it.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest <that test file> -v` and `uv run --group dev pytest test/ -q -k "staging or extract_kg or reextract or summar"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add artmind/structure.py artmind/ingest.py <test file>
git commit -m "feat(ingest): stage each document's structure tree as structure.json"
```

---

### Task 3: Structure-aware passages

**Files:**
- Modify: `artmind/passages.py`
- Test: `test/test_passages.py`

- [ ] **Step 1: Write the failing tests**

Append to `test/test_passages.py`:

```python
# ── structure-aware split (spec 2026-12-10 §6.2) ─────────────────────────────

CONTRACT = """## 12 Liability

12.1 Neither party limits liability for death or personal injury caused by negligence.

12.2 The Supplier's total liability in each contract year is capped at the charges paid.

### 12.3 Cap on Liability

""" + para(60, "cap") + """

## 13 Termination

13.1 Either party may terminate on ninety days' written notice to the other party.
"""


def test_structured_passages_start_at_nodes_and_carry_their_section():
    out = P.split(CONTRACT, 400)
    for p in out:
        assert CONTRACT[p.char_start:p.char_end] == p.text
        assert len(p.text) <= 400
    starts = [p.text.split("\n", 1)[0] for p in out]
    assert starts[0] == "## 12 Liability"
    assert any(s.startswith("### 12.3 Cap on Liability") for s in starts)
    first = out[0]
    assert first.path == "12 Liability" and first.number == "12"
    assert {"12", "12.1", "12.2"} <= set(first.numbers)


def test_a_long_node_is_split_and_every_piece_keeps_its_number():
    out = P.split(CONTRACT, 200)
    cap = [p for p in out if p.number == "12.3"]
    assert len(cap) >= 2                              # the 12.3 body is longer than one passage
    assert cap[0].text.startswith("### 12.3 Cap on Liability")
    assert all(p.path == "12 Liability › 12.3 Cap on Liability" for p in cap)


def test_unstructured_text_splits_as_before():
    text = "\n\n".join(para(40, w) for w in ("alpha", "beta", "gamma", "delta"))
    out = P.split(text, 500)
    assert all(p.path is None and p.number is None and p.numbers == () for p in out)
    assert [p.text for p in out] == [p.text for p in P._split_plain(text, 500)]


def test_passage_rows_carry_section_fields_and_the_new_split_version():
    assert P.SPLIT_VERSION == 2
    chunk = {"id": "d_001", "doc_id": "d", "_domain": "x", "text": CONTRACT, "header_path": "Agreement"}
    rows = P.passage_rows(chunk, "MSA")
    props = rows[0]["props"]
    assert props["section_path"] == "12 Liability"
    assert props["section_number"] == "12"
    assert "12.1" in props["section_numbers"]
    assert props["_split_key"].startswith("2:")


def test_unstructured_rows_have_no_section_fields():
    rows = P.passage_rows({"id": "d_001", "doc_id": "d", "text": "Plain text."}, None)
    assert not {"section_path", "section_number", "section_numbers"} & set(rows[0]["props"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_passages.py -k "structured or long_node or unstructured or section_fields" -v`
Expected: FAIL (`Passage` has no attribute `path`; `_split_plain` missing; `SPLIT_VERSION == 1`).

- [ ] **Step 3: Implement**

In `artmind/passages.py`:

1. Set `SPLIT_VERSION = 2` and extend its comment: `# 2: cuts follow the structure tree (spec 2026-12-10 §6.2)`.
2. Replace the `Passage` dataclass with:

```python
@dataclass(frozen=True)
class Passage:
    seq: int          # 1-based
    char_start: int   # offset in the parent chunk's text
    char_end: int
    text: str         # chunk_text[char_start:char_end], with a table header reattached when cut mid-table
    path: str | None = None        # the structure path (within the chunk) of the node it starts in
    number: str | None = None      # the number of the innermost numbered section it starts in
    numbers: tuple[str, ...] = ()  # that number, then every numbered section starting inside it
```

3. Rename today's `split` body to a span function and add the structured one. Replace the whole `split` function with:

```python
def _plain_spans(chunk_text: str, target: int) -> list[tuple[int, int]]:
    """Today's cut: windows of `target` ending at a paragraph, line, sentence or word, with overlap."""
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
        if b - a > target:
            if current:
                spans.append(current)
                current = None
            spans.extend((a + s, a + e) for s, e in _plain_spans(chunk_text[a:b], target))
            continue
        if current and b - current[0] <= target:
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
    else today's plain cut."""
    target = chars or passage_chars()
    nodes = structure.parse(chunk_text)
    if not any(n.kind in _BOUNDARY_KINDS for n in nodes):
        return _split_plain(chunk_text, target)
    spans = _structured_spans(chunk_text, target, nodes)
    texts = reattach_table_headers([chunk_text[s:e] for s, e in spans])
    return [Passage(i, s, e, t, *_section_of(nodes, s, e))
            for i, ((s, e), t) in enumerate(zip(spans, texts), start=1)]
```

Add `from artmind import structure` to the module imports.

4. In `passage_rows`, after the date-keys loop, add:

```python
        if p.path:
            props["section_path"] = p.path
        if p.number:
            props["section_number"] = p.number
        if p.numbers:
            props["section_numbers"] = list(p.numbers)
```

5. Update the module docstring's second paragraph: passages follow the chunk's structure tree when it has one (`artmind.structure`), else the plain cut.

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_passages.py test/test_passage_commit.py test/test_entity_context_passages.py -v`
Expected: PASS. Existing plain-text tests must pass unchanged. If an existing test fixture contains markdown headings and now splits differently, read why: if the new cut is the intended structured behaviour, update the expectation and say so in the report; otherwise fix the code.

Then: `uv run --group dev pytest test/ -q -k "passage or sweep or retrieval or survey or vector"`
Expected: PASS (same rule for fixture differences).

- [ ] **Step 5: Commit**

```bash
git add artmind/passages.py test/test_passages.py
git commit -m "feat(passages): cut passages along the structure tree and record their section"
```

---

### Task 4: `artmind query part`

**Files:**
- Modify: `artmind/graph_query.py` (new `part_passages`, near `document_history`)
- Modify: `artmind/cli.py` (new `query part` after `query document-history`; `COMMAND_GROUPS` list, ~line 450-470)
- Test: `test/test_query_part.py` (create)

- [ ] **Step 1: Write the failing tests**

Create `test/test_query_part.py`:

```python
"""`artmind query part` (spec 2026-12-10 §9.3): a clause's passages by document and number or path."""
import json

import pytest
from click.testing import CliRunner

from artmind import graph_query as gq
from artmind.cli import cli

DOC = {"id": "doc1", "name": "msa.md", "title": "Master Services Agreement", "_domain": "contracts"}
P1 = {"id": "doc1_001_p01", "chunk_id": "doc1_001", "seq": 1, "section_path": "12 Liability",
      "section_number": "12", "section_numbers": ["12", "12.1"], "text": "## 12 Liability\n\n12.1 ..."}


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def fake(cypher, params):
        sent.append((cypher, params))
        if "RETURN d.id AS id" in cypher:              # document lookup
            return [DOC] if params.get("documentName") == "msa.md" else []
        if "DocPassage" in cypher:
            return [{"passage": P1, "chunk_seq": 1}]
        return []                                      # closest-name lookups

    monkeypatch.setattr(gq, "_run_read_query", fake)
    return sent


def test_by_number(calls):
    out = gq.part_passages(["contracts"], "msa.md", number="12.1")
    cypher, params = calls[-1]
    assert params["number"] == "12.1" and params["docId"] == "doc1"
    assert "$number IN p.section_numbers" in cypher
    assert out["document"]["id"] == "doc1"
    assert [r["id"] for r in out["rows"]] == ["doc1_001_p01"]
    assert out["text"] == P1["text"]


def test_by_path_fragment(calls):
    gq.part_passages(["contracts"], "msa.md", path="12 liability")
    cypher, params = calls[-1]
    assert params["path"] == "12 liability"
    assert "toLower(p.section_path) CONTAINS toLower($path)" in cypher


def test_needs_exactly_one_of_number_or_path(calls):
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md")
    with pytest.raises(ValueError):
        gq.part_passages(["contracts"], "msa.md", number="1", path="x")


def test_unknown_document_returns_no_rows_and_a_warning(calls):
    out = gq.part_passages(["contracts"], "nope.md", number="1")
    assert out["rows"] == [] and out["document"] is None
    assert any("no document" in w for w in out["warnings"])


def test_cli(calls):
    result = CliRunner().invoke(cli, ["query", "part", "--domain", "contracts", "--document", "msa.md",
                                      "--number", "12.1", "--compact"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output.strip().splitlines()[-1])
    assert payload["command"] == "part" or payload["command"].endswith("part")
    assert payload["rows"][0]["section_number"] == "12"
```

Before running, check how other query tests invoke the CLI (`git grep -n "CliRunner().invoke(cli, \[\"query\"" test/ | head -3`) and how the envelope's `command` looks (e.g. `query document-history`); fix the `command` assertion to the exact form and drop the `or`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --group dev pytest test/test_query_part.py -v`
Expected: FAIL (`part_passages` missing; no such command).

- [ ] **Step 3: Implement**

In `artmind/graph_query.py`, after `document_history`, add:

```python
PART_MAX_PASSAGES = 50


def _find_document(domains: list[str], name: str) -> tuple[dict | None, list[str]]:
    """The live document named `name` (case-insensitive name, vault path or id), else a unique
    document whose name is `name` plus a known extension; (None, warnings) when none fits."""
    cypher = f"""
    MATCH (d:Document)
    WHERE {domain_predicate("d")}
      AND (toLower(d.name) = toLower($documentName) OR d.path = $documentName OR d.id = $documentName)
    RETURN d.id AS id, d.name AS name, d.title AS title, d._domain AS _domain
    LIMIT 2
    """
    rows = _run_read_query(cypher, {"domains": domains, "documentName": name})
    if len(rows) == 1:
        return rows[0], []
    if len(rows) > 1:
        return None, [f"{name!r} names more than one document; pass its id"]
    low = name.casefold()
    if not low.endswith(DOCUMENT_NAME_SUFFIXES):
        suffixed = _document_names_like(domains, names=[low + s for s in DOCUMENT_NAME_SUFFIXES])
        if len(suffixed) == 1:
            rows = _run_read_query(cypher, {"domains": domains, "documentName": suffixed[0]})
            if len(rows) == 1:
                return rows[0], [f"no document named {name!r}; matched {suffixed[0]!r}"]
    return None, [f"no document named {name!r} in {', '.join(domains)}"]


def part_passages(
    domains: "str | Sequence[str]", document: str, *, number: str | None = None, path: str | None = None,
) -> dict:
    """A part's text by document and clause number or path fragment (spec 2026-12-10 §9.3): the
    document's current passages whose `section_numbers` hold `number`, or whose `section_path`
    contains `path` (case-insensitive), in document order. `text` joins them. Part identity
    (class, type, members, citations, versions) is added when parts are extracted (plan P5)."""
    domains = normalize_domains(domains)
    document = (document or "").strip()
    if not document:
        raise ValueError("--document is required")
    if (number is None) == (path is None):
        raise ValueError("pass exactly one of --number or --path")
    doc, warnings = _find_document(domains, document)
    out = {
        **_domain_output(domains),
        "query_type": "graph",
        "parameters": {"document": document, **({"number": number} if number else {"path": path})},
        "document": doc,
        "rows": [],
        "text": "",
        "warnings": warnings,
    }
    if doc is None:
        return out
    where = "$number IN p.section_numbers" if number else "toLower(p.section_path) CONTAINS toLower($path)"
    rows = _run_read_query(
        f"""
        MATCH (p:DocPassage {{doc_id: $docId}})-[:PART_OF]->(c:DocChunk)
        WHERE {where}
        RETURN p {{.id, .chunk_id, .seq, .section_path, .section_number, .section_numbers, .text}} AS passage,
               c.seq AS chunk_seq
        ORDER BY chunk_seq, p.seq
        LIMIT $limit
        """,
        {"docId": doc["id"], "limit": PART_MAX_PASSAGES + 1,
         **({"number": number} if number else {"path": path})},
    )
    passages = [r["passage"] for r in rows[:PART_MAX_PASSAGES]]
    out["rows"] = passages
    out["text"] = "\n\n".join(p.get("text") or "" for p in passages)
    if len(rows) > PART_MAX_PASSAGES:
        out["truncated"] = True
    if not passages:
        out["warnings"].append("no passage of this document is in that section; passages cut before "
                               "structure-aware splitting carry no section until `ingest embed-passages` re-cuts them")
    return out
```

Check before finalising: that `DocChunk` nodes have a `seq` property (`git grep -n "\"seq\"" artmind/ingest.py | head`); if the chunk order lives elsewhere (e.g. the chunk id suffix), order by `p.chunk_id, p.seq` instead and adjust the test. Check `_domain_output` exists with that name (it is used by `chunks_by_id`).

In `artmind/cli.py`, after the `query document-history` command, add:

```python
@query.command("part")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--document", "document", required=True, help="Document name (case-insensitive; a missing extension is matched when exactly one document fits), vault path, or document id")
@click.option("--number", "number", default=None, help="Clause or section number, e.g. 12.3")
@click.option("--path", "path", default=None, help="Section path fragment, e.g. 'Cap on Liability' (case-insensitive)")
@compact_option
def query_part(domain: tuple, document: str, number: str | None, path: str | None, compact: bool) -> None:
    """A clause, section, step or row of one document, by number or path.

    Returns the document's passages in that section, in order, and their joined `text`.
    Passages carry their section from the structure tree; passages cut before
    structure-aware splitting carry none until `artmind ingest embed-passages` re-cuts them.
    """
    domains = _parse_domains(domain)
    try:
        result = graph_query.part_passages(domains, document, number=number, path=path)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)
```

Add `"part"` to the `COMMAND_GROUPS` list right after `"document-history"`. Add `part` to the `query` group's docstring list of commands (find it with `git grep -n "^def query(" artmind/cli.py` and read its docstring).

- [ ] **Step 4: Run the tests**

Run: `uv run --group dev pytest test/test_query_part.py test/test_cli_conventions.py test/test_cli_guide.py -v`
Expected: PASS. If `test_cli_conventions.py` requires anything of a new read-only `query` command (envelope keys, `--compact`, tracing), satisfy it in the command, not the test.

- [ ] **Step 5: Commit**

```bash
git add artmind/graph_query.py artmind/cli.py test/test_query_part.py
git commit -m "feat(query): query part fetches a clause's passages by number or path"
```

---

### Task 5: Skill, docs, full suite

**Files:**
- Modify: `artmind/skills/artmind-query/SKILL.md`
- Modify: `CLAUDE.md`

- [ ] **Step 1: Skill line**

In `artmind/skills/artmind-query/SKILL.md`, find where retrieval commands are listed (`git grep -n "document-history" artmind/skills/artmind-query/SKILL.md`) and add one line beside `document-history`, matching the surrounding format:

```markdown
- `artmind query part --domain D --document NAME (--number 12.3 | --path "Cap on Liability")` — the exact text of one clause, section, step or table of a document, when the question names it.
```

- [ ] **Step 2: CLAUDE.md**

In the repo-layout table add, after the `artmind/passages.py`, `artmind/passage_store.py` row:

```markdown
| `artmind/structure.py` | The structure tree (spec `docs/superpowers/specs/2026-12-10-extraction-redesign-design.md` §6.2, plan P2): `parse(text)` → `Node`s (section, numbered_section, titled_list, titled_item, item, table, row; span, number, title, parent, path), no text, no I/O. `extract_kg` stages the whole body's tree as `<kg>/<domain>/<doc>/structure.json` (`STRUCTURE_VERSION`). Passages parse their own chunk text with it: `passages.split` cuts at node starts, packs neighbours within the size, splits a longer node the plain way, and records `section_path` / `section_number` / `section_numbers` (`SPLIT_VERSION` 2: the sweep re-cuts and re-embeds every passage once). `artmind query part --document D (--number N \| --path P)` returns a section's passages (proxied, traced, read-only). |
```

In the Command routing quick reference, add `part` to the `artmind query <cmd>` list after `document-history` with a short gloss: `part` (one clause/section of a document by `--number` or `--path`; proxied).

- [ ] **Step 3: Full suite**

Run: `uv run --group dev pytest test/ -q -p no:cacheprovider` (about 5 minutes).
Expected: PASS. If plugin fixture tests fail because a CLI JSON changed, regenerate with `ARTMIND_REGEN_PLUGIN_FIXTURES=1 uv run --group dev pytest test/test_plugin_fixtures.py -q` and run `just obsidian-plugin-test` if node is available (say so if not).

- [ ] **Step 4: Commit**

```bash
git add artmind/skills/artmind-query/SKILL.md CLAUDE.md
git commit -m "docs: structure tree, structure-aware passages and query part"
```

---

## Self-review notes

- Spec coverage: §6.2 tree (Task 1), staging (Task 2), passages follow it with path/number and `SPLIT_VERSION` bump (Task 3), §9.3 clause lookup text part (Task 4). Part identity, members, citations and versions in `query part` are P5 (stated in the command's docstring). `chunk_ids` for a part straddling chunks is P5 (parts); a passage never straddles chunks.
- Rollout: the `SPLIT_VERSION` bump re-cuts and re-embeds every passage on the next `ingest embed-passages` / sweep; the embedding cache does not help for passages whose text changed. Note this in the P9 rollout (v2 vaults ingest fresh, so they pay it once anyway).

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

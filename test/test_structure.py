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


def test_bold_label_before_a_list_is_a_titled_list():
    body = "**Controls:**\n\n- a\n- b\n"
    nodes = S.parse(body)
    assert [n.kind for n in nodes] == [S.TITLED_LIST, S.ITEM, S.ITEM]
    assert nodes[0].title == "Controls"


def test_fenced_code_emits_nothing():
    body = "## Setup\n\n```\n# comment\n- x\n| a |\n```\n"
    nodes = S.parse(body)
    assert [(n.kind, n.title) for n in nodes] == [(S.SECTION, "Setup")]
    unclosed = S.parse("## Setup\n\n~~~\n# comment\n- x\n")
    assert [n.kind for n in unclosed] == [S.SECTION]


def test_indented_fence_stays_with_its_list_item():
    body = "- a\n  ```\n  - x\n  ```\n- b"
    nodes = S.parse(body)
    assert [n.kind for n in nodes] == [S.ITEM, S.ITEM]
    assert "  - x\n  ```" in body[nodes[0].start:nodes[0].end]


def test_fence_closes_only_on_a_run_at_least_as_long():
    nodes = S.parse("````\n```\n# inner\n```\n````\n\n## After")
    assert [(n.kind, n.title) for n in nodes] == [(S.SECTION, "After")]


def test_front_matter_needs_a_key_on_line_two():
    nodes = S.parse("---\n\n## Inner\n\n---\n\n## A")
    assert [n.title for n in nodes] == ["Inner", "A"]


def test_bold_paragraph_tail_is_not_a_title_and_inner_bold_is_stripped():
    nodes = S.parse("For **Every New Customer**, verify:\n\n- a\n")
    assert nodes[0].kind == S.TITLED_LIST and nodes[0].title == "For Every New Customer, verify"


def test_wholly_bold_question_with_answer_is_a_titled_item():
    q = "Q: What if I withdraw money early from the account, do I lose interest?"
    nodes = S.parse(f"**{q}**  \nA: No, you keep it.")
    assert [(n.kind, n.title) for n in nodes] == [(S.TITLED_ITEM, q)]


def test_wholly_bold_line_before_a_list_is_a_titled_list():
    nodes = S.parse("**Scenario A: Standing order set up by the customer online**\n- x\n- y")
    assert [n.kind for n in nodes] == [S.TITLED_LIST, S.ITEM, S.ITEM]
    assert nodes[0].title == "Scenario A: Standing order set up by the customer online"


def test_numeric_prose_is_not_a_clause():
    assert S.parse("1.5 million customers were affected.") == []
    assert S.parse("12.03.2024 Meeting with the board.") == []
    assert S.parse("3.0 release notes follow.") == []
    assert [n.number for n in S.parse("12.1 Neither party limits.")] == ["12.1"]
    assert [n.number for n in S.parse("12.1 (a) Neither party.")] == ["12.1"]


def test_long_wholly_bold_paragraph_is_not_a_titled_item():
    long = "**" + " ".join(["word"] * 12) + "**"
    assert S.parse(long) == []
    assert [n.title for n in S.parse("**Short title**")] == ["Short title"]
    assert S.parse("**" + " ".join(["word"] * 12) + ".**") == []


def test_heading_closing_hashes_need_whitespace():
    assert S.parse("## C#")[0].title == "C#"
    assert S.parse("## Title ##")[0].title == "Title"


def test_thematic_breaks_are_not_list_items():
    for rule in ("* * *", "- - -", "***", "---", "___"):
        assert S.parse(f"Text\n\n{rule}\n\nMore") == []


def test_front_matter_is_skipped_and_offsets_stay():
    body = "---\ntitle: x\n- a\n---\n\n## Real\n"
    (node,) = S.parse(body)
    assert node.kind == S.SECTION and body[node.start:node.end] == "## Real"


def test_unclosed_indented_fence_ends_with_its_list_item():
    nodes = S.parse("- a\n  ```\n  unclosed\n\n## Next\n\ntext")
    assert [n.kind for n in nodes] == [S.ITEM, S.SECTION]

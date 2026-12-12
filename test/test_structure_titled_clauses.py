"""Title-like ordered-list lines followed by `N.<k>` clauses open numbered sections (plan P5b task 1)."""
from artmind import structure as S
from _parts import CHANGE_NOTE, MSA


def _by_number(nodes):
    return {n.number: n for n in nodes if n.number}


def test_structure_version_is_two():
    assert S.STRUCTURE_VERSION == 2


def test_msa_plain_headings_are_numbered_sections():
    nodes = S.parse(MSA)
    by = _by_number(nodes)
    assert by["1"].kind == S.NUMBERED and by["1"].title == "DEFINITIONS"
    assert by["12"].kind == S.NUMBERED and by["12"].title == "LIABILITY"
    assert by["1.1"].parent == by["1"].id and by["1.2"].parent == by["1"].id
    assert by["12.1"].parent == by["12"].id and by["12.3"].parent == by["12"].id


def test_clause_path_reads_through_the_section():
    by = _by_number(S.parse(MSA))
    assert by["12.3"].path.endswith("12 LIABILITY › 12.3")
    assert by["12"].path.endswith("12 LIABILITY")


def test_section_spans_its_clauses_and_stops_at_the_next():
    by = _by_number(S.parse(MSA))
    assert "Charges" in MSA[by["1"].start:by["1"].end]
    assert "LIABILITY" not in MSA[by["1"].start:by["1"].end]
    assert "Cap on Liability" in MSA[by["12"].start:by["12"].end]


def test_change_note_clauses_nest():
    by = _by_number(S.parse(CHANGE_NOTE))
    assert by["1"].title == "CHANGES"
    assert by["1.1"].parent == by["1"].id


def test_plain_numbered_list_stays_a_list():
    nodes = S.parse("Things to do:\n\n1. Buy milk\n2. Call Raj\n")
    assert not [n for n in nodes if n.kind == S.NUMBERED]
    assert [n.kind for n in nodes if n.number] == [S.ITEM, S.ITEM]


def test_list_without_clauses_stays_a_list_even_with_short_titles():
    nodes = S.parse("1. Services\n2. Charges\n")
    assert not [n for n in nodes if n.kind == S.NUMBERED]


def test_sentence_item_stays_a_list_item():
    nodes = S.parse("1. The supplier shall deliver the goods.\n1.1 Delivery is within 30 days.\n")
    first = [n for n in nodes if n.number == "1"]
    assert first and first[0].kind == S.ITEM


MIXED = """## 12 Liability

12.1 Cap applies.

13. TERMINATION

13.1 Either party may terminate.

## 14 General
"""


def test_bare_opener_is_a_sibling_of_a_numbered_heading():
    by = _by_number(S.parse(MIXED))
    assert by["13"].parent is None or by["13"].parent != by["12"].id
    assert by["13"].path == "13 TERMINATION"
    assert by["13.1"].parent == by["13"].id
    assert "TERMINATION" not in MIXED[by["12"].start:by["12"].end]
    assert "Either party" in MIXED[by["13"].start:by["13"].end]
    assert "General" not in MIXED[by["13"].start:by["13"].end]


def test_bare_opener_under_unnumbered_heading_still_nests():
    body = "## Terms\n\n1. SCOPE\n1.1 Applies to all.\n"
    by = _by_number(S.parse(body))
    terms = [n for n in S.parse(body) if n.title == "Terms"][0]
    assert by["1"].parent == terms.id
    assert by["1"].path == "Terms › 1 SCOPE"


def test_opener_right_after_a_label_line_opens_the_clause():
    nodes = S.parse("Services:\n1. SCOPE\n1.1 Applies to all.\n")
    by = _by_number(nodes)
    assert by["1"].kind == S.NUMBERED and by["1"].title == "SCOPE"
    assert by["1.1"].parent == by["1"].id

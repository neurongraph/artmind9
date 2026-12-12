from artmind.ingest import _split_markdown
from artmind.parts.candidates import candidates, chunk_for, part_name
from artmind.structure import parse
from _parts import POLICY


def _cands(body=POLICY):
    return candidates(parse(body), body)


def test_kinds_and_names_in_order():
    got = [(c.kind, c.number, c.name) for c in _cands()]
    assert got == [
        ("section", None, "Lending Policy"),
        ("numbered_section", "1", "Purpose"),
        ("numbered_section", "2", "Approval Limits"),
        ("numbered_section", "2.1", "Branch managers may approve loans up to £50,000"),
        ("numbered_section", "2.2", "Loans above £50,000 require approval by the Credit Committee"),
        ("titled_list", None, "Required documents"),
        ("row", None, "A"),
        ("row", None, "B"),
    ]
    assert [c.n for c in _cands()] == list(range(1, 9))


def test_list_items_and_tables_are_not_candidates():
    names = {c.name for c in _cands()}
    assert not names & {"Proof of identity", "Proof of address", "Credit Committee approval"}
    assert all(c.kind != "table" for c in _cands())


def test_item_outside_a_titled_list_is_a_candidate():
    body = "Intro text.\n\n- First thing happens here\n- Second thing\n"
    assert [(c.kind, c.name) for c in _cands(body)] == [("item", "First thing happens here"), ("item", "Second thing")]


def test_name_cut_at_twelve_words():
    body = "## 3 Scope\n3.1 " + " ".join(f"Word{i}" for i in range(30)) + "\n"
    node = next(n for n in parse(body) if n.number == "3.1")
    assert part_name(node, body).split() == [f"Word{i}" for i in range(12)]


def test_name_stops_at_sentence_end():
    body = "## 3 Scope\n3.1 Loans are capped. Other text follows here.\n"
    node = next(n for n in parse(body) if n.number == "3.1")
    assert part_name(node, body) == "Loans are capped"


def test_chunk_for_real_chunks():
    chunks = _split_markdown(POLICY, 120)
    assert len(chunks) >= 2
    for c in _cands():
        chunk = chunk_for(c.start, chunks)
        assert chunk is None or chunk["char_start"] <= c.start < chunk["char_end"]
    assert chunk_for(len(POLICY) + 50, chunks) is None
    two = [{"char_start": 0, "char_end": 10}, {"char_start": 10, "char_end": 20}]
    assert chunk_for(10, two) is two[1] and chunk_for(9, two) is two[0] and chunk_for(20, two) is None


def test_title_markup_and_trailing_colon_stripped():
    body = "**Required documents:**\n- One\n- Two\n"
    nodes = parse(body)
    assert [c.name for c in candidates(nodes, body)] == ["Required documents"]

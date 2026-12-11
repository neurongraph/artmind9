import pytest

from artmind import passages as P, structure


def para(n, word="alpha"):
    return " ".join([word] * n) + "."


def test_short_chunk_is_one_trimmed_passage():
    text = "\n  Hello world.  \n"
    out = P.split(text, 1200)
    assert len(out) == 1
    p = out[0]
    assert (p.seq, p.text) == (1, "Hello world.")
    assert text[p.char_start:p.char_end] == "Hello world."


def test_blank_chunk_has_no_passages():
    assert P.split("   \n\n ", 1200) == []


def test_offsets_slice_the_parent_and_cover_it():
    text = "\n\n".join(para(40, w) for w in ("alpha", "beta", "gamma", "delta", "eps", "zeta"))
    out = P.split(text, 500)
    assert len(out) > 2
    for p in out:
        assert text[p.char_start:p.char_end] == p.text
        assert len(p.text) <= 500
        assert not p.text[0].isspace() and not p.text[-1].isspace()
    assert out[0].char_start == 0 and out[-1].char_end == len(text)
    for a, b in zip(out, out[1:]):
        assert text[a.char_end:b.char_start].strip() == ""   # overlap, or a whitespace-only gap
        assert b.char_start > a.char_start                    # progress


def test_prefers_paragraph_boundaries():
    text = para(60, "alpha") + "\n\n" + para(60, "beta")
    first = P.split(text, 500)[0]
    assert first.text.endswith(".") and "beta" not in first.text


def test_never_cuts_mid_word():
    text = " ".join(f"word{i}" for i in range(400))
    for p in P.split(text, 300):
        assert not p.text.split()[0][0].isdigit()   # starts at a word start
        assert p.text.split()[-1].startswith("word")


def test_table_header_reattached_to_a_later_passage():
    rows = "\n".join(f"| r{i} | {'v' * 40} |" for i in range(40))
    text = "| col | val |\n| --- | --- |\n" + rows
    out = P.split(text, 400)
    assert len(out) > 1
    assert out[1].text.startswith("| col | val |\n| --- | --- |")


def test_deterministic():
    text = "\n\n".join(para(50, w) for w in ("a", "b", "c", "d"))
    assert P.split(text, 300) == P.split(text, 300)


def test_split_key_and_ids(monkeypatch):
    monkeypatch.setattr(P, "passage_chars", lambda: 900)
    assert P.split_key() == f"{P.SPLIT_VERSION}.{structure.STRUCTURE_VERSION}:900"
    assert P.passage_id("doc_003", 2) == "doc_003_p02"


def test_embedding_text_is_the_text_alone():
    assert P.embedding_text("Body.") == "Body."


def test_passage_rows_carry_chunk_fields(monkeypatch):
    monkeypatch.setattr(P, "passage_chars", lambda: 1200)
    chunk = {"id": "d1_001", "doc_id": "d1", "_domain": "papers", "text": "Some text.",
             "header_path": "Intro", "_valid_from": "2026-01-01"}
    rows = P.passage_rows(chunk, "My Paper")
    assert rows == [{
        "id": "d1_001_p01", "chunk_id": "d1_001",
        "props": {"id": "d1_001_p01", "chunk_id": "d1_001", "doc_id": "d1", "_domain": "papers",
                  "seq": 1, "char_start": 0, "char_end": 10, "text": "Some text.",
                  "context": "My Paper > Intro", "_split_key": f"{P.SPLIT_VERSION}.{structure.STRUCTURE_VERSION}:1200",
                  "_valid_from": "2026-01-01",
                  "section_paths": ["Intro"]},      # a passage before any heading continues header_path's section
    }]


def test_passages_copy_the_chunks_prefixed_dates():
    from artmind.passages import passage_rows

    chunk = {"id": "c1", "doc_id": "d1", "_domain": "pj", "text": "A short passage of text.",
             "_valid_from": "2026-01-14", "_valid_precision": "day",
             "_doc_valid_from": "2026-01-01", "_doc_valid_to": None}
    props = passage_rows(chunk, "T")[0]["props"]
    assert (props["_valid_from"], props["_doc_valid_from"], props["_valid_precision"]) == (
        "2026-01-14", "2026-01-01", "day")
    assert "valid_from" not in props and "_doc_valid_to" not in props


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
    assert props["_split_key"].startswith("2.")


def test_unstructured_rows_have_no_section_fields():
    rows = P.passage_rows({"id": "d_001", "doc_id": "d", "text": "Plain text."}, None)
    assert not {"section_path", "section_number", "section_numbers"} & set(rows[0]["props"])


def test_structured_passages_never_exceed_the_size_or_come_out_empty():
    doc = "# Title\n\n" + "\n\n".join(
        f"## {i} Part {i}\n\n{para(30 + 17 * i, 'w')}\n\n{i}.1 Clause text here for part {i}.\n\n"
        "| a | b |\n|---|---|\n" + "\n".join(f"| r{j} | {para(5)} |" for j in range(30))
        for i in range(1, 6))
    for size in (300, 500, 1200):
        out = P.split(doc, size)
        assert out
        for p in out:
            assert p.text.strip()
            assert doc[p.char_start:p.char_end].strip()
            assert p.char_end - p.char_start <= size


def test_a_section_that_fits_stays_whole_when_a_previous_sibling_is_packed():
    doc = ("## 9 Intro\n\n" + para(40, "intro") + "\n\n## 10 Staff\n\n"
           "**Department Head:** " + para(20, "head") + "\n\n**Deputy:** " + para(20, "dep") + "\n")
    out = P.split(doc, 400)
    start = doc.index("## 10 Staff")
    holder = [p for p in out if p.char_start <= start < p.char_end][0]
    assert holder.char_end == len(doc.rstrip())          # all of section 10 is in one passage
    assert all(len(p.text) <= 400 for p in out)


def test_a_heading_never_stands_alone_before_a_long_piece():
    doc = "## 1 Scope\n\n### 1.1 Detail\n\n" + para(120, "long")
    out = P.split(doc, 300)
    assert len(out) >= 2
    assert out[0].text.startswith("## 1 Scope")
    assert "### 1.1 Detail" in out[0].text


def test_a_heading_leads_a_long_piece_with_trailing_whitespace_or_a_next_section():
    for tail in ("\n", "\n\n## 2 Next\n\nshort body.\n"):
        doc = "## 1 Scope\n\n### 1.1 Detail\n\n" + para(120, "long") + tail
        out = P.split(doc, 300)
        assert out[0].text.startswith("## 1 Scope"), tail
        assert "### 1.1 Detail" in out[0].text, tail


def _words(n, w):
    return " ".join(f"{w}{i}." if i % 12 == 11 else f"{w}{i}" for i in range(n))


def test_the_outermost_heading_leads_when_a_nested_unit_moves_on():
    doc = ("## Intro\n\n" + _words(75, "g") + "\n\n## A\n\n### A1\n\n#### A1a\n\n" + _words(80, "x")
           + "\n\n#### A1b\n\n" + _words(80, "y") + "\n\n### A2\n\n" + _words(60, "z") + "\n")
    out = P.split(doc, 600)
    holder = [p for p in out if p.char_start <= doc.index("#### A1a") < p.char_end][0]
    assert holder.text.startswith("## A\n\n")


def test_a_small_piece_inside_a_lead_does_not_drop_the_lead():
    rows = lambda c, n: "\n".join(f"| {c}{i} | value {i} |" for i in range(n))
    doc = ("## Intro\n\n" + _words(75, "g") + "\n\n### Scoring\n\n**Impact Scale:**\n\n"
           "| a | b |\n|---|---|\n" + rows("r", 14) + "\n\n**Likelihood Scale:**\n\n| a | b |\n|---|---|\n"
           + rows("s", 20) + "\n")
    out = P.split(doc, 600)
    holder = [p for p in out if p.char_start <= doc.index("**Impact Scale:**") < p.char_end][0]
    assert holder.text.startswith("### Scoring")
    assert "| a | b |" in holder.text

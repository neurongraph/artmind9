"""`section_paths` on passages (spec 2026-12-10 §9.3): what `query part --path` matches."""
import pytest

from artmind import graph_query as gq
from artmind import ingest, passages

BODY = (
    "# Terms\n\n## Cap on Liability\n\n" + "Liability is capped at fees paid. " * 10
    + "\n\n## Indemnity\n\n" + "Each party indemnifies the other. " * 10
    + "\n\n## Termination\n\n" + "Either party may terminate. " * 10 + "\n"
)


@pytest.fixture(autouse=True)
def _small_passages(monkeypatch):
    monkeypatch.setattr(passages, "passage_chars", lambda: 300)


def _rows(body=BODY, header_path=None):
    chunk = ingest._split_markdown(body, 6000)[0]
    chunk = {**chunk, "id": "d1_001", "doc_id": "d1", "_domain": "c"}
    if header_path is not None:
        chunk["header_path"] = header_path
    return chunk, [r["props"] for r in passages.passage_rows(chunk, "Doc")]


def _matches(props, fragment):
    return any(fragment.lower() in x.lower() for x in props.get("section_paths") or [])


def _starts_with(chunk, props, heading):
    return chunk["text"][props["char_start"]:].lstrip().startswith(heading)


def test_a_packed_chunk_keeps_each_section_on_its_own_passages():
    chunk, props = _rows()
    assert chunk["header_path"] == "Terms > Cap on Liability"      # the first section's breadcrumb only
    indemnity = [p for p in props if _matches(p, "Indemnity")]
    termination = [p for p in props if _matches(p, "Termination")]
    assert indemnity and termination
    assert all("Indemnity" in chunk["text"][p["char_start"]:p["char_end"]] or
               "indemnifies" in chunk["text"][p["char_start"]:p["char_end"]] for p in indemnity)
    cap = [p for p in props if _matches(p, "Cap on Liability")]
    assert cap and len(cap) < len(props)
    assert not set(p["id"] for p in cap) & set(p["id"] for p in indemnity + termination)
    assert "Terms › Indemnity" in indemnity[0]["section_paths"]


def test_one_separator_whatever_the_header_path_used():
    _, props = _rows()
    assert all(" > " not in x for p in props for x in p["section_paths"])


def test_a_chunk_opening_with_a_heading_prefixes_the_header_path_above_it():
    chunk = {"id": "d1_002", "doc_id": "d1", "text": "## Notices\n\nSend notices in writing. " * 3,
             "header_path": "Terms > Notices"}
    props = [r["props"] for r in passages.passage_rows(chunk, "Doc")]
    assert props[0]["section_paths"] == ["Terms › Notices"]


@pytest.mark.parametrize("h12, h13", [("## 12 Liability", "## 13 Indemnity"),
                                       ("## 12. Liability", "## 13. Indemnity"),
                                       ("## **Liability**", "## **Indemnity**"),
                                       ("## Liability", "## Indemnity")])
def test_numbered_and_decorated_headings_do_not_pull_the_whole_header_path_in(h12, h13):
    pre = "# Terms\n\n" + "Preamble words here. " * 300 + "\n\n"        # pushes the clauses into a later chunk
    body = (pre + h12 + "\n\n" + "Liability is capped at fees. " * 10 + "\n\n"
            + h13 + "\n\n" + "Each party indemnifies. " * 10 + "\n")
    chunk = {**ingest._split_markdown(body, 6000)[-1], "id": "d_002", "doc_id": "d"}
    assert chunk["text"].lstrip().startswith("## ")
    props = [r["props"] for r in passages.passage_rows(chunk, "T")]
    hits = [p for p in props if _matches(p, "Liability")]
    assert hits and all("capped" in p["text"] for p in hits)
    assert all(_matches(p, "Indemnity") for p in props if "indemnifies" in p["text"])
    assert all(_matches(p, "Terms") for p in props)           # the ancestor above the chunk's first heading


def _chunk_rows(body):
    out = []
    for i, c in enumerate(ingest._split_markdown(body, 6000), 1):
        c = {**c, "id": f"d_{i:03d}", "doc_id": "d"}
        out.append((c, [r["props"] for r in passages.passage_rows(c, "T")]))
    return out


def test_a_document_with_no_h1_does_not_double_its_first_heading():
    body = "## Liability\n\n" + "Cap text. " * 30 + "\n\n## Indemnity\n\n" + "Ind text. " * 30 + "\n"
    props = [p for _, ps in _chunk_rows(body) for p in ps]
    liability = [p for p in props if _matches(p, "Liability")]
    assert liability and all("Cap text" in p["text"] for p in liability)
    assert all("Ind text" not in p["text"] for p in liability)
    assert not [x for p in props for x in p["section_paths"] if "Liability › Liability" in x]
    assert [p for p in props if "Ind text" in p["text"]] and all(
        _matches(p, "Indemnity") for p in props if "Ind text" in p["text"] and p["text"].lstrip().startswith("##"))


def test_skipped_levels_keep_each_section_apart():
    body = ("# Terms\n\n## Liability\n\n" + "Cap text. " * 30 + "\n\n#### Deep\n\n" + "Deep text. " * 30
            + "\n\n## Indemnity\n\n" + "Ind text. " * 30 + "\n")
    props = [p for _, ps in _chunk_rows(body) for p in ps]
    assert all(_matches(p, "Terms") for p in props)
    liability = [p for p in props if _matches(p, "Liability")]
    assert liability and all("Ind text" not in p["text"] for p in liability)
    assert any("Terms › Liability › Deep" in x for p in props for x in p["section_paths"])
    assert not [x for p in props for x in p["section_paths"] if "Terms › Terms" in x or "Liability › Liability" in x]


def test_every_chunk_of_a_long_section_carries_its_path():
    body = "# Terms\n\n## Cap on Liability\n\n" + ("Liability is capped at fees paid. " * 60 + "\n\n") * 3
    chunks = ingest._split_markdown(body, 800)
    assert len(chunks) >= 3
    for i, c in enumerate(chunks, 1):
        c = {**c, "id": f"d_{i:03d}", "doc_id": "d"}
        props = [r["props"] for r in passages.passage_rows(c, "T")]
        assert props and all(_matches(p, "Cap on Liability") for p in props), (i, c["header_path"])


def test_query_matches_section_paths(monkeypatch):
    sent = []
    monkeypatch.setattr(gq, "_run_read_query", lambda c, p: sent.append((c, p)) or [])
    gq._part_passage_rows("d1", number=None, path="Indemnity")
    cypher, params = sent[-1]
    assert "any(x IN coalesce(p.section_paths, []) WHERE toLower(x) CONTAINS toLower($path))" in cypher
    assert "c.header_path" not in cypher

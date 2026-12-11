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


def test_query_matches_section_paths(monkeypatch):
    sent = []
    monkeypatch.setattr(gq, "_run_read_query", lambda c, p: sent.append((c, p)) or [])
    gq._part_passage_rows("d1", number=None, path="Indemnity")
    cypher, params = sent[-1]
    assert "any(x IN coalesce(p.section_paths, []) WHERE toLower(x) CONTAINS toLower($path))" in cypher
    assert "c.header_path" not in cypher

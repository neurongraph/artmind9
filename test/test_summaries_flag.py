"""`summaries: false` turns a domain's summary tree off (spec 2026-12-19 §3). Synthetic text only."""

import json

import pytest

import artmind.ingest as ing
from artmind import schema_validate as sv
from artmind import summary_tree as st
from artmind.ingest_plan import llm_calls

META = {"kinds": {}}


def test_the_flag_reader_and_its_validation():
    assert sv.summaries_enabled({}) is True
    assert sv.summaries_enabled(None) is True
    assert sv.summaries_enabled({"summaries": True}) is True
    assert sv.summaries_enabled({"summaries": False}) is False
    errors = sv.validate_schema({"name": "n", "summaries": "no"}, META)
    assert any("summaries" in e and "true or false" in e for e in errors)
    assert sv.validate_schema({"name": "n", "summaries": False, "graph_extraction": False}, META) == []


def test_dry_run_counts_no_summary_calls():
    assert llm_calls(3, schema={"graph_extraction": False}) == 4
    assert llm_calls(3, schema={"graph_extraction": False, "summaries": False}) == 0


def test_the_packaged_index_schema_has_no_summaries():
    from pathlib import Path

    import yaml

    from artmind.setup import PACKAGE_SCHEMAS_DIR

    schema = yaml.safe_load((Path(PACKAGE_SCHEMAS_DIR) / "index_schema.yaml").read_text())
    assert schema["summaries"] is False and schema["graph_extraction"] is False


@pytest.fixture()
def no_summaries(ingest_env, monkeypatch, tmp_path):
    vault, _ = ingest_env
    schemas = vault / "schemas"
    schemas.mkdir()
    (schemas / "index_schema.yaml").write_text(
        "name: index\ndescription: Search only.\ngraph_extraction: false\nsummaries: false\n")
    monkeypatch.setattr(ing, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(ing, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(ing, "_embed_text", lambda model, text: [0.0, 0.1])

    def forbidden(*a, **k):
        raise AssertionError("an LLM seam was called")

    for name in ("_llm_extract", "_summarise_document", "_document_names", "_summary_llm"):
        monkeypatch.setattr(ing, name, forbidden)
    return vault


def test_extract_makes_no_llm_call_and_stages_empty_summaries(no_summaries):
    note = no_summaries / "Index" / "docs" / "index.md"
    note.parent.mkdir(parents=True)
    note.write_text("| a.txt | an invented file |\n" * 40, encoding="utf-8")
    result = ing.ingest_file(note, "m", "index")

    folder = ing.extract_kg(result, "index", max_workers=1)

    assert folder is not None
    data = json.loads((folder / st.SUMMARIES_FILE).read_text())
    assert data["disabled"] is True and data["chunks"] == [] and data["document"] is None
    from artmind.summary_store import summary_rows

    assert summary_rows(data, {"id": "d"}) == []  # the commit retires any old summary


def test_ingest_summarise_skips_the_domain(monkeypatch, tmp_path):
    kg, schemas = tmp_path / "kg", tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "index_schema.yaml").write_text("name: index\ndescription: x\ngraph_extraction: false\nsummaries: false\n")
    folder = kg / "index" / "a"
    folder.mkdir(parents=True)
    (folder / "document.json").write_text(json.dumps({"id": "doc-a", "name": "a.md"}))
    (folder / "chunks.json").write_text(json.dumps([{"id": "c1", "text": "Alpha."}]))
    monkeypatch.setattr(ing, "KG_DIR", kg)
    monkeypatch.setattr(ing, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(ing, "resolve_llm_model", lambda env: "m")
    monkeypatch.setattr(ing, "_summary_llm", lambda *a: (_ for _ in ()).throw(AssertionError("called")))

    out = ing.summarise_staged(domain="index")

    assert out["calls"] == 0 and out["domains"]["index"]["skipped"] == "summaries: false"
    assert not (folder / st.SUMMARIES_FILE).exists()

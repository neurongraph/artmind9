# test/test_extraction_sample.py
import json
from pathlib import Path

from artmind.extraction_check.sample import (MIN_CHARS, eligible_chunks, neighbourhood, pick,
                                             render_facts, text_sha)

TEXT = ("Dana Ortiz restarted the Acme Ledger batch on 3 March 2026 after the overnight run failed. "
        "Lee Park, who owns the reconciliation team, signed off the rerun the same morning. ") * 2


def _stage(kg: Path, domain: str, folder: str, chunks: list[dict], obs=(), rels=(), *, table=False):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps(chunks))
    (d / "observations.json").write_text(json.dumps(list(obs)))
    (d / "relationships.json").write_text(json.dumps(list(rels)))
    (d / "document.json").write_text(json.dumps({"source_kind": "table"} if table else {"name": folder}))
    return d


def test_eligible_chunks_skip_short_tables_and_chunks_only(tmp_path):
    kg = tmp_path / "kg"
    _stage(kg, "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": TEXT},
                              {"id": "c2", "doc_id": "d1", "text": "too short"}])
    _stage(kg, "ops", "t~1", [{"id": "c3", "doc_id": "d3", "text": TEXT}], table=True)
    _stage(kg, "ops.notes", "n~1", [{"id": "c4", "doc_id": "d4", "text": TEXT}])
    _stage(kg, "ops.raw", "r~1", [{"id": "c5", "doc_id": "d5", "text": TEXT}])

    rows = eligible_chunks("ops", kg_dir=kg, graph_extraction=lambda d: d != "ops.raw")

    assert [r["chunk_id"] for r in rows] == ["c1", "c4"]
    assert rows[0] == {"chunk_id": "c1", "doc_id": "d1", "domain": "ops", "folder": str(kg / "ops" / "a~1"),
                       "text": TEXT, "text_sha": text_sha(TEXT)}
    assert MIN_CHARS == 200


def test_text_sha_ignores_surrounding_whitespace():
    assert text_sha("  abc \n") == text_sha("abc") and len(text_sha("abc")) == 16


def test_pick_is_seeded_and_can_follow_an_earlier_run():
    rows = [{"chunk_id": f"c{i}", "text_sha": f"s{i}"} for i in range(10)]
    assert pick(rows, 3, seed=7) == pick(list(reversed(rows)), 3, seed=7)
    assert len(pick(rows, 30, seed=0)) == 10
    assert [r["chunk_id"] for r in pick(rows, 5, seed=0, only_shas={"s2", "s9"})] == ["c2", "c9"]


def test_neighbourhood_is_this_chunks_facts_only(tmp_path):
    folder = _stage(tmp_path / "kg", "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": TEXT}],
                    obs=[{"chunk_id": "c1", "name": "Dana Ortiz", "entity_class": "PERSON"},
                         {"chunk_id": "c2", "name": "Other", "entity_class": "PERSON"}],
                    rels=[{"chunk_id": "c1", "source_name": "Dana Ortiz", "rel_type": "ACTED_BY",
                           "target_name": "Ledger rerun"},
                          {"chunk_id": "c2", "source_name": "x", "rel_type": "R", "target_name": "y"}])

    nb = neighbourhood(folder, "c1")

    assert [e["name"] for e in nb["entities"]] == ["Dana Ortiz"]
    assert [r["source_name"] for r in nb["relationships"]] == ["Dana Ortiz"]


def test_render_facts_shows_graph_facts_and_never_context():
    nb = {"entities": [
              {"name": "Ledger rerun", "entity_class": "INCIDENT_EVENT", "type": "remediation",
               "_valid_from": "2026-03-03T00:00:00", "_valid_precision": "day", "_derivation": "stated",
               "context": "Dana Ortiz restarted the Acme Ledger batch", "description": "A rerun of the batch.",
               "outcome": "succeeded", "_domain": "ops", "id": "o1", "chunk_id": "c1", "doc_id": "d1"},
              {"name": "Lee Park", "entity_class": "PERSON", "_valid_precision": "none",
               "_derivation": "inferred", "note": "x" * 500}],
          "relationships": [
              {"source_name": "Ledger rerun", "rel_type": "ACTED_BY", "target_name": "Dana Ortiz",
               "role": "who", "_derivation": "stated", "context": "quoted sentence"},
              {"source_name": "Lee Park", "rel_type": "OWNS", "target_name": "reconciliation team",
               "_derivation": "inferred"}]}

    text = render_facts(nb)

    assert text.splitlines() == [
        'Entities:',
        '- INCIDENT_EVENT "Ledger rerun" (type: remediation); date 2026-03-03 (day); '
        'about: A rerun of the batch.; outcome: succeeded',
        '- PERSON "Lee Park"; note: ' + "x" * 200 + ' [inferred]',
        'Relationships:',
        '- "Ledger rerun" ACTED_BY "Dana Ortiz" (role: who)',
        '- "Lee Park" OWNS "reconciliation team" [inferred]',
    ]
    assert "restarted" not in text and "quoted sentence" not in text


def test_render_facts_empty():
    assert render_facts({"entities": [], "relationships": []}) == "(nothing was extracted from this chunk)"


def test_neighbourhood_skips_non_dict_items(tmp_path):
    folder = _stage(tmp_path / "kg", "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": TEXT}],
                    obs=["junk", 3, {"chunk_id": "c1", "name": "Dana Ortiz"}],
                    rels=[None, {"chunk_id": "c1", "source_name": "a", "rel_type": "R", "target_name": "b"}])
    nb = neighbourhood(folder, "c1")
    assert len(nb["entities"]) == 1 and len(nb["relationships"]) == 1


def test_eligible_chunks_skip_non_str_text_and_missing_id(tmp_path):
    kg = tmp_path / "kg"
    _stage(kg, "ops", "a~1", [{"id": "c1", "doc_id": "d1", "text": 12345},
                              {"doc_id": "d1", "text": TEXT},
                              {"id": "c3", "doc_id": "d1", "text": TEXT}])
    rows = eligible_chunks("ops", kg_dir=kg, graph_extraction=lambda d: True)
    assert [r["chunk_id"] for r in rows] == ["c3"]


def test_render_facts_does_not_show_aliases():
    text = render_facts({"entities": [{"name": "Lee Park", "entity_class": "PERSON",
                                       "aliases": ["a quoted sentence from the chunk"]}],
                         "relationships": []})
    assert "quoted sentence" not in text

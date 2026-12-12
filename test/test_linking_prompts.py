import json
import re

from artmind.linking.candidates import build
from artmind.linking.prompts import call1, call2, role_slots
from _linking import SCHEMA, vocabulary

TEXT = "Mara met Tobin Vale at Northwind Harbour last Monday. I felt anxious."


def test_role_slots_read_both_sides():
    slots = role_slots(SCHEMA, "EVENT")
    assert ("PERSON", "PARTICIPATES_IN") in slots["who"]
    assert ("PLACE", "OCCURS_AT") in slots["where"]
    assert ("EVENT", "CAUSED_BY") in slots["why"]
    assert slots["about"] == []


def test_call1_lists_classes_candidates_and_roles():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    p = call1(TEXT, SCHEMA, cands)
    num = {c.name: c.number for c in cands}
    assert num["Ash Ren"] == 1 and "C1 PERSON Ash Ren" in p and "NARRATOR" in p
    assert f"C{num['Mara Quill']} PERSON Mara Quill" in p and "also: Mara" in p
    assert "EVENT" in p and "meeting" in p and "trip" in p
    assert "EMOTION" in p and "anxiety" in p
    assert "PARTICIPATES_IN" in p and "OCCURS_AT" in p
    assert "CLAUSE" not in p  # a part class is never offered
    assert TEXT in p
    assert '"mentions"' in p and '"occasions"' in p


def test_call1_carries_no_hard_coded_class_names():
    other = {"entity_types": {"ACTOR": {"identity": "name", "description": "x"}}}
    p = call1("text", other, [])
    for word in ("PERSON", "PLACE", "EVENT", "EMOTION"):
        assert word not in p


def test_call2_lists_ids_and_declared_pairs():
    entities = [
        {"id": "m1", "name": "Mara Quill", "entity_class": "PERSON"},
        {"id": "m2", "name": "Northwind Harbour", "entity_class": "PLACE"},
        {"id": "o1", "name": "harbour meeting", "entity_class": "EVENT", "type": "meeting"},
    ]
    p = call2(TEXT, SCHEMA, entities)
    assert "m1 PERSON Mara Quill" in p and "o1 EVENT harbour meeting (meeting)" in p
    assert "PERSON -> PLACE: LIVES_IN" in p
    assert "EVENT -> EVENT: CAUSED_BY" in p
    assert "every pair" in p.casefold()
    assert TEXT in p


def test_prompts_are_stable():
    cands, _ = build(TEXT, vocabulary(), SCHEMA)
    assert call1(TEXT, SCHEMA, cands) == call1(TEXT, SCHEMA, cands)


def test_call1_example_uses_candidate_ids_and_no_fixture_names():
    p = call1("some text", SCHEMA, [])
    assert '"link": "C1"' in p
    assert '"link": "@' not in p and "Mara" not in p


def test_empty_sections_are_omitted_and_no_dangling_colon():
    other = {"entity_types": {"ACTOR": {"identity": "category", "types": ["x"]}}}
    p = call1("text", other, [])
    assert "NAMED CLASSES" not in p
    assert "  ACTOR  types: x" in p
    assert "ACTOR:" not in p


def test_call1_names_labels_only_when_the_schema_has_label_classes():
    from artmind.linking.prompts import call1 as c1
    occ_only = {"entity_types": {"EVENT": {"identity": "occasion", "types": ["meeting"]}}}
    p = c1("text", occ_only, [])
    assert "labels" not in p.lower() and "label" not in p.lower()
    assert '"occasions"' in p
    lab_only = {"entity_types": {"ACTOR": {"identity": "category", "types": ["x"]}}}
    p = c1("text", lab_only, [])
    assert '"labels"' in p and "only for a LABEL CLASS; a type of an occasion class goes on an occasion" in p
    assert '"occasions"' not in p and "- An occasion:" not in p

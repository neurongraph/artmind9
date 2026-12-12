"""A label (`_label_of`) becomes one relationship from the mention it describes when the schema
declares exactly one relationship name between the two classes (P5b Task 6)."""
import copy

from artmind.linking.candidates import build
from artmind.linking.check import check_links
from _linking import SCHEMA, vocabulary

TEXT = "Mara felt anxious about the harbour."


def run(schema, label):
    cands, _ = build(TEXT, vocabulary(), schema)
    number = {c.name: c.number for c in cands}
    answer = {"mentions": [{"m": 1, "span": "Mara", "link": f"C{number['Mara Quill']}"}], "labels": [label]}
    return check_links([answer], TEXT, schema, cands, anchor="2025-03-12")


LABEL = {"class": "EMOTION", "value": "anxiety", "of": 1, "span": "anxious"}


def test_one_declared_name_gives_a_relationship_in_the_declared_direction():
    ents, edges, drops = run(SCHEMA, LABEL)
    assert drops.counts == {}
    (edge,) = edges
    assert (edge["rel_type"], edge["source_name"], edge["target_name"]) == ("FEELS", "Mara Quill", "anxiety")
    assert edge["_derivation"] == "stated" and edge["role"] is None
    label = next(e for e in ents if e["entity_class"] == "EMOTION")
    assert edge["source_id"] == label["_label_of"] and edge["target_id"] == label["id"]


def test_declared_on_the_label_class_the_direction_follows_the_declaration():
    schema = copy.deepcopy(SCHEMA)
    del schema["entity_types"]["PERSON"]["relates_to"]["EMOTION"]
    schema["entity_types"]["EMOTION"]["relates_to"] = {"PERSON": [{"name": "FELT_BY", "role": "who"}]}
    ents, edges, drops = run(schema, LABEL)
    (edge,) = edges
    assert (edge["rel_type"], edge["source_name"], edge["target_name"], edge["role"]) == \
        ("FELT_BY", "anxiety", "Mara Quill", "who")
    assert drops.counts == {}


def test_a_span_not_in_the_chunk_is_inferred():
    _, edges, _ = run(SCHEMA, {**LABEL, "span": "elated"})
    assert edges[0]["_derivation"] == "inferred"
    _, edges, _ = run(SCHEMA, {k: v for k, v in LABEL.items() if k != "span"})
    assert edges[0]["_derivation"] == "inferred"


def test_none_declared_is_dropped_and_counted():
    schema = copy.deepcopy(SCHEMA)
    del schema["entity_types"]["PERSON"]["relates_to"]["EMOTION"]
    _, edges, drops = run(schema, LABEL)
    assert edges == [] and drops.counts == {"undeclared_relationship": 1}


def test_several_declared_is_dropped_and_counted():
    schema = copy.deepcopy(SCHEMA)
    schema["entity_types"]["PERSON"]["relates_to"]["EMOTION"] = ["FEELS", "SUFFERS"]
    _, edges, drops = run(schema, LABEL)
    assert edges == [] and drops.counts == {"ambiguous_relationship": 1}


def test_a_label_with_no_owner_makes_no_edge():
    _, edges, drops = run(SCHEMA, {k: v for k, v in LABEL.items() if k != "of"})
    assert edges == [] and drops.counts == {}

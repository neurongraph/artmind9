"""The packaged journal schema tells extraction who "I" is, and that a
companion on a trip went there too.

Journal entries are first-person. Without a narrator rule the extractor
invented placeholder names for the author ("Self", "Journal Author", ...) or
attributed the author's actions to another person named in the same entry,
and "I went to X with Y" produced no went_to edge for Y.
"""

from pathlib import Path

import pytest
import yaml

from artmind import extraction

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "artmind" / "domains" / "schemas" / "personal_journal_schema.yaml"

# Invented entry: same shape as the failure (a first-person trip to a named
# person's event, with a companion, and a later return).
ENTRY = ("2031-03-04\n\nI worked from home in the morning. I went to Lakeport for Arlo Venn's wedding "
         "with Mira. We stayed at the Harbour Inn. Later Mira returned from Lakeport by the evening ferry.")
ENTITIES = [
    {"id": "p1", "name": "Diarist", "entity_class": "PERSON"},
    {"id": "p2", "name": "Mira", "entity_class": "PERSON"},
    {"id": "p3", "name": "Arlo Venn", "entity_class": "PERSON"},
    {"id": "l1", "name": "Lakeport", "entity_class": "LOCATION"},
    {"id": "a1", "name": "Work from Home", "entity_class": "ACTIVITY"},
]


@pytest.fixture(scope="module")
def schema():
    return yaml.safe_load(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_narrator_comes_from_the_schema_key_not_a_fixed_name(schema):
    """The narrator is named by the vocabulary; the schema only says first person is one PERSON."""
    assert schema["narrator"]["entity_class"] == "PERSON"
    assert "first person" in schema["narrator"]["guidance"]
    rules = schema["guidance"]["entities"] + schema["guidance"]["relationships"]
    assert "Diarist" not in rules
    assert "named as the vocabulary names it" in _flat(schema["guidance"]["relationships"])


def _flat(text):
    return " ".join(text.split())


def test_relationships_guidance_carries_companion_and_return_rules(schema):
    rule = _flat(schema["guidance"]["relationships"])
    assert 'First-person actions ("I drove", "I went", "I stayed",' in rule
    assert "for EVERY traveller" in rule
    assert "RETURNS." in rule


def _vocab(*entries, narrator=None):
    from artmind.vocabulary.model import Entry, Vocabulary

    rows = [Entry(f"v-{i:08d}", n, c, "accepted") for i, (n, c) in enumerate(entries, 1)]
    if narrator:
        rows.append(Entry("v-99999999", narrator, "PERSON", "accepted", narrator=True))
    return Vocabulary("personal_journal", rows)


def _linking_fake(prompts, call1, call2):
    def fake(step, model, prompt, debug_dir=None):
        prompts.append((step, prompt))
        if step.endswith("entities"):
            return call1, True
        if step.endswith("properties"):
            return [], True
        return call2, True
    return fake


def test_extraction_keeps_both_travellers_and_one_narrator(schema, monkeypatch):
    """With the LLM answering the linking calls, the extracted shape has one narrator entity
    (linked by "I"), a went_to edge for each traveller, and no narrator action on the groom."""
    from artmind.reviews import reextract

    prompts = []
    call1 = {"mentions": [
        {"m": 1, "span": "I", "link": "C1"},
        {"m": 2, "span": "Mira", "proposed": {"name": "Mira", "class": "PERSON"}},
        {"m": 3, "span": "Lakeport", "proposed": {"name": "Lakeport", "class": "LOCATION"}}]}
    call2 = {"relationships": [
        {"source": "m1", "target": "m3", "name": "went_to", "derivation": "inferred"},
        {"source": "m2", "target": "m3", "name": "went_to", "derivation": "inferred"}]}
    monkeypatch.setattr(extraction, "extract_with_retry", _linking_fake(prompts, call1, call2))
    out = reextract.extract_chunk(ENTRY, schema, model="test-model", vocab=_vocab(narrator="Diarist"))
    shape = reextract.proposed_side(out["entities"], out["relationships"])

    assert sum(1 for name, cls in shape["nodes"] if name == "diarist") == 1
    assert {("diarist", "went_to", "lakeport"), ("mira", "went_to", "lakeport")} <= shape["edges"]
    assert not any(src == "arlo venn" for src, _, _ in shape["edges"])
    call1_prompt = next(p for s, p in prompts if s.endswith("entities"))
    assert "NARRATOR" in call1_prompt and "C1 PERSON Diarist" in call1_prompt
    assert next(p for s, p in prompts if s.endswith("relationships")).count("RELATIONSHIP NAMES") == 1


def test_entities_guidance_says_for_a_name_is_a_beneficiary_not_a_destination(schema):
    rule = _flat(schema["guidance"]["entities"])
    assert "BENEFICIARY vs DESTINATION." in rule
    assert "PEOPLE ARE NEVER LOCATIONS." in rule
    assert "A name is a PERSON." in rule
    assert "I cancelled my own trip to Chicago." in rule
    assert "Sarah is never a destination" in rule


def test_relationships_guidance_carries_independent_travel_and_drop_off_rules(schema):
    rule = _flat(schema["guidance"]["relationships"])
    assert "INDEPENDENT TRAVEL." in rule
    assert '"Y is going to X"' in rule
    assert "dropped Y at the station for their trip to X" in rule

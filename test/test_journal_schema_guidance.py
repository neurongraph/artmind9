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


def test_guidance_names_one_narrator_and_forbids_the_placeholders(schema):
    rule = schema["guidance"]["entities"]
    assert 'named exactly "Diarist"' in rule
    for placeholder in ('"Self"', '"Journal Author"', '"Narrator"'):
        assert placeholder in rule
    assert "NEVER as another person named in the" in rule


def test_entities_prompt_carries_the_narrator_rule(schema):
    prompt = extraction.build_entities_prompt(ENTRY, schema)
    assert "DOMAIN-SPECIFIC GUIDANCE:" in prompt
    assert 'named exactly "Diarist"' in prompt
    assert ENTRY in prompt


def test_relationships_prompt_carries_companion_and_return_rules(schema):
    prompt = extraction.build_relationships_prompt(ENTRY, ENTITIES, schema)
    assert 'Attribute first-person actions ("I drove", "I went", "I stayed",' in prompt
    assert "for EVERY\ntraveller" in prompt or "for EVERY traveller" in prompt
    assert "RETURNS." in prompt
    assert "p2 (PERSON): Mira" in prompt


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


# Invented entries for the beneficiary and independent-travel rules.
TRIP_ENTRY = "2025-03-15\n\nSarah is travelling to Chicago this morning. I walked her to Union Station."
TICKET_ENTRY = "2025-06-10\n\nI booked return tickets for Sarah for Friday."
TRIP_ENTITIES = [
    {"id": "p1", "name": "Diarist", "entity_class": "PERSON"},
    {"id": "p2", "name": "Sarah", "entity_class": "PERSON"},
    {"id": "l1", "name": "Chicago", "entity_class": "LOCATION"},
]


def test_entities_prompt_says_for_a_name_is_a_beneficiary_not_a_destination(schema):
    prompt = extraction.build_entities_prompt(TICKET_ENTRY, schema)
    assert "BENEFICIARY vs DESTINATION." in prompt
    assert "PEOPLE ARE NEVER LOCATIONS." in prompt
    assert "A name is a\nPERSON." in prompt
    assert "I cancelled my own trip to Chicago." in prompt
    assert "Sarah is never a destination" in prompt
    assert TICKET_ENTRY in prompt


def test_relationships_prompt_carries_independent_travel_and_drop_off_rules(schema):
    prompt = extraction.build_relationships_prompt(TRIP_ENTRY, TRIP_ENTITIES, schema)
    assert "INDEPENDENT TRAVEL." in prompt
    assert '"Y is going to X"' in prompt
    assert "dropped Y at the station for their trip to X" in prompt
    assert "p2 (PERSON): Sarah" in prompt


def test_independent_travel_keeps_the_companion_a_person_with_a_went_to_edge(schema, monkeypatch):
    from artmind.reviews import reextract

    prompts = []
    call1 = {"mentions": [
        {"m": 1, "span": "Sarah", "proposed": {"name": "Sarah", "class": "PERSON"}},
        {"m": 2, "span": "Chicago", "proposed": {"name": "Chicago", "class": "LOCATION"}}]}
    call2 = {"relationships": [{"source": "m1", "target": "m2", "name": "went_to", "derivation": "stated",
                                "context": "Sarah is travelling to Chicago this morning."}]}
    monkeypatch.setattr(extraction, "extract_with_retry", _linking_fake(prompts, call1, call2))
    out = reextract.extract_chunk(TRIP_ENTRY, schema, model="test-model", vocab=_vocab())
    shape = reextract.proposed_side(out["entities"], out["relationships"])

    assert any(name == "sarah" and cls.upper() == "PERSON" for name, cls in shape["nodes"])
    assert not any(name == "sarah" and cls.upper() == "LOCATION" for name, cls in shape["nodes"])
    assert ("sarah", "went_to", "chicago") in shape["edges"]

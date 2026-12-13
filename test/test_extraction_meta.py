"""The properties prompt builder accepts an alternative meta.yaml dict (for a dry-run
re-extraction under a proposed prompt template)."""

import copy

from artmind import extraction, prompt_builder

SCHEMA = {"name": "d", "description": "A test domain.", "entity_types": {
    "PERSON": {"kind": "recurrent", "description": "A person.", "type_examples": ["friend"],
               "properties": {"role": {"hint": "their role"}}}}}


def _meta_with_marker(step):
    meta = copy.deepcopy(prompt_builder.load_meta())
    meta["prompt_templates"][step] = "MARKER-" + step + "\n" + meta["prompt_templates"][step]
    return meta


def test_properties_prompt_uses_given_meta():
    ents = [{"id": "p1", "entity_class": "PERSON", "name": "Mira"}]
    props = extraction.build_properties_prompt("t", ents, SCHEMA, meta=_meta_with_marker("properties"))
    assert props.startswith("MARKER-properties") and "p1 (PERSON): Mira" in props


def test_default_meta_output_unchanged():
    ents = [{"id": "p1", "entity_class": "PERSON", "name": "Mira"}]
    assert extraction.build_properties_prompt("t", ents, SCHEMA) == \
        extraction.build_properties_prompt("t", ents, SCHEMA, meta=None)

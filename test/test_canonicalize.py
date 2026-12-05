"""The two anti-drift steps: retrieved name vocabulary, and the per-document
canonicalization pass.
"""
from unittest.mock import MagicMock

import pytest

from artmind.canonicalize import (
    build_canonicalization_prompt,
    canonicalize_document,
    collect_names,
    named_classes,
    retrieve_vocabulary,
)

SCHEMA = {
    "entity_types": {
        "RATE_ENTRY": {"kind": "recurrent", "description": "A published rate."},
        "PRODUCT": {"kind": "recurrent", "description": "A product."},
        "INCIDENT": {"kind": "occurrent", "description": "An incident."},
    }
}


def test_named_classes_follow_identity_not_kind():
    """Spec 2026-11-15 §5.3: `name` and `category` get the vocabulary, `occasion` does not."""
    assert named_classes(SCHEMA) == {"RATE_ENTRY", "PRODUCT"}
    schema = {"entity_types": {
        "PERSON": {"kind": "recurrent"},
        "MOOD": {"kind": "recurrent", "identity": "category"},
        "OUTING": {"kind": "occurrent"},
        "STAY": {"kind": "recurrent", "identity": "occasion"},
        "AMENDMENT": {"kind": "occurrent", "identity": "name"},
    }}
    assert named_classes(schema) == {"PERSON", "MOOD", "AMENDMENT"}


# ── vocabulary retrieval ────────────────────────────────────────────────────


def test_vocabulary_query_is_restricted_to_named_classes():
    """Asserted on the PARAMETERS ACTUALLY SENT. A MagicMock session answers
    any Cypher truthily, so the only real check is what we handed it."""
    session = MagicMock()
    session.run.return_value.data.return_value = [
        {"name": "SmartSaver Account Tier 2 Rate", "entity_class": "RATE_ENTRY", "score": 0.9}
    ]
    monkey = {}

    import artmind.extraction as extraction
    original = extraction.embed_text
    extraction.embed_text = lambda model, text: monkey.setdefault("vec", [0.1] * 8)
    try:
        result = retrieve_vocabulary(
            session, domain="banking.reference", schema=SCHEMA,
            seed_text="a rate schedule", embed_model="nomic",
        )
    finally:
        extraction.embed_text = original

    assert result == [{"name": "SmartSaver Account Tier 2 Rate", "entity_class": "RATE_ENTRY",
                       "type": None, "description": None, "aliases": []}]
    _cypher, kwargs = session.run.call_args[0][0], session.run.call_args[1]
    assert kwargs["classes"] == ["PRODUCT", "RATE_ENTRY"], "occasion classes must not be offered"
    assert kwargs["domain"] == "banking.reference"
    assert kwargs["limit"] == 25
    assert "entity_embedding" in _cypher
    # The ANN leg uses Cypher 25's SEARCH construct, not the deprecated
    # `db.index.vector.queryNodes` procedure (Neo4j 2026.04 deprecation).
    assert "db.index.vector.queryNodes" not in _cypher
    assert "SEARCH node IN (" in _cypher
    assert "VECTOR INDEX entity_embedding" in _cypher
    assert "vector.similarity.cosine(node.embedding, $vector)" in _cypher


def test_a_down_embedding_service_degrades_to_no_vocabulary_and_never_raises():
    session = MagicMock()
    import artmind.extraction as extraction
    original = extraction.embed_text

    def boom(model, text):
        raise RuntimeError("ollama is down")

    extraction.embed_text = boom
    try:
        assert retrieve_vocabulary(
            session, domain="d", schema=SCHEMA, seed_text="x", embed_model="nomic"
        ) == []
    finally:
        extraction.embed_text = original
    session.run.assert_not_called()


def test_a_schema_with_no_named_classes_skips_the_query_entirely():
    session = MagicMock()
    occurrent_only = {"entity_types": {"INCIDENT": {"kind": "occurrent"}}}
    assert retrieve_vocabulary(
        session, domain="d", schema=occurrent_only, seed_text="x", embed_model="nomic"
    ) == []
    session.run.assert_not_called()


def test_vocabulary_reaches_the_entities_prompt():
    from artmind.extraction import build_entities_prompt

    # A name that appears nowhere in the meta-schema's own worked examples,
    # so its presence can only come from the vocabulary block.
    vocabulary = [{"name": "Kestrel Bond Ladder Rate", "entity_class": "RATE_ENTRY"}]
    with_vocab = build_entities_prompt("passage", SCHEMA, vocabulary=vocabulary)
    without = build_entities_prompt("passage", SCHEMA)

    assert "Kestrel Bond Ladder Rate" in with_vocab
    assert "NAMES ALREADY IN USE" in with_vocab
    assert "Kestrel Bond Ladder Rate" not in without
    assert "NAMES ALREADY IN USE" not in without
    assert "{{NAME_VOCABULARY}}" not in without, "the token must be substituted, not left in place"


def test_the_recurrent_naming_rule_reaches_the_entities_prompt():
    """It existed only as prose for schema authors before — never in the
    prompt — which is why extracted names carried rates and dates."""
    from artmind.extraction import build_entities_prompt

    prompt = build_entities_prompt("passage", SCHEMA)
    assert "NEVER embed a measurement" in prompt
    # INCIDENT is occurrent, so an occasion by default: named without its date (spec 2026-11-15 §5.2).
    assert "NEVER add a date" in prompt and "completed event" not in prompt


# ── the per-document canonicalization pass ──────────────────────────────────


def test_collect_names_dedupes_within_a_class():
    entities = [
        {"name": "Tier 2 Rate", "entity_class": "RATE_ENTRY"},
        {"name": "Tier 2 Rate", "entity_class": "RATE_ENTRY"},
        {"name": "SmartSaver", "entity_class": "PRODUCT"},
        {"name": "", "entity_class": "PRODUCT"},
    ]
    assert collect_names(entities) == {
        "RATE_ENTRY": ["Tier 2 Rate"],
        "PRODUCT": ["SmartSaver"],
    }


def test_the_prompt_names_each_class_kind_and_lists_existing_names():
    prompt = build_canonicalization_prompt(
        {"RATE_ENTRY": ["Tier 2 Rate — 4.60% AER"]},
        [{"name": "SmartSaver Account Tier 2 Rate", "entity_class": "RATE_ENTRY"}],
        SCHEMA,
    )
    assert "kind: recurrent" in prompt
    assert "Tier 2 Rate — 4.60% AER" in prompt
    assert "SmartSaver Account Tier 2 Rate" in prompt
    assert "{{" not in prompt, "every token must be substituted"


def test_it_is_exactly_ONE_llm_call_per_document_not_one_per_chunk(monkeypatch):
    """Trap 10, asserted by call count. Chunks extract in parallel and cannot
    see each other — a per-chunk pass would share their blind spot."""
    calls = []

    def fake(step_name, model, prompt, debug_dir=None):
        calls.append(step_name)
        return [
            {"name": "Tier 2 Rate — 4.60% AER", "canonical_name": "SmartSaver Account Tier 2 Rate"},
            {"name": "£10,001–£50,000", "canonical_name": "SmartSaver Account Tier 2 Rate"},
        ], True

    monkeypatch.setattr("artmind.extraction.extract_with_retry", fake)

    # entities from THREE different chunks
    entities = [
        {"name": "Tier 2 Rate — 4.60% AER", "entity_class": "RATE_ENTRY", "chunk_id": "d_001"},
        {"name": "£10,001–£50,000", "entity_class": "RATE_ENTRY", "chunk_id": "d_002"},
        {"name": "Tier 2 Rate — 4.60% AER", "entity_class": "RATE_ENTRY", "chunk_id": "d_003"},
    ]
    mapping = canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m")

    assert len(calls) == 1, f"expected exactly one call, got {len(calls)}"
    assert mapping["Tier 2 Rate — 4.60% AER"] == "SmartSaver Account Tier 2 Rate"
    assert mapping["£10,001–£50,000"] == "SmartSaver Account Tier 2 Rate"


def test_nine_names_for_one_thing_collapse_to_one():
    """The live-corpus shape: 9 of 11 spurious 'Tier 2 rate' entities came
    from a single document."""
    entities = [{"name": f"Tier 2 variant {i}", "entity_class": "RATE_ENTRY"} for i in range(9)]

    import artmind.extraction as extraction
    original = extraction.extract_with_retry
    extraction.extract_with_retry = lambda *a, **k: (
        [{"name": f"Tier 2 variant {i}", "canonical_name": "SmartSaver Account Tier 2 Rate"} for i in range(9)],
        True,
    )
    try:
        mapping = canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m")
    finally:
        extraction.extract_with_retry = original

    assert set(mapping.values()) == {"SmartSaver Account Tier 2 Rate"}


def test_no_entities_makes_no_llm_call_at_all(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "artmind.extraction.extract_with_retry",
        lambda *a, **k: (calls.append(1), ([], True))[1],
    )
    assert canonicalize_document([], schema=SCHEMA, vocabulary=[], model="m") == {}
    assert calls == []


def test_a_failed_call_maps_every_name_to_itself_and_never_raises(monkeypatch):
    """Canonicalization is a quality step, not a correctness one: degrading
    beats failing the ingest. (Unlike the projection rebuild, which fails its
    commit on purpose.)"""
    monkeypatch.setattr("artmind.extraction.extract_with_retry", lambda *a, **k: ([], False))
    entities = [{"name": "Tier 2 Rate", "entity_class": "RATE_ENTRY"}]
    assert canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m") == {
        "Tier 2 Rate": "Tier 2 Rate"
    }


def test_an_exception_inside_the_call_is_contained(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr("artmind.extraction.extract_with_retry", boom)
    entities = [{"name": "Tier 2 Rate", "entity_class": "RATE_ENTRY"}]
    assert canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m") == {
        "Tier 2 Rate": "Tier 2 Rate"
    }


def test_a_name_the_model_omitted_defaults_to_itself(monkeypatch):
    monkeypatch.setattr(
        "artmind.extraction.extract_with_retry",
        lambda *a, **k: ([{"name": "A", "canonical_name": "Canonical A"}], True),
    )
    entities = [
        {"name": "A", "entity_class": "RATE_ENTRY"},
        {"name": "B", "entity_class": "RATE_ENTRY"},
    ]
    mapping = canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m")
    assert mapping == {"A": "Canonical A", "B": "B"}


def test_the_model_cannot_invent_a_mapping_for_a_name_the_document_never_had(monkeypatch):
    monkeypatch.setattr(
        "artmind.extraction.extract_with_retry",
        lambda *a, **k: ([{"name": "Never Extracted", "canonical_name": "Something"}], True),
    )
    entities = [{"name": "A", "entity_class": "RATE_ENTRY"}]
    mapping = canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m")
    assert mapping == {"A": "A"}
    assert "Never Extracted" not in mapping


def test_a_dict_shaped_response_is_accepted_too(monkeypatch):
    monkeypatch.setattr(
        "artmind.extraction.extract_with_retry",
        lambda *a, **k: ({"A": "Canonical A"}, True),
    )
    entities = [{"name": "A", "entity_class": "RATE_ENTRY"}]
    assert canonicalize_document(entities, schema=SCHEMA, vocabulary=[], model="m") == {"A": "Canonical A"}


# ── the model's echo is never byte-identical ────────────────────────────────


EXTRACTED = "SmartSaver Account Tier 2 Rate — 4.70% AER (£10,001–£50,000), effective 2026-01-15"


@pytest.mark.parametrize(
    "label,echoed",
    [
        ("exact", EXTRACTED),
        ("hyphen for em-dash", EXTRACTED.replace("—", "-")),
        ("en-dash normalized", EXTRACTED.replace("–", "-")),
        ("trailing period", EXTRACTED + "."),
        ("collapsed double space", EXTRACTED.replace(" Tier", "  Tier")),
        ("all lowercase", EXTRACTED.lower()),
    ],
)
def test_a_rewrite_survives_the_model_reformatting_the_name_it_echoes(label, echoed):
    """Exact-string matching silently discarded the rewrite whenever the model
    echoed a name back with a hyphen for an em-dash, a collapsed double space
    or a trailing period — which is most of the time on names carrying `—`,
    `–` and `£`. The symptom was a canonicalization pass that appeared to run
    and changed nothing at all."""
    from artmind.canonicalize import _apply_mapping

    out = _apply_mapping(
        {"RATE_ENTRY": [EXTRACTED]},
        [{"name": echoed, "canonical_name": "SmartSaver Account Tier 2 Rate"}],
    )
    assert out[EXTRACTED] == "SmartSaver Account Tier 2 Rate", label


def test_tolerant_matching_does_not_conflate_two_different_measurements():
    """The match fold must NOT be the key function: that strips measurement
    tails, so a rewrite aimed at the 4.70% entry would land on the 5.25% one."""
    from artmind.canonicalize import _apply_mapping

    a = "SmartSaver Tier 2 Rate — 4.70% AER"
    b = "SmartSaver Tier 2 Rate — 5.25% AER"
    out = _apply_mapping(
        {"RATE_ENTRY": [a, b]}, [{"name": a, "canonical_name": "SmartSaver Tier 2 Rate"}]
    )
    assert out[a] == "SmartSaver Tier 2 Rate"
    assert out[b] == b, "the untouched entry must keep its own name"


def test_a_returned_name_matching_nothing_is_reported(monkeypatch):
    from artmind.canonicalize import _apply_mapping

    warnings = []
    monkeypatch.setattr("artmind.canonicalize.logger.warning",
                        lambda *a, **k: warnings.append(a))
    out = _apply_mapping(
        {"RATE_ENTRY": ["Real Name"]},
        [{"name": "Hallucinated Name", "canonical_name": "Something"}],
    )
    assert out == {"Real Name": "Real Name"}
    assert any("matched nothing" in str(w) for w in warnings)


def test_the_vocabulary_never_puts_a_separator_between_two_names():
    """The live run caught the extractor reading a rendered vocabulary LINE
    back as one entity name:

        'Bank of England Base Rate — 4.00%, effective 2026-01-15 ·
         Next Rate Review — February 15, 2026'

    That is two vocabulary entries glued by the ` · ` separator the renderer
    used. One name per line: anything that can be mistaken for part of a name
    does not belong in a list a model is asked to copy names out of."""
    from artmind.canonicalize import render_vocabulary

    rendered = render_vocabulary([
        {"name": "Bank of England Base Rate", "entity_class": "RATE_ENTRY"},
        {"name": "Next Rate Review", "entity_class": "RATE_ENTRY"},
    ])
    assert " · " not in rendered
    name_lines = [ln for ln in rendered.splitlines() if ln.strip().startswith("- ")]
    assert len(name_lines) == 2, "each name gets its own line"
    for line in name_lines:
        assert line.count("-") >= 1
    # every line carries exactly one name
    assert "Bank of England Base Rate" in name_lines[0]
    assert "Next Rate Review" in name_lines[1]


def test_the_model_lists_only_renamed_names_and_the_rest_keep_theirs():
    """The prompt asks for renamed names only: a long document has hundreds of
    names, and echoing every one ran past the output budget (the whole pass then
    failed). An omitted name, or an empty answer, keeps its name."""
    from artmind.canonicalize import _apply_mapping, build_canonicalization_prompt
    from artmind.prompt_builder import load_meta

    names = {"PARTY": ["Alpha Ltd", "Alpha Limited", "Beta plc"]}
    assert _apply_mapping(names, [{"name": "Alpha Limited", "canonical_name": "Alpha Ltd"}]) == {
        "Alpha Ltd": "Alpha Ltd", "Alpha Limited": "Alpha Ltd", "Beta plc": "Beta plc",
    }
    assert _apply_mapping(names, []) == {n: n for n in names["PARTY"]}

    prompt = build_canonicalization_prompt(names, [], {"entity_types": {"PARTY": {"kind": "recurrent"}}}, load_meta())
    assert "LIST ONLY THE NAMES YOU CHANGE" in prompt and "map them to themselves" not in prompt


# ── exact name / alias hits added to the vocabulary ─────────────────────────


def test_note_phrases_are_one_to_three_words_and_one_word_ones_must_be_capitalized():
    from artmind.canonicalize import note_phrases

    got = note_phrases("I asked Marco to come over, then met the Harbor Office team.")
    assert got["marco"] == 1 and got["harbor office"] == 2 and got["harbor office team"] == 3
    assert "asked" not in got and "come" not in got   # lowercase one-word phrases are not looked up
    assert "to" not in got                            # and nothing under 3 characters
    assert "come over" in got                         # a multi-word phrase may start lowercase


def test_note_phrases_offer_a_possessive_name_without_the_possessive():
    from artmind.canonicalize import note_phrases

    got = note_phrases("We celebrated Marco's birthday at Harbor Office's party.")
    assert got["marco"] == 1 and got["marco's"] == 1          # bare name added, original kept
    assert got["marco's birthday"] == 2 and got["celebrated marco"] == 2   # also as the end of a longer chunk
    assert got["harbor office"] == 2


def test_note_phrases_handle_a_curly_apostrophe_and_a_plural_possessive():
    from artmind.canonicalize import note_phrases

    got = note_phrases("Marco’s notes and the Parkers’ garden, the Parkers' shed.")
    assert got["marco"] == 1 and got["marco’s"] == 1
    assert got["parkers"] == 1 and got["parkers’"] == 1       # curly plural possessive
    assert "the parkers" in got                               # straight one was already trimmed


def test_note_phrases_keep_a_name_whose_real_form_ends_in_apostrophe_s():
    from artmind.canonicalize import note_phrases

    got = note_phrases("Lunch at Joe's today.")
    assert got["joe's"] == 1 and got["joe"] == 1
    assert got["lunch at joe's"] == 3 and got["lunch at joe"] == 3


def test_note_phrases_do_not_offer_a_lowercase_one_word_possessive():
    from artmind.canonicalize import note_phrases

    got = note_phrases("I borrowed my dad's car and the team's keys.")
    assert "dad" not in got and "dad's" not in got and "team" not in got
    assert got["my dad"] == 2 and got["dad's car"] == 2        # multi-word phrases still may start lowercase


def test_note_phrases_minimum_length_applies_to_the_possessive_free_form():
    from artmind.canonicalize import note_phrases

    got = note_phrases("Ed's car and Al’s bike")
    assert "ed" not in got and "al" not in got                # under 3 characters
    assert "ed's" in got                                      # the form as written still counts


def test_note_phrases_cap_counts_the_possessive_variants_and_keeps_earlier_phrases_first():
    from artmind.canonicalize import note_phrases

    got = note_phrases("Marco's birthday", max_phrases=10)
    # emission order: 2-word chunk, then the 1-word as written, then the 1-word without possessive
    assert list(got) == ["marco's birthday", "marco's", "marco"]
    assert list(note_phrases("Marco's birthday", max_phrases=2)) == ["marco's birthday", "marco's"]
    assert list(note_phrases("Marco's birthday", max_phrases=3)) == ["marco's birthday", "marco's", "marco"]
    # a possessive adds one phrase per chunk length at most, so earlier words are never pushed out
    text = "Marco's lunch. " + "Plain words follow here. " * 50
    assert "marco" in note_phrases(text, max_phrases=5)


def test_exact_hits_look_up_the_bare_alias_of_a_possessive_name():
    from artmind.canonicalize import exact_name_hits

    rows = [{"name": "Marco Colleague", "entity_class": "PRODUCT", "type": "colleague",
             "description": "d", "aliases": ["Marco"]}]
    session = MagicMock()
    session.run.return_value.data.return_value = rows
    out = exact_name_hits(session, domain="journal", schema=SCHEMA, text="I celebrated Marco's birthday today.")
    assert "marco" in session.run.call_args[1]["phrases"]
    assert [o["name"] for o in out] == ["Marco Colleague"]


def test_exact_hits_query_is_scoped_to_named_classes_and_the_domain_family():
    from artmind.canonicalize import exact_name_hits

    session = MagicMock()
    session.run.return_value.data.return_value = []
    exact_name_hits(session, domain="journal", schema=SCHEMA, text="Marco came over")
    cypher, kwargs = session.run.call_args[0][0], session.run.call_args[1]
    assert kwargs["classes"] == ["PRODUCT", "RATE_ENTRY"], "occasion classes must not be offered"
    assert kwargs["domain"] == "journal"
    assert "marco" in kwargs["phrases"] and "came over" in kwargs["phrases"]
    assert "node._domain STARTS WITH ($domain + '.')" in cypher
    assert "toLower(a) IN $phrases" in cypher


def test_exact_hits_skip_names_already_listed_prefer_longer_phrases_and_cap():
    from artmind.canonicalize import exact_name_hits

    rows = [
        {"name": "Marco Colleague", "entity_class": "PRODUCT", "type": "colleague", "description": "d", "aliases": ["Marco"]},
        {"name": "Harbor Office", "entity_class": "PRODUCT", "type": "workplace", "description": "d", "aliases": []},
        {"name": "Already Listed", "entity_class": "PRODUCT", "type": None, "description": None, "aliases": ["Marco"]},
        {"name": "No Hit Name", "entity_class": "PRODUCT", "type": None, "description": None, "aliases": []},
    ]
    session = MagicMock()
    session.run.return_value.data.return_value = rows
    out = exact_name_hits(
        session, domain="journal", schema=SCHEMA, text="Marco works at Harbor Office",
        have={("PRODUCT", "Already Listed")}, limit=2,
    )
    assert [o["name"] for o in out] == ["Harbor Office", "Marco Colleague"]   # 2 words before 1; capped at 2
    assert out[0]["type"] == "workplace" and out[1]["aliases"] == ["Marco"]


def test_exact_hits_rank_equal_phrases_by_observations_not_by_name():
    from artmind.canonicalize import EXACT_HIT_LIMIT, exact_name_hits

    def row(name, obs, alias):
        return {"name": name, "entity_class": "PRODUCT", "type": None, "description": None,
                "aliases": [alias], "observations": obs}

    rows = [
        row("Aaron Namesake", 1, "Marco"),         # first alphabetically, one observation
        row("Zed Established", 57, "Marco"),       # last alphabetically, the long-standing entity
        row("Mid Namesake", 3, "Marco"),
    ]
    session = MagicMock()
    session.run.return_value.data.return_value = rows
    out = exact_name_hits(session, domain="journal", schema=SCHEMA, text="Marco came over", limit=2)
    assert [o["name"] for o in out] == ["Zed Established", "Mid Namesake"]
    # a longer phrase still outranks more observations
    rows.append({"name": "Harbor Office", "entity_class": "PRODUCT", "type": None, "description": None,
                 "aliases": [], "observations": 0})
    out = exact_name_hits(session, domain="journal", schema=SCHEMA, text="Marco went to Harbor Office", limit=2)
    assert [o["name"] for o in out] == ["Harbor Office", "Zed Established"]
    # missing or null observation counts sort last and never raise
    rows[:] = [{"name": "No Count", "entity_class": "PRODUCT", "aliases": ["Marco"]},
               {"name": "Null Count", "entity_class": "PRODUCT", "aliases": ["Marco"], "observations": None},
               row("Has Count", 2, "Marco")]
    out = exact_name_hits(session, domain="journal", schema=SCHEMA, text="Marco")
    assert [o["name"] for o in out][0] == "Has Count" and len(out) == 3
    assert EXACT_HIT_LIMIT == 15
    assert "_observation_count" in session.run.call_args[0][0]


def test_exact_hits_never_raise_and_skip_the_query_when_nothing_to_look_up():
    from artmind.canonicalize import exact_name_hits

    boom = MagicMock()
    boom.run.side_effect = RuntimeError("neo4j down")
    assert exact_name_hits(boom, domain="d", schema=SCHEMA, text="Marco came") == []
    quiet = MagicMock()
    assert exact_name_hits(quiet, domain="d", schema=SCHEMA, text="") == []
    assert exact_name_hits(quiet, domain="d", schema={"entity_types": {"INCIDENT": {"kind": "occurrent"}}}, text="Marco") == []
    quiet.run.assert_not_called()


def test_retrieve_vocabulary_appends_exact_hits_after_the_nearest_names(monkeypatch):
    import artmind.extraction as extraction

    monkeypatch.setattr(extraction, "embed_text", lambda model, text: [0.1] * 8)
    session = MagicMock()
    nearest = [{"name": "Near One", "entity_class": "PRODUCT", "type": "a", "description": "x", "aliases": [], "score": 0.9}]
    hit = [{"name": "Marco Colleague", "entity_class": "PRODUCT", "type": "colleague", "description": "y", "aliases": ["Marco"]}]
    session.run.side_effect = [MagicMock(data=lambda: nearest), MagicMock(data=lambda: hit)]
    out = retrieve_vocabulary(session, domain="d", schema=SCHEMA, seed_text="Marco", embed_model="nomic",
                              note_text="Marco came over")
    assert [v["name"] for v in out] == ["Near One", "Marco Colleague"]
    # without the note text there is no second query (old behaviour)
    session.run.side_effect = [MagicMock(data=lambda: nearest)]
    out = retrieve_vocabulary(session, domain="d", schema=SCHEMA, seed_text="Marco", embed_model="nomic")
    assert [v["name"] for v in out] == ["Near One"] and session.run.call_count == 3

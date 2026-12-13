# test/test_update.py
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from artmind.update import _classify_input, extract_facts


def test_classify_input_atomic_fact():
    assert _classify_input("Alice is the CEO") == "atomic_fact"


def test_classify_input_todo():
    assert _classify_input("TODO: call Bob tomorrow") == "todo"


def test_classify_input_need_to():
    assert _classify_input("Need to review the proposal") == "todo"


def test_classify_input_passage():
    text = "Alice works at Acme. Bob is her manager. They met in 2020."
    assert _classify_input(text) == "passage"


def test_classify_input_bulk():
    long_text = "a " * 300  # > 500 chars
    assert _classify_input(long_text) == "bulk"


_ALICE = "Alice joined Acme Labs on Monday."
_UPDATE_SCHEMA = {
    "domain": "d",
    "entity_types": {
        "PERSON": {"kind": "recurrent", "identity": "name", "description": "A person.",
                   "properties": {"role": {}}, "relates_to": {"ORG": ["WORKS_AT"]}},
        "ORG": {"kind": "recurrent", "identity": "name", "description": "An organisation."},
    },
}


def _vocab(*names):
    from artmind.vocabulary.model import Entry, Vocabulary

    return Vocabulary("d", [Entry(f"v-{i:08d}", n, c, "accepted") for i, (n, c) in enumerate(names, 1)])


def _fake_llm(sent, *, call1=None, props=None, call2=None):
    """A stand-in for `extract_with_retry` answering by step name; records (step, prompt)."""
    def fake(step, model, prompt, *a, **kw):
        sent.append((step, prompt))
        answer = {"update_entities": call1, "update_properties": props, "update_relationships": call2}[step]
        return (answer, answer is not None)
    return fake


_CALL1 = {"mentions": [{"m": 1, "span": "Alice", "link": "C1"},
                       {"m": 2, "span": "Acme Labs", "proposed": {"name": "Acme Labs", "class": "ORG"}}]}
_CALL2 = {"relationships": [{"source": "m1", "target": "m2", "name": "WORKS_AT", "derivation": "inferred"}]}


def _extract(sent, vocab, schema=_UPDATE_SCHEMA, **answers):
    with patch("artmind.update.extract_with_retry", side_effect=_fake_llm(sent, **answers)), \
         patch("artmind.update.resolve_llm_model", return_value="m"), \
         patch("artmind.vocabulary.model.load_for", return_value=vocab), \
         patch("artmind.extraction.build_entities_prompt", side_effect=AssertionError("open prompt")):
        return extract_facts(_ALICE, "d", schema)


def test_extract_facts_sends_the_linking_prompts_with_the_vocabulary_candidates():
    sent = []
    result = _extract(sent, _vocab(("Alice", "PERSON")), call1=_CALL1,
                      props=[{"id": "m1", "properties": {"role": "CEO"}}], call2=_CALL2)
    assert [s for s, _ in sent] == ["update_entities", "update_properties", "update_relationships"]
    assert "C1 PERSON Alice" in sent[0][1]
    assert "RELATIONSHIP NAMES" in sent[2][1]
    by_name = {e["name"]: e for e in result["entities"]}
    assert set(by_name) == {"Alice", "Acme Labs"}
    assert by_name["Alice"]["temp_id"] == "m1" and by_name["Alice"]["entity_class"] == "PERSON"
    assert by_name["Alice"]["properties"] == {"role": "CEO"}
    assert by_name["Acme Labs"]["properties"] == {}
    (rel,) = result["relationships"]
    assert (rel["source_temp_id"], rel["target_temp_id"], rel["rel_type"]) == ("m1", "m2", "WORKS_AT")
    assert rel["_derivation"] == "inferred" and "role" in rel and "description" in rel
    assert result["drops"] == {}


def test_extract_facts_returns_empty_on_entity_failure():
    sent = []
    result = _extract(sent, _vocab(("Alice", "PERSON")), call1=None)
    assert result["entities"] == [] and result["relationships"] == []
    assert [s for s, _ in sent] == ["update_entities"]


def test_extract_facts_maps_relationship_source_target_to_temp_ids():
    sent = []
    schema = {**_UPDATE_SCHEMA, "entity_types": {
        **_UPDATE_SCHEMA["entity_types"], "PERSON": {**_UPDATE_SCHEMA["entity_types"]["PERSON"], "properties": {}}}}
    result = _extract(sent, _vocab(("Alice", "PERSON")), schema=schema, call1=_CALL1, call2=_CALL2)
    assert [s for s, _ in sent] == ["update_entities", "update_relationships"]
    (rel,) = result["relationships"]
    temp = {e["name"]: e["temp_id"] for e in result["entities"]}
    assert rel["source_temp_id"] == temp["Alice"] and rel["target_temp_id"] == temp["Acme Labs"]


def test_extract_facts_with_an_empty_vocabulary_still_extracts_proposed_names():
    sent = []
    call1 = {"mentions": [{"m": 1, "span": "Alice", "proposed": {"name": "Alice", "class": "PERSON"}}]}
    result = _extract(sent, _vocab(), call1=call1, props=[], call2={"relationships": []})
    assert [e["name"] for e in result["entities"]] == ["Alice"]
    assert "KNOWN ENTITIES (link to these by id):\n  (none)" in sent[0][1]


def test_extract_facts_reports_what_the_checks_dropped():
    sent = []
    call1 = {"mentions": [{"m": 1, "span": "Alice", "link": "C1"}]}
    call2 = {"relationships": [{"source": "m1", "target": "m9", "name": "WORKS_AT"}]}
    result = _extract(sent, _vocab(("Alice", "PERSON")), call1=call1, props=[], call2=call2)
    assert result["relationships"] == [] and result["drops"] == {"unlinked_endpoint": 1}


from artmind.update import find_candidates


def test_find_candidates_returns_domain_matches_first():
    mock_rows = [
        {"node_id": "n1", "name": "Alice Smith", "entity_class": "PERSON",
         "context_snippet": "CEO of Acme", "match_score": 1.0}
    ]
    with patch("artmind.update.neo4j_session") as mock_session_ctx:
        mock_session = mock_session_ctx.return_value.__enter__.return_value
        mock_session.run.return_value.data.return_value = mock_rows
        result = find_candidates("Alice", "PERSON", "general", top_n=5)

    assert len(result) == 1
    assert result[0]["name"] == "Alice Smith"


def test_find_candidates_falls_back_to_global_when_domain_empty():
    global_rows = [
        {"node_id": "n2", "name": "Alice Jones", "entity_class": "PERSON",
         "context_snippet": None, "match_score": 0.5}
    ]

    def run_side_effect(cypher, **kwargs):
        mock_result = MagicMock()
        mock_result.data.return_value = [] if "e._domain = $domain" in cypher else global_rows
        return mock_result

    with patch("artmind.update.neo4j_session") as mock_session_ctx:
        mock_session = mock_session_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect
        result = find_candidates("Alice", "PERSON", "general", top_n=5)

    assert len(result) == 1
    assert result[0]["name"] == "Alice Jones"


def test_find_candidates_ranks_exact_match_before_fulltext_score():
    """Lucene ftScore is unbounded (often > 1.0), so exact matches must be
    ranked via a flag, not a score remapped to 1.0 that fuzzy hits can beat."""
    captured = {}

    def run_side_effect(cypher, **kwargs):
        captured["cypher"] = cypher
        captured["kwargs"] = kwargs
        mock_result = MagicMock()
        mock_result.data.return_value = [{"name": "Alice"}]
        return mock_result

    with patch("artmind.update.neo4j_session") as mock_session_ctx:
        mock_session = mock_session_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect
        find_candidates("Alice", "PERSON", "general", top_n=5)

    cypher = captured["cypher"]
    assert "THEN 1.0 ELSE ftScore" not in cypher
    assert "is_exact" in cypher
    # exact-match flag must be the primary sort key, ahead of match_score
    order_clause = cypher[cypher.index("ORDER BY"):]
    assert order_clause.index("is_exact") < order_clause.index("match_score")


def test_find_candidates_passes_entity_class_to_both_queries():
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        mock_result = MagicMock()
        # empty domain result forces fallback to the global query
        mock_result.data.return_value = []
        return mock_result

    with patch("artmind.update.neo4j_session") as mock_session_ctx:
        mock_session = mock_session_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect
        find_candidates("Alice", "PERSON", "general", top_n=5)

    assert len(calls) == 2
    for cypher, kwargs in calls:
        assert kwargs["entity_class"] == "PERSON"
        assert "$entity_class" in cypher


from artmind.update import write_user_chat, draft_update, confirm_update


def test_write_user_chat_creates_node_and_returns_summary():
    resolutions = [{"entity_temp_id": "e0", "action": "create", "node_id": None}]
    extracted_entities = [{"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}}]

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.return_value = MagicMock()
        # A bare MagicMock's execute_write returns a MagicMock WITHOUT ever
        # calling its unit of work — the observation write and rebuild inside
        # the transaction would silently not happen (CLAUDE.md).
        mock_session.execute_write.side_effect = lambda fn, *a, **k: fn(mock_session, *a, **k)

        with patch("artmind.projection.rebuild", return_value={}):
            result = write_user_chat(
                session_id="sess1",
                raw_text="Alice is CEO.",
                domain="general",
                user_id="alice@example.com",
                resolutions=resolutions,
                extracted_entities=extracted_entities,
                extracted_relationships=[],
            )

    assert "user_chat_id" in result
    assert result["nodes_created"] == 1
    assert result["nodes_updated"] == 0
    assert result["relationships_written"] == 0


def test_write_user_chat_skipped_entity_not_written():
    resolutions = [{"entity_temp_id": "e0", "action": "skip", "node_id": None}]
    extracted_entities = [{"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}}]

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.return_value = MagicMock()
        mock_session.execute_write.side_effect = lambda fn, *a, **k: fn(mock_session, *a, **k)

        with patch("artmind.projection.rebuild", return_value={}):
            result = write_user_chat(
                session_id="sess1",
                raw_text="Alice is CEO.",
                domain="general",
                user_id="alice@example.com",
                resolutions=resolutions,
                extracted_entities=extracted_entities,
                extracted_relationships=[],
            )

    assert result["nodes_created"] == 0
    assert result["nodes_updated"] == 0


def test_draft_update_returns_the_drops():
    facts = {"entities": [], "relationships": [], "drops": {"bad_link": 2}}
    with patch("artmind.update.extract_facts", return_value=facts), \
         patch("artmind.update._load_schema", return_value={}), \
         patch("artmind.update._create_update_session"), \
         patch("artmind.update._create_update_draft", return_value=1):
        result = draft_update(domain="general", text="x", session_id=None, user_id="u")
    assert result["drops"] == {"bad_link": 2}


def test_draft_update_stores_draft_and_returns_session_id():
    schema = {
        "entities_prompt": "Extract: {text}",
        "properties_prompt": "Props {entities_list} {text}",
        "relationships_prompt": "Rels {entities_list} {text}",
    }
    mock_facts = {"entities": [], "relationships": []}

    with patch("artmind.update.extract_facts", return_value=mock_facts), \
         patch("artmind.update.find_candidates", return_value=[]), \
         patch("artmind.update._load_schema", return_value=schema), \
         patch("artmind.update._create_update_session"), \
         patch("artmind.update._create_update_draft", return_value=1):

        result = draft_update(
            domain="general",
            text="Alice is CEO.",
            session_id=None,
            user_id="alice@example.com",
        )

    assert "session_id" in result
    assert "extracted_entities" in result
    assert "candidates_per_entity" in result


from artmind.update import export_chats


def test_export_chats_sequential_writes_markdown(tmp_path):
    mock_rows = [
        {
            "session_id": "s1", "id": "c1", "raw_text": "Alice is CEO.",
            "domain": "general", "created_by": "alice@example.com",
            "created_at": "2026-05-05T10:00:00", "input_hint": "atomic_fact",
            "mentions": ["Alice"],
        }
    ]
    with patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.return_value.data.return_value = mock_rows

        written = export_chats(domain=None, format="sequential", output_dir=tmp_path)

    assert len(written) == 1
    content = written[0].read_text()
    assert "Alice is CEO." in content
    assert "alice@example.com" in content






def test_write_user_chat_skips_reserved_rel_type_and_writes_normal_one():
    """rel_type normalizing to a reserved system-managed type (e.g. SUPERSEDES,
    or RELATES_TO/ASSERTS_RELATION/AGGREGATES — the system's own collapsed-
    relationship machinery, Phase 4) must never be written by this
    extraction-driven loop — only the audited temporal helpers, or the
    projection rebuild itself, may create those edges/types."""
    resolutions = [
        {"entity_temp_id": "e0", "action": "create", "node_id": None},
        {"entity_temp_id": "e1", "action": "create", "node_id": None},
    ]
    extracted_entities = [
        {"temp_id": "e0", "name": "Rate A", "entity_class": "RATE", "properties": {}},
        {"temp_id": "e1", "name": "Rate B", "entity_class": "RATE", "properties": {}},
    ]
    extracted_relationships = [
        {"source_temp_id": "e0", "target_temp_id": "e1", "rel_type": "supersedes"},
        {"source_temp_id": "e0", "target_temp_id": "e1", "rel_type": "higher_than"},
    ]

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.update.logger") as mock_logger:
        mock_session = mock_ctx.return_value.__enter__.return_value
        calls = []

        def run_side_effect(cypher, **kwargs):
            calls.append((cypher, kwargs))
            return MagicMock()

        mock_session.run.side_effect = run_side_effect
        mock_session.execute_write.side_effect = lambda fn, *a, **k: fn(mock_session, *a, **k)

        with patch("artmind.projection.rebuild", return_value={}):
            result = write_user_chat(
                session_id="sess1",
                raw_text="text",
                domain="general",
                user_id="alice@example.com",
                resolutions=resolutions,
                extracted_entities=extracted_entities,
                extracted_relationships=extracted_relationships,
            )

    rel_calls = [(c, kw) for c, kw in calls if "ASSERTS_RELATION" in c and "MERGE" in c]
    rel_types_written = {kw["rel_type"] for _, kw in rel_calls}

    assert "SUPERSEDES" not in rel_types_written
    assert "HIGHER_THAN" in rel_types_written
    assert result["relationships_written"] == 1

    assert any(
        "Rate A" in str(call.args) and "SUPERSEDES" in str(call.args)
        for call in mock_logger.warning.call_args_list
    )




from artmind.update import find_supersession_candidates, _detect_supersession_candidates


def test_find_supersession_candidates_queries_by_element_id():
    captured = {}

    def run_side_effect(cypher, **kwargs):
        captured["cypher"] = cypher
        captured["kwargs"] = kwargs
        mock_result = MagicMock()
        mock_result.data.return_value = [
            {"node_id": "4:abc:older", "name": "Branch Manager - James Chen",
             "entity_class": "PERSON", "rel_type": "headed_by"}
        ]
        return mock_result

    with patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect

        result = find_supersession_candidates(
            "4:abc:branch", "headed_by", "Harry Potter",
        )

    assert len(result) == 1
    assert result[0]["name"] == "Branch Manager - James Chen"
    assert captured["kwargs"]["sourceNodeId"] == "4:abc:branch"
    assert captured["kwargs"]["targetName"] == "Harry Potter"


def test_detect_supersession_candidates_flags_same_source_rel_type_different_target():
    entities = [
        {"temp_id": "e0", "name": "London Canary Wharf Branch"},
        {"temp_id": "e2", "name": "Harry Potter"},
    ]
    relationships = [
        {"source_temp_id": "e0", "target_temp_id": "e2", "rel_type": "headed_by"}
    ]
    candidates_per_entity = [
        {"temp_id": "e0", "top_n": [{"node_id": "4:abc:branch", "name": "London Canary Wharf Branch", "is_exact": True}]},
        {"temp_id": "e2", "top_n": []},
    ]

    with patch(
        "artmind.update.find_supersession_candidates",
        return_value=[{"node_id": "4:abc:older", "name": "Branch Manager - James Chen", "entity_class": "PERSON"}],
    ) as mock_find:
        result = _detect_supersession_candidates(entities, relationships, candidates_per_entity)

    assert len(result) == 1
    assert result[0]["source_name"] == "London Canary Wharf Branch"
    assert result[0]["new_target_name"] == "Harry Potter"
    assert result[0]["replaces"][0]["name"] == "Branch Manager - James Chen"
    mock_find.assert_called_once_with("4:abc:branch", "headed_by", "Harry Potter")


def test_detect_supersession_candidates_skips_fuzzy_source_match():
    entities = [{"temp_id": "e0", "name": "Canary Wharf"}, {"temp_id": "e2", "name": "Harry Potter"}]
    relationships = [{"source_temp_id": "e0", "target_temp_id": "e2", "rel_type": "headed_by"}]
    candidates_per_entity = [
        {"temp_id": "e0", "top_n": [{"node_id": "4:abc:branch", "name": "London Canary Wharf Branch", "is_exact": False}]},
        {"temp_id": "e2", "top_n": []},
    ]

    with patch("artmind.update.find_supersession_candidates") as mock_find:
        result = _detect_supersession_candidates(entities, relationships, candidates_per_entity)

    assert result == []
    mock_find.assert_not_called()


from artmind.update import _resolve_target_identity


def _recording_session(run_side_effect):
    session = MagicMock()
    session.run.side_effect = run_side_effect
    return session










def test_write_user_chat_unresolved_link_is_not_counted():
    """A node_id pointing at a deleted node must not be reported as an update —
    skip it, warn, and let the rest of the confirm land."""
    resolutions = [{"entity_temp_id": "e0", "action": "link", "node_id": "4:abc:gone"}]
    extracted_entities = [
        {"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}}
    ]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = None
        return result

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.update.logger") as mock_logger:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect
        mock_session.execute_write.side_effect = lambda fn, *a, **k: fn(mock_session, *a, **k)

        with patch("artmind.projection.rebuild", return_value={}):
            result = write_user_chat(
                session_id="sess1", raw_text="Alice is CEO.", domain="general",
                user_id="alice@example.com", resolutions=resolutions,
                extracted_entities=extracted_entities, extracted_relationships=[],
            )

    assert result["nodes_updated"] == 0
    assert result["nodes_created"] == 0
    assert not [c for c, _ in calls if "MENTIONS" in c]
    assert any("link resolution" in str(c.args) for c in mock_logger.warning.call_args_list)




def test_write_user_chat_create_on_existing_triple_updates_instead_of_duplicating():
    """A `create` that collides with an existing identity must not duplicate.

    This used to need a guard: `(name, entity_class, domain)` was the identity
    every write path matched on, but only `Entity.id` was constrained, so a
    bare CREATE could mint a second node and leave those matches choosing
    arbitrarily between the two.

    It is now structural. The entity id IS the hash of the aggregate key, so a
    colliding "create" records another observation under the same key and the
    rebuild MERGEs onto the same node — there is no CREATE left to guard, and
    duplication is not expressible."""
    resolutions = [{"entity_temp_id": "e0", "action": "create", "node_id": None}]
    extracted_entities = [
        {"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}}
    ]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = {"id": "alice-uuid", "name": "Alice"}
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    # A bare MagicMock's execute_write returns a MagicMock WITHOUT ever calling
    # its unit of work, so the observation write inside the transaction would
    # silently not happen and the test would pass on an empty assertion.
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity",
               return_value={"id": "alice-uuid", "name": "Alice"}), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.update.logger") as mock_logger:
        mock_ctx.return_value.__enter__.return_value = session

        result = write_user_chat(
            session_id="sess1", raw_text="Alice is CEO.", domain="general",
            user_id="alice@example.com", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    assert result["nodes_created"] == 0
    assert result["nodes_updated"] == 1
    assert not [c for c, _ in calls if "CREATE (e:" in c]
    # One observation, keyed so the rebuild lands it on the existing entity.
    written = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c]
    assert len(written) == 1
    assert written[0]["canonical_name"] == "Alice"


def test_write_user_chat_relationship_not_counted_when_an_endpoint_is_unresolved():
    """A relationship naming a temp_id that never resolved to an observation
    (skipped, or an unresolved `link`) must not be written or counted. Unlike
    the pre-Phase-4 direct-to-Entity writer, a *resolved* endpoint's
    Observation is always freshly written earlier in this same transaction —
    so there is no longer an "endpoints don't match" failure mode for a
    resolved pair to guard against; the only way an endpoint is missing is
    that it was never resolved at all."""
    resolutions = [
        {"entity_temp_id": "e0", "action": "create", "node_id": None},
        {"entity_temp_id": "e1", "action": "skip", "node_id": None},
    ]
    extracted_entities = [
        {"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}},
        {"temp_id": "e1", "name": "Acme", "entity_class": "ORG", "properties": {}},
    ]
    extracted_relationships = [
        {"source_temp_id": "e0", "target_temp_id": "e1", "rel_type": "works_at"}
    ]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        return MagicMock()

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.side_effect = run_side_effect
        mock_session.execute_write.side_effect = lambda fn, *a, **k: fn(mock_session, *a, **k)

        with patch("artmind.projection.rebuild", return_value={}):
            result = write_user_chat(
                session_id="sess1", raw_text="text", domain="general",
                user_id="alice@example.com", resolutions=resolutions,
                extracted_entities=extracted_entities,
                extracted_relationships=extracted_relationships,
            )

    assert result["relationships_written"] == 0
    assert not [c for c, _ in calls if "ASSERTS_RELATION" in c and "MERGE" in c]


def test_draft_update_rejects_unknown_session():
    with patch("artmind.update._get_update_session", return_value=None):
        with pytest.raises(ValueError, match="No such update session"):
            draft_update(
                domain="general", text="Alice is CEO.",
                session_id="nope", user_id="alice@example.com",
            )


def test_draft_update_rejects_domain_mismatch_on_resume():
    """confirm writes with the session's domain, so a resumed turn given a
    different --domain would extract from one domain and write to another."""
    with patch(
        "artmind.update._get_update_session",
        return_value={"session_id": "s1", "domain": "banking", "status": "draft"},
    ):
        with pytest.raises(ValueError, match="belongs to domain 'banking'"):
            draft_update(
                domain="general", text="Alice is CEO.",
                session_id="s1", user_id="alice@example.com",
            )


def test_draft_update_resumes_session_with_matching_domain():
    schema = {
        "entities_prompt": "Extract: {text}",
        "properties_prompt": "Props {entities_list} {text}",
        "relationships_prompt": "Rels {entities_list} {text}",
    }
    with patch("artmind.update.extract_facts", return_value={"entities": [], "relationships": []}), \
         patch("artmind.update._load_schema", return_value=schema), \
         patch("artmind.update._get_update_session",
               return_value={"session_id": "s1", "domain": "general", "status": "draft"}), \
         patch("artmind.update._create_update_session") as mock_create, \
         patch("artmind.update._create_update_draft", return_value=1):

        result = draft_update(
            domain="general", text="Alice is CEO.",
            session_id="s1", user_id="alice@example.com",
        )

    assert result["session_id"] == "s1"
    mock_create.assert_not_called()


@pytest.mark.parametrize("fmt", ["sequential", "by-entity"])
def test_export_chats_domain_filter_rolls_up_descendants(tmp_path, fmt):
    """A parent-domain filter includes descendants, the convention every other
    domain-scoped path follows (graph_query.domain_predicate)."""
    captured = {}

    def run_side_effect(cypher, **kwargs):
        captured["cypher"] = cypher
        result = MagicMock()
        result.data.return_value = []
        return result

    with patch("artmind.update.neo4j_session") as mock_ctx:
        mock_ctx.return_value.__enter__.return_value.run.side_effect = run_side_effect
        export_chats(domain="banking", format=fmt, output_dir=tmp_path)

    assert "c._domain STARTS WITH ($domain + '.')" in captured["cypher"]


@pytest.mark.parametrize("fmt", ["sequential", "by-entity"])
def test_export_chats_reaches_entities_via_observations_not_mentions(tmp_path, fmt):
    """Regression test: :MENTIONS (UserChat->Entity) was never written since the
    observation model landed (write_user_chat links via EXTRACTED_FROM/AGGREGATES,
    exactly like a document's chunks), so a query built on it silently returns zero
    rows forever rather than erroring — the same class of trap CLAUDE.md documents
    for a bare MagicMock always answering truthily."""
    captured = {}

    def run_side_effect(cypher, **kwargs):
        captured["cypher"] = cypher
        result = MagicMock()
        result.data.return_value = []
        return result

    with patch("artmind.update.neo4j_session") as mock_ctx:
        mock_ctx.return_value.__enter__.return_value.run.side_effect = run_side_effect
        export_chats(domain=None, format=fmt, output_dir=tmp_path)

    assert "MENTIONS" not in captured["cypher"]
    assert "EXTRACTED_FROM" in captured["cypher"]
    assert "AGGREGATES" in captured["cypher"]


def test_export_chats_by_entity_writes_one_file_per_entity(tmp_path):
    mock_rows = [
        {
            "entity_name": "Alice",
            "chats": [
                {"id": "c1", "raw_text": "Alice is CEO.", "created_by": "alice@example.com",
                 "created_at": "2026-05-05T10:00:00", "domain": "general"},
            ],
        }
    ]
    with patch("artmind.update.neo4j_session") as mock_ctx:
        mock_session = mock_ctx.return_value.__enter__.return_value
        mock_session.run.return_value.data.return_value = mock_rows

        written = export_chats(domain=None, format="by-entity", output_dir=tmp_path)

    assert len(written) == 1
    content = written[0].read_text()
    assert "Alice" in content
    assert "Alice is CEO." in content


# ── the defect CLAUDE.md warns about, now closed structurally ───────────────


def test_resolve_target_identity_takes_the_CHOSEN_nodes_identity():
    """`update confirm` used to patch entity properties matched by the LLM's
    extracted name, so a user who picked "Alice Smith" for an extracted "Alice"
    silently updated nothing while the counts still reported success.

    The fix is structural rather than careful: we no longer find-and-patch. We
    take the chosen node's identity and record the observation under it, so the
    aggregate key lands the write on that entity by construction."""
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = {
                "id": "alice-uuid", "name": "Alice Smith",
                "entity_class": "PERSON", "domain": "general",
            }
        return result

    session = _recording_session(run_side_effect)
    target = _resolve_target_identity(session, "4:abc:alice", "Alice", "PERSON", "general")

    assert target["name"] == "Alice Smith", "the chosen node's name, not the extracted one"
    assert calls[0][1]["ref"] == "4:abc:alice"


def test_resolve_target_identity_returns_none_when_nothing_matches():
    def run_side_effect(cypher, **kwargs):
        result = MagicMock()
        result.single.return_value = None
        return result

    session = _recording_session(run_side_effect)
    assert _resolve_target_identity(session, "4:abc:gone", "Alice", "PERSON", "general") is None


def test_a_linked_observation_is_keyed_to_the_chosen_node_not_the_extracted_name():
    """End to end: the observation's canonical_name — and therefore its
    aggregate key, and therefore which Entity it feeds — comes from the node
    the user picked."""
    from artmind.observations import aggregate_key, key_string

    resolutions = [{"entity_temp_id": "e0", "action": "link", "node_id": "4:abc:alice"}]
    extracted_entities = [
        {"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {"role": "CEO"}}
    ]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = {
                "id": "alice-uuid", "name": "Alice Smith",
                "entity_class": "PERSON", "domain": "general",
            }
        else:
            result.single.return_value = None
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_ctx.return_value.__enter__.return_value = session

        result = write_user_chat(
            session_id="sess1", raw_text="Alice is CEO.", domain="general",
            user_id="alice@example.com", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    assert result["observations_written"] == 1
    written = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c]
    assert len(written) == 1
    observation = written[0]

    # The verbatim name is preserved — provenance fidelity is why observations exist...
    assert observation["name"] == "Alice"
    # ...while the key follows the node the user actually chose.
    assert observation["canonical_name"] == "Alice Smith"
    assert observation["key"] == key_string(aggregate_key("Alice Smith", "PERSON", "general"))


def test_a_linked_observation_uses_the_chosen_nodes_STORED_key():
    """A table2graph entity's key keeps its "(Talent ID)" parenthetical, which
    `normalize_name` would strip. Recomputing the key from the display name
    would therefore land a link on "pooja jain" -- a different entity -- so the
    link path must reuse the chosen node's stored key."""
    resolutions = [{"entity_temp_id": "e0", "action": "link", "node_id": "4:abc:pooja"}]
    extracted_entities = [
        {"temp_id": "e0", "name": "Pooja", "entity_class": "PERSON", "properties": {"band": "7A"}}
    ]
    stored_key = "pooja jain (002pze744)|PERSON|performance_management"
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = {
                "id": "pooja-id", "name": "Pooja Jain (002PZE744)", "entity_class": "PERSON",
                "domain": "performance_management", "key": stored_key,
            }
        else:
            result.single.return_value = None
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_ctx.return_value.__enter__.return_value = session
        write_user_chat(
            session_id="sess1", raw_text="Pooja is band 7A.", domain="performance_management",
            user_id="u@example.com", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    written = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c]
    assert len(written) == 1
    assert written[0]["key"] == stored_key


def test_a_chat_never_writes_entity_properties_directly():
    """The projection owns every Entity property. A direct write would be
    silently reverted by the next rebuild — which is exactly why this path was
    retargeted rather than left alone. It now commits through the document
    commit transaction, the same one `vault sync` replays the folder with."""
    import inspect

    from artmind.update import write_user_chat as fn

    src = inspect.getsource(fn)
    assert "SET e +=" not in src
    assert "CREATE (e:" not in src
    assert "_commit_document_tx" in src


def test_retraction_writes_a_thin_observation_carrying__retracts():
    """Entity-level supersession (`Entity.superseded_by`, `status='superseded'`)
    is gone — those were projection-owned and would have been wiped by the
    next rebuild. Its replacement is observation-level: a `retracts` entry on
    a resolution becomes its OWN thin observation under the SAME aggregate
    key, carrying `_retracts` and no domain properties of its own. The
    rebuild (`projection.apply_retractions`) is what actually demotes the
    target — this test only covers write_user_chat's own half: does it build
    and send the retracting observation at all."""
    resolutions = [{
        "entity_temp_id": "e0", "action": "create", "node_id": None,
        "retracts": ["old-observation-id-123"],
    }]
    extracted_entities = [
        {"temp_id": "e0", "name": "Alice", "entity_class": "PERSON", "properties": {}}
    ]

    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        # Every lookup (retraction target, embed-missing sweep, etc.) reports
        # "not found" rather than the bare-MagicMock default of truthy-for-
        # anything -- CLAUDE.md's trap: a mock that answers every query
        # truthily can't tell a real match from no match at all.
        result.single.return_value = None
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx:
        mock_ctx.return_value.__enter__.return_value = session
        result = write_user_chat(
            session_id="s", raw_text="Alice is no longer branch manager.", domain="general",
            user_id="u", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    assert result["nodes_retracted"] == 1
    assert "nodes_superseded" not in result

    observation_writes = [
        kwargs["props"] for cypher, kwargs in calls
        if "CREATE (n:Observation {id: $id})" in cypher and "props" in kwargs
    ]
    retracting = [p for p in observation_writes if p.get("_retracts")]
    assert len(retracting) == 1
    assert retracting[0]["_retracts"] == "old-observation-id-123"
    # Same identity as the resolution's own entity -- no synthetic entity.
    assert retracting[0]["entity_class"] == "PERSON"
    assert retracting[0]["canonical_name"] == "Alice"


def test_write_user_chat_keeps_only_declared_property_keys(tmp_path, monkeypatch):
    """Spec 2026-11-15 §2.2: a chat update keeps the class's declared keys (an alias folded
    first, as extraction does), drops the rest, and keeps its own provenance keys."""
    import yaml

    import artmind.temporal as temporal
    import artmind.update as upd

    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "testchat_schema.yaml").write_text(yaml.safe_dump({
        "name": "testchat",
        "property_aliases": {"job_title": "role"},
        "entity_types": {"PERSON": {"kind": "recurrent", "properties": {"role": {}, "team": {}}}},
    }))
    monkeypatch.setattr(temporal, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(upd, "DOMAIN_SCHEMAS_DIR", schemas)
    resolutions = [{"entity_temp_id": "e0", "action": "create", "node_id": None}]
    extracted_entities = [{"temp_id": "e0", "name": "Alice", "entity_class": "PERSON",
                           "properties": {"job_title": "lead", "team": "blue", "mood": "calm"}}]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.projection.rebuild", return_value={}):
        mock_ctx.return_value.__enter__.return_value = session
        result = write_user_chat(
            session_id="s", raw_text="Alice leads the blue team.", domain="testchat",
            user_id="u", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    (props,) = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c and "props" in kw]
    assert props["role"] == "lead" and "job_title" not in props, "an alias reaches its declared key"
    assert props["team"] == "blue"
    assert "mood" not in props
    assert props["source_kind"] == "user_chat" and props["created_by"] == "u"
    assert result["dropped_property_values"] == 1


def test_write_user_chat_dates_a_fact_by_its_own_temporal_property(tmp_path, monkeypatch):
    """Spec 2026-11-15 §3.1: update reads a `temporal: valid_from` value with parse_valid,
    as extraction does; the raw value stays as stated."""
    import yaml

    import artmind.temporal as temporal
    import artmind.update as upd

    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "testchat_schema.yaml").write_text(yaml.safe_dump({
        "name": "testchat",
        "entity_types": {"OUTING": {"kind": "occurrent",
                                    "properties": {"date_or_time": {"temporal": "valid_from"}}}},
    }))
    monkeypatch.setattr(temporal, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(upd, "DOMAIN_SCHEMAS_DIR", schemas)
    resolutions = [{"entity_temp_id": "e0", "action": "create", "node_id": None}]
    extracted_entities = [{"temp_id": "e0", "name": "Hill walk", "entity_class": "OUTING",
                           "properties": {"date_or_time": "2025-04-03 to 2025-04-04 (weekend)"}}]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.projection.rebuild", return_value={}):
        mock_ctx.return_value.__enter__.return_value = session
        write_user_chat(
            session_id="s", raw_text="Hill walk over the weekend.", domain="testchat",
            user_id="u", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    (props,) = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c and "props" in kw]
    assert (props["_valid_from"], props["_valid_to"], props["_valid_precision"]) == ("2025-04-03", "2025-04-05", "day")
    assert props["_valid_time_of_day"] == "weekend" and props["_valid_time_source"] == "property"
    assert props["date_or_time"] == "2025-04-03 to 2025-04-04 (weekend)"


def test_write_user_chat_drops_model_emitted_provenance_keys(tmp_path, monkeypatch):
    """`source_kind` / `created_by` in the LLM's property bag are undeclared keys, not the
    observation's own provenance: they are dropped (and counted) before the real ones are set."""
    import yaml

    import artmind.temporal as temporal
    import artmind.update as upd

    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "testchat_schema.yaml").write_text(yaml.safe_dump({
        "name": "testchat", "entity_types": {"PERSON": {"kind": "recurrent", "properties": {"role": {}}}}}))
    monkeypatch.setattr(temporal, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(upd, "DOMAIN_SCHEMAS_DIR", schemas)
    resolutions = [{"entity_temp_id": "e0", "action": "create", "node_id": None}]
    extracted_entities = [{"temp_id": "e0", "name": "Alice", "entity_class": "PERSON",
                           "properties": {"role": "lead", "source_kind": "table", "created_by": "X"}}]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.projection.rebuild", return_value={}):
        mock_ctx.return_value.__enter__.return_value = session
        result = write_user_chat(
            session_id="s", raw_text="Alice is the lead.", domain="testchat",
            user_id="u", resolutions=resolutions,
            extracted_entities=extracted_entities, extracted_relationships=[],
        )

    (props,) = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c and "props" in kw]
    assert props["role"] == "lead"
    assert props["source_kind"] == "user_chat" and props["created_by"] == "u"
    assert result["dropped_property_values"] == 2


def test_write_user_chat_without_a_schema_file_uses_the_general_schema(tmp_path, monkeypatch):
    import yaml

    import artmind.temporal as temporal
    import artmind.update as upd

    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "general_schema.yaml").write_text(yaml.safe_dump({
        "name": "general", "entity_types": {"PERSON": {"kind": "recurrent", "properties": {"role": {}}}}}))
    monkeypatch.setattr(temporal, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(upd, "DOMAIN_SCHEMAS_DIR", schemas)
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)
    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update._find_existing_entity", return_value=None), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.projection.rebuild", return_value={}):
        mock_ctx.return_value.__enter__.return_value = session
        write_user_chat(
            session_id="s", raw_text="Alice is lead.", domain="nofile",
            user_id="u", resolutions=[{"entity_temp_id": "e0", "action": "create", "node_id": None}],
            extracted_entities=[{"temp_id": "e0", "name": "Alice", "entity_class": "PERSON",
                                 "properties": {"role": "lead"}}],
            extracted_relationships=[],
        )

    (props,) = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c and "props" in kw]
    assert props["role"] == "lead"


def test_extract_facts_asks_properties_only_for_classes_that_declare_some():
    sent = []
    schema = {"domain": "d", "entity_types": {
        "PERSON": {"kind": "recurrent", "identity": "name", "properties": {"role": {}}},
        "PLACE": {"kind": "recurrent", "identity": "name"}}}
    call1 = {"mentions": [{"m": 1, "span": "park", "proposed": {"name": "Park", "class": "PLACE"}}]}
    with patch("artmind.update.extract_with_retry", side_effect=_fake_llm(sent, call1=call1, call2={"relationships": []})), \
         patch("artmind.update.resolve_llm_model", return_value="m"), \
         patch("artmind.vocabulary.model.load_for", return_value=_vocab()):
        extract_facts("At the park.", "d", schema)
    assert [s for s, _ in sent] == ["update_entities", "update_relationships"]


def test_a_link_to_a_node_of_another_class_resolves_to_the_observations_own_key():
    """One rule decides the entity id: the key `build_observation` built, not a second
    derivation from the extracted class (assert on what `_entity_id_for` is given)."""
    resolutions = [{"entity_temp_id": "e0", "action": "link", "node_id": "4:abc:run"}]
    extracted_entities = [{"temp_id": "e0", "name": "Run", "entity_class": "NOTE", "properties": {}}]
    calls = []

    def run_side_effect(cypher, **kwargs):
        calls.append((cypher, kwargs))
        result = MagicMock()
        if "elementId(e) = $ref" in cypher:
            result.single.return_value = {
                "id": "run-uuid", "name": "Run", "entity_class": "ACTIVITY", "domain": "general",
                "key": "run~2024-03-30|ACTIVITY|general",
            }
        else:
            result.single.return_value = None
        result.data.return_value = []
        return result

    session = MagicMock()
    session.run.side_effect = run_side_effect
    session.execute_write.side_effect = lambda fn, *a, **k: fn(session, *a, **k)
    seen = []
    from artmind.update import _entity_id_for as real

    with patch("artmind.update.embed_document", return_value=[0.1] * 768), \
         patch("artmind.update.neo4j_session") as mock_ctx, \
         patch("artmind.update._entity_id_for", side_effect=lambda k: seen.append(k) or real(k)):
        mock_ctx.return_value.__enter__.return_value = session
        write_user_chat(
            session_id="sess1", raw_text="Ran.", domain="general", user_id="u@example.com",
            resolutions=resolutions, extracted_entities=extracted_entities, extracted_relationships=[],
        )

    written = [kw["props"] for c, kw in calls if "CREATE (n:Observation {id: $id})" in c]
    assert seen == [tuple(written[0]["key"].rsplit("|", 2))]
    assert seen[0] == ("run~2024-03-30", "ACTIVITY", "general")

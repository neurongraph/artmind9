"""Document scope in the aggregate key (P4b Task 1): `raj#d-0123456789|PERSON|journal`."""
from artmind import ingest as ing
from artmind.observations import (SCOPE_SEP, aggregate_key, key_string, observation_id, scope_token,
                                  split_occasion)
from artmind.projection import merge_observations

import _linking

TOKEN = "d-0123456789"
DOCUMENT = {"id": "doc1", "_valid_from": "2025-03-12", "version": 1}


def test_scope_token_is_stable_and_short():
    assert scope_token("2025-03-12~abc123def456") == scope_token("2025-03-12~abc123def456")
    assert scope_token("a").startswith("d-") and len(scope_token("a")) == 12
    assert scope_token("a") != scope_token("b")


def test_scoped_key_carries_the_token():
    key = aggregate_key("Raj", "PERSON", "journal", scope="d-0123456789")
    assert key == (f"raj{SCOPE_SEP}d-0123456789", "PERSON", "journal")


def test_two_documents_never_share_a_scoped_key():
    a = aggregate_key("Raj", "PERSON", "journal", scope=scope_token("note-a"))
    b = aggregate_key("Raj", "PERSON", "journal", scope=scope_token("note-b"))
    assert a != b


def test_observation_id_includes_scope():
    plain = observation_id("c1", "Raj", "PERSON", "journal")
    scoped = observation_id("c1", "Raj", "PERSON", "journal", scope="d-0123456789")
    assert plain != scoped


def test_identity_wins_over_scope():
    assert aggregate_key("x", "PERSON", "j", identity="Fixed", scope="d-0123456789")[0] == "fixed"


def test_split_occasion_ignores_a_scope_token():
    assert split_occasion("team meeting#d-0123456789") == ("team meeting#d-0123456789", None)


def _entity(name, cls, **extra):
    return {"id": f"doc1_001_{name}", "name": name, "entity_class": cls, "chunk_id": "doc1_001",
            "doc_id": "doc1", "_domain": "journal", **extra}


def _build(entity, scope=TOKEN):
    observations, _ = ing._build_observations(
        [entity], [{"id": entity["id"], "properties": {}}], {}, _linking.SCHEMA, DOCUMENT, scope_token=scope)
    return observations[0]


def _when(valid_from):
    return {"phrase": "last Monday", "valid_from": valid_from, "valid_to": None, "precision": "day",
            "time_of_day": None, "source": "phrase" if valid_from else ""}


def test_a_document_scoped_entity_keys_with_the_token():
    obs = _build(_entity("Raj Doe", "PERSON", _scope="document"))
    assert obs["key"].endswith(f"#{TOKEN}|PERSON|journal")
    assert obs["_scope"] == "document"


def test_an_undated_occasion_is_scoped():
    obs = _build(_entity("team meeting", "EVENT", _when=_when(None)))
    assert obs["key"] == f"team meeting#{TOKEN}|EVENT|journal"
    assert obs["_valid_precision"] == "none" and obs["_valid_time_source"] == "undated"
    assert obs["_scope"] == "document"


def test_a_dated_occasion_keeps_its_date_token_and_no_scope():
    obs = _build(_entity("team meeting", "EVENT", _when=_when("2025-03-10")))
    assert obs["key"] == "team meeting~2025-03-10|EVENT|journal"
    assert "_scope" not in obs


def test_a_vocabulary_entity_is_not_scoped():
    obs = _build(_entity("Mara Quill", "PERSON", _vocabulary_id="v-00000001"))
    assert "#d-" not in obs["key"]


def test_open_mode_key_is_unchanged():
    obs = _build(_entity("Raj Doe", "PERSON"), scope=None)
    assert obs["key"] == "raj doe|PERSON|journal"
    assert _build(_entity("Raj Doe", "PERSON"))["key"] == "raj doe|PERSON|journal"


def test_merge_observations_keeps_the_scoped_key():
    a = _build(_entity("Raj Doe", "PERSON", _scope="document"))
    b = _build(_entity("Raj Doe", "PERSON", _scope="document", chunk_id="doc1_002"))
    key = (f"raj doe{SCOPE_SEP}{TOKEN}", "PERSON", "journal")
    merged = merge_observations([a, b], override_key=key)
    assert merged["props"]["key"] == key_string(key)


# ── retime keeps the token (P4b Task 1 review) ───────────────────────────────────────────────────

FOLDER = "2025-03-12~abc123def456"


def _retime(obs, schema=_linking.SCHEMA, folder=FOLDER, document=None):
    from artmind.retime import retime_observations

    new, _ = retime_observations([obs], document or DOCUMENT, schema, folder_name=folder)
    return new[0]


def test_retime_keeps_a_scoped_persons_key():
    obs = _build(_entity("Raj Doe", "PERSON", _scope="document"), scope=scope_token(FOLDER))
    assert _retime(obs)["key"] == obs["key"]
    assert _retime(obs)["_scope"] == "document"


def test_retime_without_a_folder_keeps_the_stored_token():
    obs = _build(_entity("Raj Doe", "PERSON", _scope="document"), scope=scope_token(FOLDER))
    assert _retime(obs, folder=None)["key"] == obs["key"]


def test_retime_keeps_an_undated_occasion_scoped():
    obs = _build(_entity("team meeting", "EVENT", _when=_when(None)), scope=scope_token(FOLDER))
    after = _retime(obs)
    assert after["key"] == obs["key"] == f"team meeting#{scope_token(FOLDER)}|EVENT|journal"
    assert after["_scope"] == "document"


def test_an_occasion_that_becomes_dated_loses_its_scope():
    obs = _build(_entity("team meeting", "EVENT", _when=_when(None), held_on="2025-03-10"),
                 scope=scope_token(FOLDER))
    obs = {k: v for k, v in obs.items()}
    obs["held_on"] = "2025-03-10"  # the class's own date property now gives a date
    after = _retime(obs)
    assert after["key"] == "team meeting~2025-03-10|EVENT|journal"
    assert "_scope" not in after


def test_retime_of_an_open_mode_observation_is_unchanged():
    obs = _build(_entity("Raj Doe", "PERSON"), scope=None)
    assert _retime(obs)["key"] == "raj doe|PERSON|journal"

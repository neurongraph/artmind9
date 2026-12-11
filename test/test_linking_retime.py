"""A linking occasion's date (from its `when` phrase, or none) survives `ingest retime` and
`backfill-properties`, which re-derive valid time through `retime.retime_observations`; a class
date property that is filled in later still wins. Synthetic names only."""
import pytest

import artmind.ingest as ing
from artmind.retime import retime_observations

import _linking

DOCUMENT = {"id": "doc1", "version": 1, "_valid_from": "2025-03-12", "_valid_time_source": "frontmatter",
            "_valid_precision": "day"}
SCHEMA = {**_linking.SCHEMA, "temporal": {"relative_anchor": "document.valid_from"}}


def _when(valid_from, source, precision="day", valid_to=None):
    return {"phrase": "last Monday", "valid_from": valid_from, "valid_to": valid_to,
            "precision": precision, "time_of_day": None, "source": source}


def _occasion(when, props=None):
    entity = {"id": "doc1_001_o1", "name": "harbour meeting", "entity_class": "EVENT", "type": "meeting",
              "chunk_id": "doc1_001", "doc_id": "doc1", "_domain": "journal", "_when": when,
              "_derivation": "stated"}
    observations, _ = ing._build_observations(
        [entity], [{"id": entity["id"], "properties": props or {}}], {}, SCHEMA, DOCUMENT)
    return observations[0]


@pytest.mark.parametrize("when, source, valid_from, precision", [
    (_when("2025-03-10", "phrase"), "phrase", "2025-03-10", "day"),
    (_when("2024-04-02", "model"), "model", "2024-04-02", "day"),
    (_when("2024-04", "phrase", precision="month"), "phrase", "2024-04", "month"),
    (_when(None, ""), "undated", "2025-03-12", "none"),
])
def test_a_linking_occasion_keeps_its_date_through_retime(when, source, valid_from, precision):
    before = _occasion(when)
    assert before["_valid_time_source"] == source
    assert before["_valid_from"] == valid_from and before["_valid_precision"] == precision

    (after,), dropped = retime_observations([before], DOCUMENT, SCHEMA)

    assert after == before  # every time key, and the key's date token, as built
    assert dropped == {}


def test_an_undated_occasion_has_no_token_in_its_key():
    undated = _occasion(_when(None, ""))
    assert "~" not in undated["key"]
    dated = _occasion(_when("2025-03-10", "phrase"))
    assert "~2025-03-10|" in dated["key"]


def test_a_phrase_date_keeps_its_own_end_not_the_documents():
    document = {**DOCUMENT, "_valid_to": "2025-12-31"}
    entity_when = _when("2025-03-10", "phrase", valid_to="2025-03-11")
    before = _occasion(entity_when)
    (after,), _ = retime_observations([before], document, SCHEMA)
    assert after["_valid_to"] == "2025-03-11"
    assert "_doc_valid_to" not in after


def test_a_date_property_filled_in_later_wins_over_the_phrase():
    before = _occasion(_when("2025-03-10", "phrase"))
    (after,), _ = retime_observations([{**before, "held_on": "2025-01-05"}], DOCUMENT, SCHEMA)
    assert after["_valid_from"] == "2025-01-05" and after["_valid_time_source"] == "property"
    assert "~2025-01-05|" in after["key"]


def test_a_date_property_filled_in_later_dates_an_undated_occasion():
    before = _occasion(_when(None, ""))
    (after,), _ = retime_observations([{**before, "held_on": "2025-01-05"}], DOCUMENT, SCHEMA)
    assert after["_valid_from"] == "2025-01-05" and after["_valid_time_source"] == "property"


def test_an_ordinary_observation_is_still_dated_by_its_document():
    plain = {"id": "x", "name": "Mara Quill", "entity_class": "PERSON", "_domain": "journal",
             "_valid_from": "1999-01-01", "_valid_time_source": "frontmatter"}
    (after,), _ = retime_observations([plain], DOCUMENT, SCHEMA)
    assert after["_valid_from"] == "2025-03-12"

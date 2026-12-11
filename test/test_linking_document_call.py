"""The narrowed document call (P4b Task 3, spec 2026-12-10 §6.7): one call per linking document,
only when it has described people or short names code left ambiguous; what it reveals becomes a
same-as proposal at commit, never a merge. The LLM seam is `ingest._llm_extract`; names invented."""
import pytest
from _neo4j_recorder import Recorder

import artmind.ingest as ing
from artmind import passage_store, projection
from artmind.linking.check import check_document
from artmind.linking.prompts import document_call

import _linking
from test_linking_extract_kg import MEETING, run_extract  # noqa: F401  (the fixture)

TEXT = "Mara met a man in grey and Edward Fowler at the harbour."


def _who(*refs):
    return [{"ref": r, "rel": "PARTICIPATES_IN"} for r in refs]


DESCRIBED = {
    "mentions": [{"m": 1, "span": "a man in grey", "described": {"class": "PERSON"}},
                 {"m": 2, "span": "Edward Fowler", "proposed": {"name": "Edward Fowler", "class": "PERSON"}}],
    "occasions": [{**MEETING, "context": TEXT, "who": _who("m1", "m2")}],
}

FOWLERS = "Edward Fowler and Alice Fowler met. Later Fowler left the harbour."
AMBIGUOUS = {
    "mentions": [{"m": 1, "span": "Edward Fowler", "proposed": {"name": "Edward Fowler", "class": "PERSON"}},
                 {"m": 2, "span": "Alice Fowler", "proposed": {"name": "Alice Fowler", "class": "PERSON"}},
                 {"m": 3, "span": "Fowler", "proposed": {"name": "Fowler", "class": "PERSON"}}],
    "occasions": [{**MEETING, "context": "Edward Fowler and Alice Fowler met.", "who": _who("m1", "m2", "m3")}],
}


def _obs(result, name):
    return next(o for o in result.observations if o["name"] == name)


def _commit(result, monkeypatch):
    monkeypatch.setattr(passage_store, "write_chunk_passages", lambda tx, cid, rows, **kw: len(rows))
    monkeypatch.setattr(projection, "keys_for_document", lambda tx, doc_id: set())
    tx = Recorder()
    summary = ing._commit_document_tx(tx, ing._load_staged(result.folder, "journal"), True)
    return tx, summary


def test_no_described_and_no_ambiguous_makes_no_document_call(run_extract):
    result = run_extract(TEXT, call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    assert result.document_calls == 0


def test_a_revealed_described_person_carries_the_named_key(run_extract):
    result = run_extract(TEXT, call1=DESCRIBED, schema=_linking.SURNAME_SCHEMA,
                         document={"described": [{"d": 1, "is": "N1"}]})
    assert result.document_calls == 1
    described, named = _obs(result, "a man in grey"), _obs(result, "Edward Fowler")
    assert described["_reveals"] == named["key"]
    assert named["key"].startswith("edward fowler#d-") and named["key"].endswith("|PERSON|journal")
    assert "_reveals" not in named


def test_the_commit_proposes_same_as_for_a_reveal(run_extract, monkeypatch):
    result = run_extract(TEXT, call1=DESCRIBED, document={"described": [{"d": 1, "is": "N1"}]})
    tx, summary = _commit(result, monkeypatch)
    proposals = tx.queries_containing("MERGE (p:SameAsProposal")
    assert len(proposals) == 1 and summary["reveals_proposed"] == 1
    params = proposals[0][1]
    named, described = _obs(result, "Edward Fowler")["key"], _obs(result, "a man in grey")["key"]
    assert params["source"] == "document" and params["canonical"] == named
    assert set(params["members"]) == {named, described}
    assert params["reason"].startswith("revealed in ")


def test_a_failing_proposal_never_fails_the_commit(run_extract, monkeypatch):
    result = run_extract(TEXT, call1=DESCRIBED, document={"described": [{"d": 1, "is": "N1"}]})
    import artmind.sameas as sameas

    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(sameas, "propose", boom)
    _, summary = _commit(result, monkeypatch)
    assert summary["reveals_proposed"] == 0


def test_an_ambiguous_short_name_folds_onto_the_chosen_option(run_extract):
    result = run_extract(FOWLERS, call1=AMBIGUOUS, schema=_linking.SURNAME_SCHEMA,
                         document={"ambiguous": [{"a": 1, "is": "N1"}]})
    assert result.document_calls == 1
    prompt = next(p for k, p in result.prompts if k == "document")
    assert "Alice Fowler | Edward Fowler" in prompt
    # N1 is Alice Fowler (named list sorted by class, name): "Fowler" became her observation
    assert {o["name"] for o in result.observations if o["entity_class"] == "PERSON"} == {
        "Alice Fowler", "Edward Fowler"}
    unanswered = run_extract(FOWLERS, call1=AMBIGUOUS, schema=_linking.SURNAME_SCHEMA, name="b",
                             document={"ambiguous": [{"a": 1, "is": None}]})
    assert {o["name"] for o in unanswered.observations if o["entity_class"] == "PERSON"} == {
        "Alice Fowler", "Edward Fowler", "Fowler"}


def test_an_answer_outside_the_list_is_dropped(run_extract):
    result = run_extract(TEXT, call1=DESCRIBED, document={"described": [{"d": 1, "is": "N9"}]})
    assert "_reveals" not in _obs(result, "a man in grey")
    assert result.file_result["drops"] == {"bad_link": 1}
    assert result.drops_json["items"][0]["reason"] == "bad_link"


def test_a_provider_failure_still_stages_the_document(run_extract):
    result = run_extract(TEXT, call1=DESCRIBED, document=RuntimeError("provider down"))
    assert result.staged is not None and result.document_calls == 1
    assert "_reveals" not in _obs(result, "a man in grey")
    assert "kg_error" not in result.file_result


def test_a_null_answer_reveals_nothing_and_drops_nothing(run_extract):
    result = run_extract(TEXT, call1=DESCRIBED, document={"described": [{"d": 1, "is": None}]})
    assert "_reveals" not in _obs(result, "a man in grey")
    assert "drops" not in result.file_result


# ── prompt and check, pure ───────────────────────────────────────────────────

NAMED = [("PERSON", "Alice Fowler"), ("PERSON", "Edward Fowler"), ("PLACE", "Pier")]
DESCRIBED_ROWS = [{"name": "a man in grey", "class": "PERSON", "context": "She met a man in grey."}]
AMBIGUOUS_ROWS = [{"name": "Fowler", "class": "PERSON", "options": ["Alice Fowler", "Edward Fowler"]}]


def test_the_prompt_numbers_every_list():
    prompt = document_call(DESCRIBED_ROWS, AMBIGUOUS_ROWS, NAMED, "CONTEXT")
    assert prompt.startswith("CONTEXT")
    for line in ("N1 PERSON Alice Fowler", "N3 PLACE Pier", 'D1 PERSON "a man in grey"',
                 "She met a man in grey.", 'A1 PERSON "Fowler"', "Alice Fowler | Edward Fowler"):
        assert line in prompt


@pytest.mark.parametrize("answer, reason", [
    ({"described": [{"d": 2, "is": "N1"}]}, "bad_link"),         # d outside the list
    ({"described": [{"d": 1, "is": "Alice"}]}, "bad_link"),      # is outside N...
    ({"described": [{"d": 1, "is": "N3"}]}, "bad_link"),         # class mismatch
    ({"ambiguous": [{"a": 1, "is": "N3"}]}, "bad_link"),         # not among the options
    ({"described": "x"}, "malformed"),
    ("nope", "malformed"),
])
def test_check_document_drops_what_does_not_hold(answer, reason):
    reveals, folds, drops = check_document(answer, DESCRIBED_ROWS, AMBIGUOUS_ROWS, NAMED)
    assert (reveals, folds) == ({}, {}) and dict(drops.counts) == {reason: 1}


def test_check_document_maps_names():
    reveals, folds, drops = check_document(
        {"described": [{"d": 1, "is": "N2"}], "ambiguous": [{"a": 1, "is": "N1"}]},
        DESCRIBED_ROWS, AMBIGUOUS_ROWS, NAMED)
    assert reveals == {"a man in grey": "Edward Fowler"} and folds == {"Fowler": "Alice Fowler"}
    assert not drops.counts

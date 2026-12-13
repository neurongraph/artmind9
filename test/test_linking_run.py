"""`linking.run.extract_text`: the per-text linking steps `update` and `reextract` share with ingest.
Every name is invented; the LLM is a fake `step` that records the prompts."""
import _linking
from test_linking_extract_kg import _resolve_links

from artmind.linking import run

TEXT = "Mara met Tobin Vale at Northwind Harbour last Monday."
CALL1 = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}, {"m": 2, "span": "Tobin Vale", "link": "@Tobin Vale"}],
         "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                        "context": TEXT, "derivation": "stated",
                        "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}, {"ref": "m2", "rel": "PARTICIPATES_IN"}]}]}


def _step(sent, answers):
    def step(name, build):
        prompt = build(TEXT)
        sent.append((name, prompt))
        answer = answers[name]
        return (None if answer is None else _resolve_links(answer, prompt)), answer is not None
    return step


def test_extract_text_runs_call1_then_call2_and_keeps_role_edges():
    sent = []
    call2 = {"relationships": []}
    out = run.extract_text(TEXT, _linking.SCHEMA, domain="journal", vocab=_linking.vocabulary(),
                           step=_step(sent, {"entities": CALL1, "relationships": call2}))
    assert [n for n, _ in sent] == ["entities", "relationships"]
    assert "KNOWN ENTITIES" in sent[0][1] and "Mara Quill" in sent[0][1]
    assert "RELATIONSHIP NAMES" in sent[1][1]
    assert {e["name"] for e in out.entities} >= {"Mara Quill", "Tobin Vale"}
    assert ("PARTICIPATES_IN", "who") in {(r["rel_type"], r["role"]) for r in out.relationships}
    assert out.failed == []


def test_a_failed_call1_returns_nothing_and_says_so():
    sent = []
    out = run.extract_text("x", _linking.SCHEMA, domain="d", vocab=_linking.vocabulary(),
                           step=lambda n, b: (sent.append(n), (None, False))[1])
    assert out.entities == [] and out.relationships == [] and out.failed == ["entities"]
    assert sent == ["entities"]


def test_a_failed_call2_keeps_entities_and_role_edges():
    out = run.extract_text(TEXT, _linking.SCHEMA, domain="d", vocab=_linking.vocabulary(),
                           step=_step([], {"entities": CALL1, "relationships": None}))
    assert out.failed == ["relationships"]
    assert out.entities and [r["role"] for r in out.relationships] == ["who", "who"]


def test_properties_step_runs_between_the_calls_only_when_given():
    order = []

    def step(name, build):
        order.append(name)
        answer = {"entities": CALL1, "relationships": {"relationships": []}}[name]
        return _resolve_links(answer, build(TEXT)), True

    def props(entities):
        order.append("properties")
        return [{"id": entities[0]["id"], "properties": {"held_on": "x"}}], True

    out = run.extract_text(TEXT, _linking.SCHEMA, domain="d", vocab=_linking.vocabulary(), step=step,
                           properties_step=props)
    assert order == ["entities", "properties", "relationships"]
    assert out.properties[0]["properties"] == {"held_on": "x"}

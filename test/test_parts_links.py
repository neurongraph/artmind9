"""Parts link to known names (P5b Task 2, spec 2026-12-10 §6.5 item 6). Invented text only."""
from _parts import PART_SCHEMA, POLICY
from artmind.linking.candidates import Candidate
from artmind.parts import classify
from artmind.parts.candidates import candidates
from artmind.structure import parse
from artmind.vocabulary import model as vocab_model
from artmind.vocabulary.model import Entry, Vocabulary

from test_linking_extract_kg import run_extract  # noqa: F401

SCHEMA = {
    **PART_SCHEMA, "domain": "journal",
    "entity_types": {
        **PART_SCHEMA["entity_types"],
        "POLICY_PROVISION": {**PART_SCHEMA["entity_types"]["POLICY_PROVISION"],
                             "relates_to": {"ROLE": ["APPROVED_BY", "OWNED_BY"]}},
    },
}
LINK_ONLY = {"mentions": [{"m": 1, "span": "Credit Committee", "link": "@Credit Committee"}]}
COMMITTEE = Entry("v-00000009", "Credit Committee", "ROLE", "accepted")


def _cands():
    return candidates(parse(POLICY), POLICY)


def _known(*entries):
    return [Candidate(i, e.id, e.name, e.entity_class, tuple(e.aliases), e.narrator, frozenset())
            for i, e in enumerate(entries, start=1)]


def _provision(number):
    return next(c for c in _cands() if c.number == number)


def test_the_prompt_lists_known_names_and_declared_relationships():
    cands = _cands()
    text = classify.prompt(cands, SCHEMA, POLICY, candidates=_known(COMMITTEE))
    assert "C1 Credit Committee (ROLE)" in text
    assert "APPROVED_BY" in text and "OWNED_BY" in text and '"links"' in text
    assert classify.PARTS_PROMPT_VERSION == 2


def test_the_prompt_is_unchanged_without_candidates():
    cands = _cands()
    assert classify.prompt(cands, SCHEMA, POLICY) == classify.prompt(cands, SCHEMA, POLICY, candidates=())
    assert "KNOWN NAMES" not in classify.prompt(cands, SCHEMA, POLICY)


def test_check_keeps_declared_links_and_drops_the_rest():
    cands = _cands()
    c = _provision("2.2")
    answer = [{"p": f"P{c.n}", "class": "POLICY_PROVISION", "links": [
        {"to": "C1", "relation": "approved-by"},
        {"to": "C9", "relation": "APPROVED_BY"},
        {"to": "C1", "relation": "KNOWS"},
        "junk",
    ]}]
    classified, drops = classify.check(answer, cands, SCHEMA, _known(COMMITTEE))
    assert classified[c.n]["links"] == [{"to": 1, "relation": "APPROVED_BY"}]
    assert dict(drops.counts) == {"bad_link": 1, "undeclared_relationship": 1, "malformed": 1}


def test_check_without_candidates_has_no_links_key():
    c = _provision("2.2")
    classified, _ = classify.check([{"p": f"P{c.n}", "class": "POLICY_PROVISION"}], _cands(), SCHEMA)
    assert "links" not in classified[c.n]


def _with_vocab():
    vocab_model.save(Vocabulary("journal", [COMMITTEE]))


def _answer(links):
    return [{"p": "P5", "class": "POLICY_PROVISION", "type": "approval_threshold",
             "properties": {"amount": "£50,000"}, "links": links}]


def _links(result):
    return [r for r in result.relationships if r["rel_type"] in ("APPROVED_BY", "OWNED_BY")]


def test_a_link_targets_the_observation_call_one_linked(run_extract):
    _with_vocab()
    result = run_extract(POLICY, schema=SCHEMA, parts=_answer([{"to": "C1", "relation": "APPROVED_BY"}]),
                         name="policy", call1=LINK_ONLY)
    prompt = next(p for kind, p in result.prompts if kind == "parts")
    assert "C1 Credit Committee (ROLE)" in prompt
    role = [o for o in result.observations if o.get("_vocabulary_id") == "v-00000009"]
    assert len(role) == 1
    part = next(o for o in result.observations if o.get("_part_number") == "2.2")
    (rel,) = _links(result)
    assert rel["source_observation_id"] == part["id"] and rel["target_observation_id"] == role[0]["id"]
    assert rel["source_id"] == part["id"] and rel["target_id"] == role[0]["id"]
    assert rel["_derivation"] == "stated" and rel["chunk_id"] == part["chunk_id"]
    assert result.file_result["parts"]["links"] == 1


def test_an_unlinked_candidate_gets_a_new_mention_observation(run_extract):
    _with_vocab()
    result = run_extract(POLICY, schema=SCHEMA, parts=_answer([{"to": "C1", "relation": "OWNED_BY"}]),
                         name="policy")
    role = [o for o in result.observations if o.get("_vocabulary_id") == "v-00000009"]
    assert len(role) == 1
    assert role[0]["name"] == "Credit Committee" and role[0]["entity_class"] == "ROLE"
    assert role[0]["_derivation"] == "stated"
    part = next(o for o in result.observations if o.get("_part_number") == "2.2")
    assert role[0]["chunk_id"] == part["chunk_id"]
    (rel,) = _links(result)
    assert rel["target_observation_id"] == role[0]["id"] and rel["rel_type"] == "OWNED_BY"
    assert result.file_result["parts"]["links"] == 1


def test_bad_links_are_dropped_with_their_reasons(run_extract):
    _with_vocab()
    result = run_extract(POLICY, schema=SCHEMA, name="policy", call1=LINK_ONLY,
                         parts=_answer([{"to": "C9", "relation": "APPROVED_BY"},
                                        {"to": "C1", "relation": "KNOWS"}]))
    assert not _links(result)
    assert result.file_result["drops"]["bad_link"] == 1
    assert result.file_result["drops"]["undeclared_relationship"] == 1
    assert result.file_result["parts"]["links"] == 0


def test_no_vocabulary_hit_means_no_known_names_block(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=[], name="policy")
    prompt = next(p for kind, p in result.prompts if kind == "parts")
    assert "KNOWN NAMES" not in prompt
    assert result.file_result["parts"] == {"candidates": 8, "classified": 0, "members": 0}

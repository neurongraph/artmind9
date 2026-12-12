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


MANAGER = Entry("v-00000010", "Branch Manager", "ROLE", "accepted")


SPLIT_POLICY = """# Lending Policy

## 1 Purpose
1.1 The Credit Committee owns this policy.
1.2 It is reviewed every year.
1.3 Exceptions are recorded.

## 2 Approval Limits
2.1 Small loans are approved locally.
2.2 Loans above £50,000 require approval by two officers.
2.3 The Branch Manager signs the record.
2.4 Records are kept for seven years.
"""


def _c_number(prompt, name):
    import re

    m = re.search(rf"^C(\d+) {name} \(ROLE\)$", prompt, re.M)
    return f"C{m.group(1)}" if m else None


def test_a_split_batch_resolves_each_half_against_its_own_names(run_extract):
    import re

    from artmind.extraction import TruncatedAnswer

    vocab_model.save(Vocabulary("journal", [COMMITTEE, MANAGER]))
    seen = []

    def parts(prompt):
        listed = len(re.findall(r"^P\d+ \[", prompt, re.M))
        kind = "whole" if listed > 4 else "half"
        seen.append((kind, _c_number(prompt, "Credit Committee"), _c_number(prompt, "Branch Manager")))
        if kind == "whole":
            raise TruncatedAnswer("parts")
        answer = []
        for m in re.finditer(r"^P(\d+) \[numbered_section\] [^\n]*: 2\.3 ", prompt, re.M):
            answer.append({"p": f"P{m.group(1)}", "class": "POLICY_PROVISION",
                           "links": [{"to": _c_number(prompt, "Branch Manager"), "relation": "APPROVED_BY"}]})
        for m in re.finditer(r"^P(\d+) \[numbered_section\] [^\n]*: 1\.1 ", prompt, re.M):
            answer.append({"p": f"P{m.group(1)}", "class": "POLICY_PROVISION",
                           "links": [{"to": _c_number(prompt, "Credit Committee"), "relation": "OWNED_BY"}]})
        return answer

    result = run_extract(SPLIT_POLICY, schema=SCHEMA, parts=parts, name="policy")
    assert result.staged is not None
    # the halves number the names differently from the whole batch (the point of the test)
    whole = seen[0]
    assert any(h[0] == "half" and h[1:] != whole[1:] for h in seen), seen
    ids = {o["id"]: o for o in result.observations}
    rels = {(ids[r["source_observation_id"]].get("_part_number") or ids[r["source_observation_id"]]["name"],
             r["rel_type"], ids[r["target_observation_id"]]["name"])
            for r in result.relationships if r["rel_type"] in ("APPROVED_BY", "OWNED_BY")}
    assert rels == {("1.1", "OWNED_BY", "Credit Committee"), ("2.3", "APPROVED_BY", "Branch Manager")}
    drops = result.file_result.get("drops") or {}
    assert not drops.get("bad_link") and not drops.get("undeclared_relationship")


def test_links_count_is_present_when_names_were_offered_but_nothing_classified(run_extract):
    _with_vocab()
    result = run_extract(POLICY, schema=SCHEMA, parts=[], name="policy")
    assert result.file_result["parts"]["links"] == 0


def test_no_vocabulary_hit_means_no_known_names_block(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=[], name="policy")
    prompt = next(p for kind, p in result.prompts if kind == "parts")
    assert "KNOWN NAMES" not in prompt
    assert result.file_result["parts"] == {"candidates": 8, "classified": 0, "members": 0}

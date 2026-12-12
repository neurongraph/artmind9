import json

from _parts import PART_SCHEMA, POLICY
from artmind.parts.candidates import candidates
from artmind.parts.classify import PARTS_PROMPT_VERSION, batches, check, part_classes, prompt
from artmind.structure import parse


def _cands():
    return candidates(parse(POLICY), POLICY)


def _by_name(cands, name):
    return next(c for c in cands if c.name == name)


def test_part_classes_in_schema_order():
    assert part_classes(PART_SCHEMA) == ["POLICY_PROVISION", "REQUIRED_DOCUMENTS"]
    assert PARTS_PROMPT_VERSION == 1


def test_prompt_lists_part_classes_types_measures_and_candidates():
    cands = _cands()
    text = prompt(cands, PART_SCHEMA, POLICY)
    assert "POLICY_PROVISION" in text and "REQUIRED_DOCUMENTS" in text
    assert "A rule the policy states." in text
    for t in ("approval_threshold", "obligation", "purpose"):
        assert t in text
    assert "amount" in text and "GBP" in text and "currency" in text and "EUR" in text
    assert "control_code" in text                      # the identifier
    assert "PERSON" not in text and "ROLE" not in text  # not part classes
    two_one = _by_name(cands, "Branch managers may approve loans up to £50,000")
    assert f"P{two_one.n} [numbered_section]" in text
    assert "Branch managers may approve loans up to £50,000." in text


def test_prompt_names_no_free_text_property():
    schema = json.loads(json.dumps(PART_SCHEMA))
    schema["entity_types"]["POLICY_PROVISION"]["properties"]["notes"] = {"description": "Free text notes"}
    text = prompt(_cands(), schema, POLICY)
    assert "notes" not in text and "Free text notes" not in text


def test_prompt_carries_context_block():
    assert "CONTEXT-BLOCK" in prompt(_cands(), PART_SCHEMA, POLICY, context_block="CONTEXT-BLOCK")


def test_batches_group_by_top_level_path_and_split_at_caps():
    cands = _cands()
    assert batches(cands, POLICY) == [cands]
    got = batches(cands, POLICY, max_candidates=2)
    assert [len(b) for b in got] == [2, 2, 2, 2]
    assert [c for b in got for c in b] == cands
    by_chars = batches(cands, POLICY, max_chars=50)
    assert len(by_chars) > 1 and [c for b in by_chars for c in b] == cands


def test_batches_split_on_different_top_level_sections():
    body = "# One\n\n## 1 Alpha\nText.\n\n# Two\n\n## 2 Beta\nText.\n"
    cands = candidates(parse(body), body)
    got = batches(cands, body)
    assert [[c.name for c in b] for b in got] == [["One", "Alpha"], ["Two", "Beta"]]


def _batch():
    return _cands()


def test_check_accepts_a_clean_answer():
    cands = _batch()
    c = _by_name(cands, "Branch managers may approve loans up to £50,000")
    answer = [{"p": f"P{c.n}", "class": "POLICY_PROVISION", "type": "Approval-Threshold",
               "properties": {"amount": "£50,000", "currency": "gbp", "control_code": "BM-1"}}]
    classified, drops = check(answer, cands, PART_SCHEMA)
    assert classified == {c.n: {"class": "POLICY_PROVISION", "type": "approval_threshold",
                                "properties": {"amount": "£50,000", "currency": "GBP", "control_code": "BM-1"}}}
    assert not drops.counts


def test_check_id_forms_normalise():
    cands = _batch()
    for form in (f"p{cands[1].n}", f"P0{cands[1].n}", str(cands[1].n)):
        classified, drops = check([{"p": form, "class": "POLICY_PROVISION"}], cands, PART_SCHEMA)
        assert list(classified) == [cands[1].n] and not drops.counts


def test_check_every_reason():
    cands = _batch()
    a, b = cands[1].n, cands[2].n
    answer = [
        "not an object",
        {"class": "POLICY_PROVISION"},                                              # no_id
        {"p": "P99", "class": "POLICY_PROVISION"},                                  # bad_link
        {"p": f"P{a}", "class": "POLICY_PROVISION", "type": "made_up",
         "properties": {"amount": "lots", "currency": "JPY", "nope": "x", "control_code": "Z9"}},
        {"p": f"P{a}", "class": "POLICY_PROVISION"},                                # duplicate_id
        {"p": f"P{b}", "class": "PERSON"},                                          # not_part_class
    ]
    classified, drops = check(answer, cands, PART_SCHEMA)
    assert dict(drops.counts) == {"malformed": 1, "no_id": 1, "bad_link": 1, "undeclared_type": 1,
                                  "bad_value": 2, "undeclared_property": 1, "duplicate_id": 1,
                                  "not_part_class": 1}
    assert classified == {a: {"class": "POLICY_PROVISION", "type": None, "properties": {"control_code": "Z9"}}}


def test_check_answer_not_a_list_is_malformed():
    classified, drops = check({"p": "P1"}, _batch(), PART_SCHEMA)
    assert classified == {} and drops.counts["malformed"] == 1


def test_answer_for_a_candidate_outside_the_batch_is_bad_link():
    cands = _batch()
    batch = cands[:3]
    classified, drops = check([{"p": f"P{cands[5].n}", "class": "POLICY_PROVISION"}], batch, PART_SCHEMA)
    assert classified == {} and drops.counts["bad_link"] == 1


def test_non_dict_properties_is_malformed():
    cands = _batch()
    classified, drops = check([{"p": f"P{cands[1].n}", "class": "POLICY_PROVISION", "properties": ["x"]}],
                              cands, PART_SCHEMA)
    assert drops.counts["malformed"] == 1 and list(classified) == [cands[1].n]

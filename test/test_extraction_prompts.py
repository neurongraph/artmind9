# test/test_extraction_prompts.py
from artmind.extraction_check.prompts import (PROMPT_VERSION, judge_prompt, parse_claims, parse_judged,
                                              score_chunk, summarise, writer_prompt)


def test_writer_prompt_carries_facts_and_no_text_instruction():
    p = writer_prompt('Entities:\n- PERSON "Dana Ortiz"')
    assert 'PERSON "Dana Ortiz"' in p and "never saw" in p and '"claims"' in p


def test_judge_prompt_carries_chunk_and_numbered_claims():
    p = judge_prompt("Dana Ortiz restarted the batch.", ["Dana Ortiz restarted a batch."])
    assert "Dana Ortiz restarted the batch." in p and "1. Dana Ortiz restarted a batch." in p
    assert '"recovered"' in p and '"role"' in p and '"date"' in p


def test_judge_prompt_with_no_claims():
    assert "(none)" in judge_prompt("Some text.", [])


def test_parse_claims_accepts_list_or_object_and_drops_blanks():
    assert parse_claims({"claims": ["a", " ", "b", 3]}) == ["a", "b", "3"]
    assert parse_claims(["a"]) == ["a"]
    assert parse_claims("nonsense") == []


def test_parse_judged_normalises():
    raw = {"claims": [
        {"claim": "Dana restarted the batch", "recovered": "YES",
         "role": {"present": True, "recovered": True}, "date": {"present": True, "recovered": False}},
        {"claim": "Lee signed off", "recovered": "maybe"},
        "junk",
        {"claim": "", "recovered": "yes"}]}
    assert parse_judged(raw) == [
        {"claim": "Dana restarted the batch", "recovered": "yes",
         "role": {"present": True, "recovered": True}, "date": {"present": True, "recovered": False}},
        {"claim": "Lee signed off", "recovered": "no",
         "role": {"present": False, "recovered": False}, "date": {"present": False, "recovered": False}}]


def test_parse_judged_rejects_a_non_answer():
    import pytest

    with pytest.raises(ValueError):
        parse_judged({"something": 1})


def _c(rec, role=None, date=None):
    return {"claim": "c", "recovered": rec,
            "role": {"present": role is not None, "recovered": bool(role)},
            "date": {"present": date is not None, "recovered": bool(date)}}


def test_score_chunk():
    s = score_chunk([_c("yes", role=True), _c("partial", date=False), _c("no", role=False), _c("yes")])
    assert s == {"claims": 4, "claims_share": round((2 + 0.5) / 4, 4),
                 "roles": 2, "roles_share": 0.5, "dates": 1, "dates_share": 0.0}


def test_score_chunk_without_roles_or_dates():
    s = score_chunk([_c("yes")])
    assert s["roles_share"] is None and s["dates_share"] is None
    assert score_chunk([])["claims_share"] is None


def test_summarise_is_the_mean_of_known_shares():
    chunks = [{"claims_share": 1.0, "roles_share": None, "dates_share": 0.5, "claims": 2, "roles": 0, "dates": 2},
              {"claims_share": 0.5, "roles_share": 1.0, "dates_share": None, "claims": 4, "roles": 1, "dates": 0},
              {"failed": "writer: timeout"}]
    assert summarise(chunks + [{"skipped": "no claims in passage"}]) == {"chunks_scored": 2, "failed": 1, "skipped": 1, "claims": 0.75, "roles": 1.0,
                                 "dates": 0.5, "counts": {"claims": 6, "roles": 1, "dates": 2}}
    assert PROMPT_VERSION == 1


def test_flag_accepts_true_and_yes_strings():
    raw = {"claims": [{"claim": "c", "recovered": "yes",
                       "role": {"present": "True", "recovered": "yes"},
                       "date": {"present": "YES", "recovered": "no"}}]}
    out = parse_judged(raw)[0]
    assert out["role"] == {"present": True, "recovered": True}
    assert out["date"] == {"present": True, "recovered": False}


def test_parse_claims_takes_claim_or_text_of_a_dict_item():
    assert parse_claims({"claims": [{"claim": "a"}, {"text": "b"}, {"other": "c"}, "d"]}) == ["a", "b", "d"]

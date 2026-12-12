"""`extract_kg` classifies and stages parts (P5a Task 6). Invented text only."""
import json
from pathlib import Path

import artmind.ingest as ing
from _parts import PART_SCHEMA, POLICY
from artmind.parts.keys import member_key

# the fixture of the linking tests
from test_linking_extract_kg import run_extract  # noqa: F401

SCHEMA = {**PART_SCHEMA, "domain": "journal"}

# A linked entity, so a --reextract has entity observations (the loss guard looks only at those).
MARA = "\nMara Quill signed it.\n"
MENTION = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]}

ANSWER = [
    {"p": "P4", "class": "POLICY_PROVISION", "type": "approval_threshold",
     "properties": {"amount": "£50,000", "control_code": "CTL-17"}},
    {"p": "P5", "class": "POLICY_PROVISION", "type": "approval_threshold",
     "properties": {"amount": "£50,000", "currency": "gbp"}},
    {"p": "P6", "class": "REQUIRED_DOCUMENTS"},
    {"p": "P8", "class": "POLICY_PROVISION", "type": "approval_threshold", "properties": {"amount": "£50,000"}},
]


def _parts_calls(result):
    return sum(1 for kind, _ in result.prompts if kind == "parts")


def test_classified_parts_are_staged_keyed_and_spanned(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="policy")
    assert result.staged is not None and result.parts_calls == 1
    folder = result.folder.name
    version = result.file_result["version"]
    obs = {o["name"]: o for o in result.observations
           if o["entity_class"] in ("POLICY_PROVISION", "REQUIRED_DOCUMENTS") and not o.get("_member_of")}
    first = obs["Branch managers may approve loans up to £50,000"]
    assert first["_key_identity"] == "ctl17"          # the declared identifier keys it
    assert first["key"] == "ctl17|POLICY_PROVISION|journal"
    assert first["type"] == "approval_threshold" and first["amount"] == "£50,000"
    assert (first["_part_kind"], first["_part_number"]) == ("numbered_section", "2.1")
    assert POLICY[first["_span_start"]:first["_span_end"]].startswith("2.1 Branch managers")
    second = obs["Loans above £50,000 require approval by the Credit Committee"]
    assert second["_key_identity"] == f"{folder}#2.2" and second["currency"] == "GBP"
    assert second["_part_number"] == "2.2" and second["_part_path"].endswith("2.2")
    row = obs["B"]
    path = row["_part_path"].replace(" › ", "/")
    assert row["_part_kind"] == "row" and row["_key_identity"] == f"{folder}@{version}#{path}/row:2"
    lst = obs["Required documents"]
    assert lst["_part_kind"] == "titled_list" and "type" not in lst
    members = [o for o in result.observations if o.get("_member_of")]
    assert [m["name"] for m in members] == ["Proof of identity", "Proof of address", "Credit Committee approval"]
    assert [m["_key_identity"] for m in members] == [member_key(lst["_key_identity"], k) for k in (1, 2, 3)]
    has = [r for r in result.relationships if r["rel_type"] == "HAS_MEMBER"]
    assert [r["source_observation_id"] for r in has] == [lst["id"]] * 3
    assert [r["target_observation_id"] for r in has] == [m["id"] for m in members]
    assert result.file_result["parts"] == {"candidates": 8, "classified": 4, "members": 3}


def test_the_parts_prompt_lists_the_candidates(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=[], name="policy")
    prompt = next(p for kind, p in result.prompts if kind == "parts")
    assert "P4 [numbered_section]" in prompt and "P6 [titled_list]" in prompt
    assert not any("_part_kind" in o for o in result.observations)
    assert result.file_result["parts"] == {"candidates": 8, "classified": 0, "members": 0}


def test_structure_json_is_unchanged_by_parts(run_extract):
    plain = run_extract(POLICY, schema=SCHEMA, parts=[], name="one")
    with_parts = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="two")
    assert (with_parts.folder / "structure.json").read_text() == (plain.folder / "structure.json").read_text()


def test_a_linking_schema_with_no_part_class_makes_no_parts_call(run_extract):
    schema = {**SCHEMA, "entity_types": {k: v for k, v in SCHEMA["entity_types"].items()
                                          if v.get("identity") != "part"}}
    result = run_extract(POLICY, schema=schema, parts=ANSWER, name="policy")
    assert result.staged is not None and result.parts_calls == 0
    assert "parts" not in result.file_result
    assert not any("_part_kind" in o for o in result.observations)


def test_open_mode_makes_no_parts_call(run_extract):
    schema = {k: v for k, v in SCHEMA.items() if k != "extraction"}
    result = run_extract(POLICY, schema=schema, parts=ANSWER, name="policy", entities=[])
    assert result.parts_calls == 0 and "parts" not in result.file_result


def test_a_failed_batch_refuses_the_file_and_keeps_the_previous_staging(run_extract):
    state = {"fail": False}

    def parts(prompt):
        if state["fail"]:
            raise RuntimeError("provider down")
        return ANSWER

    first = run_extract(POLICY + MARA, schema=SCHEMA, parts=parts, name="policy", call1=MENTION)
    before = (first.folder / "observations.json").read_bytes()
    cache = first.folder / "chunks" / first.file_result["sha256"]
    cached = sorted(p.name for p in (cache / "parts").iterdir())
    state["fail"] = True
    first.file_result["reextract"] = True
    assert ing.extract_kg(first.file_result, "journal", max_workers=1) is None
    assert "part classification" in first.file_result["kg_error"]
    assert (first.folder / "observations.json").read_bytes() == before
    assert sorted(p.name for p in (cache / "parts").iterdir()) == cached   # the stash was put back
    assert list((ing.LOGS_DIR / "reextract-stash").iterdir()) == []


def test_an_unreadable_batch_refuses_the_file(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts_ok=False, name="policy")
    assert result.staged is None and "part classification" in result.file_result["kg_error"]
    assert not (result.folder / "observations.json").exists()


def test_a_rerun_uses_the_cache_and_reextract_sets_it_aside(run_extract):
    first = run_extract(POLICY + MARA, schema=SCHEMA, parts=ANSWER, name="policy", call1=MENTION)
    assert first.parts_calls == 1
    files = list((first.folder / "chunks" / first.file_result["sha256"] / "parts").iterdir())
    assert len(files) == 1
    assert json.loads(files[0].read_text())["answer"] == ANSWER
    assert ing.extract_kg(first.file_result, "journal", max_workers=1) is not None
    assert _parts_calls(first) == 1      # no second call
    first.file_result["reextract"] = True
    assert ing.extract_kg(first.file_result, "journal", max_workers=1) is not None
    assert _parts_calls(first) == 2      # the cache was set aside


def test_a_changed_title_in_a_new_version_gains_the_version(run_extract):
    first = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="policy")
    folder = first.folder.name
    key = next(o["_key_identity"] for o in first.observations if o.get("_part_number") == "2.2")
    assert key == f"{folder}#2.2"
    note = Path(first.file_result["registered_path"])
    note.write_text(note.read_text().replace("Loans above £50,000 require", "Loans above £75,000 require"),
                    encoding="utf-8")
    file_result = ing.ingest_file(note, "m", "journal")
    assert file_result["version"] == 2
    assert ing.extract_kg(file_result, "journal", max_workers=1) is not None
    staged = json.loads((first.folder / "observations.json").read_text())
    keys = {o["_part_number"]: o["_key_identity"] for o in staged if o.get("_part_number")}
    assert keys["2.2"] == f"{folder}#2.2@2"
    assert keys["2.1"] == "ctl17"


# ── review fixes ─────────────────────────────────────────────────────────────

def _numbers(prompt):
    import re

    return [int(n) for n in re.findall(r"^P(\d+) \[", prompt, re.M)]


def _answer_for(prompt):
    shown = set(_numbers(prompt))
    return [a for a in ANSWER if int(a["p"][1:]) in shown]


def test_the_loss_guard_ignores_parts(run_extract):
    text = POLICY + "\nMara Quill signed it.\n"
    state = {"empty": False}

    def call1_for(chunk):
        if state["empty"]:
            return {}
        return {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]}

    first = run_extract(text, schema=SCHEMA, parts=ANSWER, call1_for=call1_for, name="policy")
    assert first.staged is not None
    before = (first.folder / "observations.json").read_bytes()
    state["empty"] = True
    first.file_result["reextract"] = True
    assert ing.extract_kg(first.file_result, "journal", max_workers=1) is None
    assert "no observations" in first.file_result["kg_error"]
    assert (first.folder / "observations.json").read_bytes() == before


def test_a_wrapped_or_empty_answer_is_read(run_extract):
    wrapped = run_extract(POLICY, schema=SCHEMA, parts={"parts": ANSWER}, name="w")
    assert wrapped.staged is not None and wrapped.file_result["parts"]["classified"] == 4
    for name, empty in (("e1", {}), ("e2", [])):
        result = run_extract(POLICY, schema=SCHEMA, parts=empty, name=name)
        assert result.staged is not None and result.file_result["parts"]["classified"] == 0


def test_a_wrong_shape_is_retried_once(run_extract):
    calls = []

    def parts(prompt):
        calls.append(1)
        return "oops" if len(calls) == 1 else ANSWER

    result = run_extract(POLICY, schema=SCHEMA, parts=parts, name="policy")
    assert result.staged is not None and len(calls) == 2
    assert result.file_result["parts"]["classified"] == 4


def test_a_wrong_shape_twice_refuses_and_caches_nothing(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=lambda prompt: "oops", name="policy")
    assert result.staged is None and "part classification" in result.file_result["kg_error"]
    cache = result.folder / "chunks" / result.file_result["sha256"] / "parts"
    assert not cache.exists() or not list(cache.iterdir())


def test_a_truncated_batch_is_split_in_half(run_extract):
    from artmind.extraction import TruncatedAnswer

    def parts(prompt):
        if len(_numbers(prompt)) > 4:
            raise TruncatedAnswer("parts")
        return _answer_for(prompt)

    result = run_extract(POLICY, schema=SCHEMA, parts=parts, name="policy")
    assert result.staged is not None and result.parts_calls == 3
    assert result.file_result["parts"] == {"candidates": 8, "classified": 4, "members": 3}


def test_a_truncated_single_candidate_refuses_the_file(run_extract):
    from artmind.extraction import TruncatedAnswer

    def parts(prompt):
        raise TruncatedAnswer("parts")

    result = run_extract(POLICY, schema=SCHEMA, parts=parts, name="policy")
    assert result.staged is None and "part classification" in result.file_result["kg_error"]


def test_unplaced_candidates_are_counted_and_warned(run_extract, monkeypatch):
    from loguru import logger

    import artmind.parts.candidates as pc

    monkeypatch.setattr(pc, "chunk_for", lambda start, chunks: None)
    seen = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    try:
        result = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="policy")
    finally:
        logger.remove(sink)
    assert result.file_result["parts"]["unplaced"] == 4
    assert sum("first chunk" in m for m in seen) == 1


def test_property_aliases_apply_to_an_answer(run_extract):
    schema = {**SCHEMA, "property_aliases": {"ceiling": "amount"}}
    answer = [{"p": "P5", "class": "POLICY_PROVISION", "properties": {"ceiling": "£50,000"}}]
    result = run_extract(POLICY, schema=schema, parts=answer, name="policy")
    part = next(o for o in result.observations if o.get("_part_number") == "2.2")
    assert part["amount"] == "£50,000"


def test_a_part_is_dated_like_any_observation_of_a_dated_document(run_extract):
    text = POLICY + "\nMara Quill signed it.\n"
    result = run_extract(text, schema=SCHEMA, parts=ANSWER, name="policy", document_date="2025-03-10",
                         call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    part = next(o for o in result.observations if o.get("_part_number") == "2.2")
    mara = next(o for o in result.observations if o["name"] == "Mara Quill")

    def dates(o):
        return {k: v for k, v in o.items() if k.startswith(("_valid", "_doc_valid"))}

    assert dates(part) == dates(mara) and part["_valid_from"] == "2025-03-10"


def test_call_one_never_offers_a_part_class(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="policy")
    call1 = [p for kind, p in result.prompts if kind == "call1"]
    assert call1
    for prompt in call1:
        assert "POLICY_PROVISION" not in prompt and "REQUIRED_DOCUMENTS" not in prompt


def test_structure_keyed_parts_are_marked_and_identifier_keyed_ones_are_not(run_extract):
    result = run_extract(POLICY, schema=SCHEMA, parts=ANSWER, name="policy")
    parts = [o for o in result.observations if o.get("_part_kind")]
    by_identifier = [o for o in parts if o["_key_identity"] == "ctl17"]
    assert by_identifier and all("_key_source" not in o for o in by_identifier)
    by_structure = [o for o in parts if o["_key_identity"] != "ctl17"]
    assert by_structure and all(o.get("_key_source") == "part" for o in by_structure)

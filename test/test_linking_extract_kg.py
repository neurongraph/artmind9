"""`extract_kg` under a schema that opts into `extraction: linking` (P4a Task 7): the linking
call and the relationships call replace the entities and relationships prompts, the
canonicalisation call is skipped, and what the code checks kept is what gets staged. The LLM seam
(`ingest._llm_extract`) answers by prompt kind; every name is invented."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import artmind.ingest as ing
import paths
from artmind.vocabulary import model as vocab_model

import _linking

NOTE = "Mara met Tobin Vale at Northwind Harbour last Monday."
MEETING = {"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
           "context": NOTE, "derivation": "stated"}


def _kind(prompt: str) -> str:
    if "KNOWN ENTITIES" in prompt:
        return "call1"
    if "RELATIONSHIP NAMES" in prompt:
        return "call2"
    if "held_on" in prompt:
        return "properties"
    return "entities"


def _resolve_links(answer, prompt: str):
    """Replace each `"@<entry name>"` link with the `C<n>` the prompt gave that name."""
    numbers = {}
    for line in prompt.splitlines():
        m = re.match(r"^\s+C(\d+) \S+ (.*)$", line)
        if m:
            numbers[m.group(2).split("  ")[0]] = f"C{m.group(1)}"

    def walk(value):
        if isinstance(value, dict):
            return {k: (numbers[v[1:]] if k == "link" and isinstance(v, str) and v.startswith("@") else walk(v))
                    for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    return walk(answer)


@pytest.fixture()
def run_extract(ingest_env, monkeypatch, tmp_path):
    """`run(text, ...)` stages one note through `extract_kg` and returns what was staged."""
    import yaml

    import artmind.extraction as extraction

    vault, _ = ingest_env
    monkeypatch.setattr(ing, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocabulary")
    vocab_model.save(_linking.vocabulary())
    monkeypatch.setattr(ing, "_embed_text", lambda model, text: [0.0, 0.1])

    def run(text, *, schema=None, call1=None, raw1=None, call2=None, properties=None,
            document_date=None, entities=None, name="a"):
        schema = dict(schema or _linking.SCHEMA)
        schema.setdefault("temporal", {"relative_anchor": "document.valid_from"})
        schemas = vault / "schemas"
        schemas.mkdir(exist_ok=True)
        (schemas / "journal_schema.yaml").write_text(yaml.safe_dump(schema), encoding="utf-8")
        monkeypatch.setattr(ing, "DOMAIN_SCHEMAS_DIR", schemas)
        note = vault / "notes" / f"{name}.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        front = f"---\n_valid_from: {document_date}\n---\n" if document_date else ""
        note.write_text(front + text + "\n", encoding="utf-8")

        prompts: list[tuple[str, str]] = []
        other: list[str] = []

        def llm(step_name, model, prompt, debug_dir):
            kind = _kind(prompt)
            prompts.append((kind, prompt))
            if kind == "call1":
                return (raw1 if raw1 is not None else _resolve_links(call1 or {}, prompt)), True
            if kind == "call2":
                return call2 or {"relationships": []}, True
            if kind == "entities":
                return (entities or []), True
            return (properties or []), True

        def refuse(model, prompt, *a, **k):
            other.append(prompt)
            raise RuntimeError("no provider in tests")

        monkeypatch.setattr(ing, "_llm_extract", llm)
        monkeypatch.setattr(extraction, "call_llm", refuse)
        file_result = ing.ingest_file(note, "m", "journal")
        folder = ing._document_staging_dir("journal", Path(file_result["registered_path"]),
                                           file_result.get("artmind_id") or "")
        staged = ing.extract_kg(file_result, "journal", max_workers=1)
        drops_path = ing.LOGS_DIR / "extraction-debug" / folder.parent.name / folder.name / "drops.json"

        def read(filename):
            p = folder / filename
            return json.loads(p.read_text()) if p.exists() else []

        return SimpleNamespace(
            staged=staged, file_result=file_result, prompts=prompts, other_calls=len(other),
            observations=read("observations.json"), relationships=read("relationships.json"),
            calls={k: sum(1 for kind, _ in prompts if kind == k) for k in ("call1", "call2")},
            drops_file_exists=drops_path.exists(),
            drops_json=json.loads(drops_path.read_text()) if drops_path.exists() else None,
        )

    return run


def _meeting(result):
    return next(o for o in result.observations if o["entity_class"] == "EVENT")


def test_linking_document_stages_linked_entities_occasions_and_roles(run_extract):
    result = run_extract(
        NOTE,
        call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"},
                            {"m": 2, "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
               "occasions": [{**MEETING, "when": "last Monday",
                              "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}],
                              "where": [{"ref": "m2", "rel": "OCCURS_AT"}]}]},
        call2={"relationships": [{"source": "m1", "target": "m2", "name": "LIVES_IN", "derivation": "inferred"}]},
        document_date="2025-03-12",
    )
    assert result.staged is not None
    obs = {o["name"]: o for o in result.observations}
    assert obs["Mara Quill"]["_vocabulary_id"] == "v-00000001"
    for key in ("_when", "_interpreted", "_label_of"):
        assert not any(key in o for o in result.observations)
    meeting = _meeting(result)
    assert meeting["_derivation"] == "stated"
    assert meeting["_valid_from"] == "2025-03-10" and meeting["_valid_time_source"] == "phrase"
    assert meeting["_valid_precision"] == "day"
    rels = {(r["rel_type"], r.get("role"), r.get("_derivation"))
            for r in result.relationships if r["rel_type"] != "EXTRACTED_FROM"}
    assert rels == {("PARTICIPATES_IN", "who", "stated"), ("OCCURS_AT", "where", "stated"),
                    ("LIVES_IN", None, "inferred")}
    # every edge ends on staged observation ids (rewritten with the chunk id), none on `m1`
    doc_id = result.file_result["artmind_id"]
    ends = {r["source_id"] for r in result.relationships} | {r["target_id"] for r in result.relationships}
    assert all(i.startswith(doc_id) for i in ends)
    assert result.calls == {"call1": 1, "call2": 1}  # no entities prompt
    assert result.other_calls == 0                   # and no canonicalisation call
    assert result.drops_file_exists is False         # nothing dropped
    assert "drops" not in result.file_result


def test_the_linking_prompt_offers_live_vocabulary_only(run_extract):
    result = run_extract(NOTE, call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    kinds = [k for k, _ in result.prompts]
    assert kinds[0] == "call1" and "entities" not in kinds
    call1 = next(p for k, p in result.prompts if k == "call1")
    assert "Mara Quill" in call1 and "Tobin Vale" in call1 and "Northwind Harbour" in call1
    assert "Old Name" not in call1  # a rejected entry is never offered
    assert NOTE in call1


def test_drops_are_written_and_counted(run_extract):
    result = run_extract("Mara walked.", call1={"mentions": [{"m": 1, "span": "Zed", "link": "@Mara Quill"}]})
    assert result.file_result["drops"] == {"span_missing": 1}
    assert result.drops_json["counts"] == {"span_missing": 1}
    assert result.drops_json["items"][0]["reason"] == "span_missing"


def test_undated_occasion_is_precision_none(run_extract):
    result = run_extract("We met at the harbour.", call1={"occasions": [
        {**MEETING, "context": "We met at the harbour."}]}, document_date="2025-03-12")
    meeting = _meeting(result)
    assert meeting["_valid_precision"] == "none"
    assert meeting.get("_valid_time_source") != "phrase"


def test_a_model_date_is_stamped_as_model(run_extract):
    text = "We met at the harbour in the spring of the second year."
    result = run_extract(text, call1={"occasions": [
        {**MEETING, "context": text, "when": "in the spring of the second year", "when_iso": "2024-04-02"}]},
        document_date="2025-03-12")
    meeting = _meeting(result)
    assert meeting["_valid_from"] == "2024-04-02" and meeting["_valid_time_source"] == "model"


def test_the_classs_own_date_property_wins_over_the_phrase(run_extract):
    """`held_on` is tagged `temporal: valid_from`: it dates the fact before any phrase does."""
    result = run_extract(NOTE, call1={"occasions": [{**MEETING, "when": "last Monday"}]},
                         properties=[{"id": "o1", "properties": {"held_on": "2025-01-05"}}],
                         document_date="2025-03-12")
    meeting = _meeting(result)
    assert meeting["_valid_from"] == "2025-01-05" and meeting["_valid_time_source"] == "property"


def test_an_answer_that_is_no_object_fails_the_step(run_extract):
    result = run_extract(NOTE, raw1=["not", "an", "object"])
    assert result.staged is None
    assert result.file_result["failed_chunks"] == [1]
    assert result.observations == []


def test_a_resumed_chunk_keeps_its_role_edges_and_drops(run_extract, monkeypatch):
    """Call 1 finished and call 2 failed: the retry runs call 2 only, over the chunk JSON on disk."""
    answers = {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}, {"m": 2, "span": "Zed", "link": "@Mara Quill"}],
               "occasions": [{**MEETING, "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]}
    calls = {"call2": 0}
    original = ing._extract_splitting

    def flaky(label, text, run, merge, depth=0):
        if label.endswith("_relationships"):
            calls["call2"] += 1
            if calls["call2"] == 1:
                return [], False
        return original(label, text, run, merge, depth)

    monkeypatch.setattr(ing, "_extract_splitting", flaky)
    result = run_extract(NOTE, call1=answers)
    assert result.staged is not None and calls["call2"] == 2
    assert result.calls["call1"] == 1  # the entities step was not redone
    assert {r["rel_type"] for r in result.relationships} >= {"PARTICIPATES_IN"}
    assert result.file_result["drops"] == {"span_missing": 1}


# ── interpreted text ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("sidecar, expected", [
    ({}, False),
    ({"conversion": {"repaired": [3]}}, True),
    ({"conversion": {"repaired": []}}, False),
    ({"preprocess": {"steps": [{"id": "names", "corrections": 2}]}}, True),
    ({"preprocess": {"steps": [{"id": "clean", "calls": 3, "cached": 0, "fell_back": False}]}}, True),
    ({"preprocess": {"steps": [{"id": "clean", "calls": 0, "cached": 4, "fell_back": False}]}}, True),
    ({"preprocess": {"steps": [{"id": "clean", "fell_back": True, "reason": "x"}]}}, False),
    ({"preprocess": {"steps": [{"id": "names", "corrections": 0}]}}, False),
])
def test_interpreted_text_is_read_from_the_conversion_record(tmp_path, sidecar, expected):
    (tmp_path / ing.CONVERSION_SIDECAR).write_text(json.dumps(sidecar), encoding="utf-8")
    assert ing._chunks_interpreted(tmp_path) is expected


def test_a_vault_note_is_never_interpreted(tmp_path):
    assert ing._chunks_interpreted(tmp_path) is False  # no conversion.json beside a note's chunks
    (tmp_path / ing.CONVERSION_SIDECAR).write_text("not json", encoding="utf-8")
    assert ing._chunks_interpreted(tmp_path) is False


def test_interpreted_text_turns_a_stated_edge_into_interpreted(run_extract, monkeypatch):
    monkeypatch.setattr(ing, "_chunks_interpreted", lambda chunks_dir: True)
    result = run_extract(
        NOTE,
        call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
               "occasions": [{**MEETING, "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]},
        document_date="2025-03-12")
    assert _meeting(result)["_derivation"] == "interpreted"
    assert {r.get("_derivation") for r in result.relationships if r["rel_type"] == "PARTICIPATES_IN"} == {"interpreted"}


# ── the open path is untouched ───────────────────────────────────────────────

# The entities and relationships prompts `extract_kg` sent for NOTE under this schema without
# `extraction:`, captured on the code before Task 7 changed `ingest.py` (test/data holds them
# verbatim: they are long).
EXPECTED_OPEN_PROMPTS = json.loads(
    (Path(__file__).parent / "data" / "linking_open_prompts.json").read_text(encoding="utf-8"))


@pytest.fixture()
def open_ingest_prompts(run_extract):
    open_schema = {k: v for k, v in _linking.SCHEMA.items() if k != "extraction"}
    result = run_extract(NOTE, schema=open_schema, entities=[{"id": "e1", "name": "Mara Quill", "entity_class": "PERSON"}],
                         document_date="2025-03-12")
    return SimpleNamespace(prompts=[p for _, p in result.prompts], result=result)


def test_open_schema_is_unchanged(open_ingest_prompts):
    assert open_ingest_prompts.prompts == EXPECTED_OPEN_PROMPTS
    assert open_ingest_prompts.result.drops_file_exists is False
    assert "drops" not in open_ingest_prompts.result.file_result

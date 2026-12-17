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
from artmind.extraction import TruncatedAnswer
from artmind.vocabulary import model as vocab_model

import _linking

NOTE = "Mara met Tobin Vale at Northwind Harbour last Monday."
MEETING = {"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
           "context": NOTE, "derivation": "stated"}


def _kind(prompt: str) -> str:
    if "Part classes:" in prompt:
        return "parts"
    if "DOCUMENT NAMES." in prompt:
        return "document"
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
            document_date=None, entities=None, name="a", call1_for=None, truncate_whole=False,
            document=None, parts=None, parts_ok=True, reextract=False):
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
        other: list[str] = []  # what reached the provider outside the three chunk steps

        def llm(step_name, model, prompt, debug_dir):
            kind = _kind(prompt)
            prompts.append((kind, prompt))
            if kind == "call1" and truncate_whole and "_p" not in step_name:
                raise TruncatedAnswer(step_name)  # the whole chunk's answer is cut off: it is split
            if kind == "call1" and call1_for is not None:
                return _resolve_links(call1_for(prompt.split("TEXT:", 1)[1]), prompt), True
            if kind == "call1":
                return (raw1 if raw1 is not None else _resolve_links(call1 or {}, prompt)), True
            if kind == "document":
                if isinstance(document, Exception):
                    raise document
                return (document if document is not None else {}), True
            if kind == "call2":
                return call2 or {"relationships": []}, True
            if kind == "parts":
                if not parts_ok:
                    return [], False
                return (parts(prompt) if callable(parts) else (parts or [])), True
            if kind == "entities":
                return (entities or []), True
            return (properties or []), True

        def refuse(model, prompt, *a, **k):
            other.append(prompt)  # the canonicalisation call, when a schema makes one
            return "{}"

        monkeypatch.setattr(ing, "_llm_extract", llm)
        monkeypatch.setattr(extraction, "call_llm", refuse)
        file_result = ing.ingest_file(note, "m", "journal")
        folder = ing._document_staging_dir("journal", Path(file_result["registered_path"]),
                                           file_result.get("artmind_id") or "")
        if reextract:
            file_result["reextract"] = True
        staged = ing.extract_kg(file_result, "journal", max_workers=1)
        drops_path = ing.LOGS_DIR / "extraction-debug" / folder.parent.name / folder.name / "drops.json"

        def read(filename):
            p = folder / filename
            return json.loads(p.read_text()) if p.exists() else []

        return SimpleNamespace(
            staged=staged, folder=folder, file_result=file_result, prompts=prompts, other_calls=len(other),
            other_prompts=other,
            observations=read("observations.json"), relationships=read("relationships.json"),
            calls={k: sum(1 for kind, _ in prompts if kind == k) for k in ("call1", "call2")},
            parts_calls=sum(1 for kind, _ in prompts if kind == "parts"),
            document_calls=sum(1 for kind, _ in prompts if kind == "document"),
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


def test_an_answer_with_nothing_in_it_succeeds_and_stages_no_observations(run_extract):
    result = run_extract(NOTE, call1={"mentions": []})
    assert result.staged is not None
    assert result.observations == []
    assert result.calls == {"call1": 1, "call2": 0}  # no entities, so no relationships call
    assert "failed_chunks" not in result.file_result and "drops" not in result.file_result


LONG = (
    "Mara met Tobin Vale at the old pier before sunrise, and they talked for a long while about the "
    "winter, the boats and the price of rope, until the first ferry came in and the gulls settled on the rail, loud and hungry and unbothered by the cold wind off the water.\n\n"
    "Later the tide turned and the crowd moved along Northwind Harbour toward the market, where the "
    "stalls were opening and the smell of bread and tar hung over the quay for an hour or more."
)


def _split_answer(text):
    if "Mara" in text:
        return {"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
                "occasions": [{**MEETING, "derivation": "inferred", "context": "",
                               "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]}
    return {"mentions": [{"m": 1, "span": "Northwind Harbour", "link": "@Northwind Harbour"}],
            "occasions": [{**MEETING, "what": "market walk", "derivation": "inferred", "context": "",
                           "where": [{"ref": "m1", "rel": "OCCURS_AT"}]}]}


def _chunk_json(result):
    import glob

    return json.loads(Path(glob.glob(str(result.folder / "chunks" / "*" / "chunk_001.json"))[0]).read_text())


def test_a_split_linking_answer_is_staged_with_consistent_ids(run_extract):
    result = run_extract(LONG, call1_for=_split_answer, truncate_whole=True, document_date="2025-03-12")
    assert result.staged is not None
    assert result.calls["call1"] == 3  # the whole chunk (cut off), then its two halves
    chunk = _chunk_json(result)
    ids = {e["id"] for e in chunk["entities"]}
    chunk_id = f"{result.file_result['artmind_id']}_001"
    assert {f"{chunk_id}_a1_m1", f"{chunk_id}_a2_m1", f"{chunk_id}_a1_o1", f"{chunk_id}_a2_o1"} <= ids
    edges = [r for r in result.relationships if r["rel_type"] in ("PARTICIPATES_IN", "OCCURS_AT")]
    assert {r["rel_type"] for r in edges} == {"PARTICIPATES_IN", "OCCURS_AT"}
    for r in edges:  # each edge joins staged entities
        assert r["source_id"] in ids and r["target_id"] in ids
    by_id = {e["id"]: e for e in chunk["entities"]}
    who = next(r for r in edges if r["rel_type"] == "PARTICIPATES_IN")
    assert (by_id[who["source_id"]]["name"], by_id[who["target_id"]]["name"]) == ("Mara Quill", "harbour meeting")
    assert who["source_id"].endswith("_a1_m1") and who["target_id"].endswith("_a1_o1")
    where = next(r for r in edges if r["rel_type"] == "OCCURS_AT")
    assert where["target_id"].endswith("_a2_m1") and where["source_id"].endswith("_a2_o1")


def test_a_label_names_the_staged_id_of_its_owner(run_extract):
    result = run_extract(NOTE, call1={
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
        "labels": [{"class": "EMOTION", "value": "joy", "of": 1, "span": "Mara"}]})
    by_name = {e["name"]: e for e in _chunk_json(result)["entities"]}
    assert by_name["joy"]["_label_of"] == by_name["Mara Quill"]["id"]
    assert by_name["joy"]["_label_of"].startswith(result.file_result["artmind_id"])


def test_a_label_relationship_is_staged_between_staged_ids(run_extract):
    result = run_extract(NOTE, call1={
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
        "labels": [{"class": "EMOTION", "value": "joy", "of": 1, "span": "Mara"}]})
    chunk = _chunk_json(result)
    by_name = {e["name"]: e for e in chunk["entities"]}
    feels = [r for r in chunk["relationships"] if r["rel_type"] == "FEELS"]
    assert [(r["source_id"], r["target_id"], r["_derivation"]) for r in feels] == \
        [(by_name["Mara Quill"]["id"], by_name["joy"]["id"], "stated")]
    assert all("_label_of" not in o for o in result.observations)


def test_proposed_and_described_names_are_scoped_to_the_document(run_extract):
    text = "Mara met a man in a grey suit and Pell Rowan at the harbour."
    result = run_extract(text, call1={
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"},
                     {"m": 2, "span": "a man in a grey suit", "described": {"class": "PERSON"}},
                     {"m": 3, "span": "Pell Rowan", "proposed": {"name": "Pell Rowan", "class": "PERSON"}}],
        "occasions": [{**MEETING, "context": text, "who": [
            {"ref": "m1", "rel": "PARTICIPATES_IN"}, {"ref": "m2", "rel": "PARTICIPATES_IN"},
            {"ref": "m3", "rel": "PARTICIPATES_IN"}]}]})
    obs = {o["name"]: o for o in result.observations}
    assert obs["Pell Rowan"]["_scope"] == "document" and "_described" not in obs["Pell Rowan"]
    assert obs["a man in a grey suit"]["_scope"] == "document"
    assert obs["a man in a grey suit"]["_described"] is True
    assert "_scope" not in obs["Mara Quill"] and "_described" not in obs["Mara Quill"]
    assert obs["Mara Quill"]["_vocabulary_id"] == "v-00000001" and "_vocabulary_id" not in obs["Pell Rowan"]


def test_an_unreadable_vocabulary_fails_the_file_and_restores_the_cache(run_extract):
    first = run_extract(NOTE, call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    assert first.staged is not None
    file_result = first.file_result
    cache = first.folder / "chunks" / file_result["sha256"]
    before = {f.name: f.read_bytes() for f in cache.iterdir()}
    rows = ing._get_chunk_statuses(file_result["sha256"])
    vocab_model.vocabulary_file("journal").write_text("format: [unclosed", encoding="utf-8")
    file_result["reextract"] = True

    assert ing.extract_kg(file_result, "journal", max_workers=1) is None

    assert "a.md" in file_result["kg_error"] and "journal.yaml" in file_result["kg_error"]
    assert {f.name: f.read_bytes() for f in cache.iterdir()} == before
    assert ing._get_chunk_statuses(file_result["sha256"]) == rows
    assert list((ing.LOGS_DIR / "reextract-stash").iterdir()) == []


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


def test_a_note_written_from_a_preprocessed_binary_is_interpreted_until_edited(tmp_path):
    from artmind.preprocess import note_output

    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    outcome = note_output.write_note_output(
        vault, source_rel="Inbox/call.m4a", source_sha256="abc", recipe_label="calls v1",
        prepared="Mara met Tobin Vale.", template="{dir}/{stem}.md")
    note = vault / outcome.note
    assert ing._prepared_note(note) is True
    note.write_text(note.read_text(encoding="utf-8") + "\nAn edit of mine.\n", encoding="utf-8")
    assert ing._prepared_note(note) is False  # edited: the user's own words now
    assert ing._prepared_note(tmp_path / "missing.md") is False


def test_a_hand_written_note_is_not_a_prepared_note(tmp_path):
    note = tmp_path / "n.md"
    note.write_text("---\ntitle: x\n---\nMara walked.\n", encoding="utf-8")
    assert ing._prepared_note(note) is False


def test_interpreted_text_turns_a_stated_edge_into_interpreted(run_extract, monkeypatch):
    monkeypatch.setattr(ing, "_chunks_interpreted", lambda chunks_dir: True)
    result = run_extract(
        NOTE,
        call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}],
               "occasions": [{**MEETING, "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]},
        document_date="2025-03-12")
    assert _meeting(result)["_derivation"] == "interpreted"
    assert {r.get("_derivation") for r in result.relationships if r["rel_type"] == "PARTICIPATES_IN"} == {"interpreted"}


# ── role edges resolve by observation id (final review) ──────────────────────

def _same_what_call1(text):
    return {
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"},
                     {"m": 2, "span": "Tobin Vale", "link": "@Tobin Vale"}],
        "occasions": [
            {"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
             "context": "On Friday Mara had lunch.", "derivation": "stated", "when": "On Friday",
             "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]},
            {"o": 2, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
             "context": "Tobin Vale came by last Monday.", "derivation": "stated", "when": "last Monday",
             "who": [{"ref": "m2", "rel": "PARTICIPATES_IN"}]},
        ],
    }


_SAME_WHAT_TEXT = "On Friday Mara had lunch. Tobin Vale came by last Monday."


def _committed_asserts(result):
    calls = []

    class TX:
        def run(self, q, **p):
            calls.append(p)

    document = {"id": result.file_result["artmind_id"]}
    ing._write_relation_observations(TX(), result.relationships, document, result.observations, recorded_at="t")
    key_of = {o["id"]: str(o["key"]) for o in result.observations}
    return [(key_of[c["src"]], key_of[c["tgt"]], c["rel_type"]) for c in calls]


def test_role_edges_commit_to_their_own_occasion(run_extract):
    result = run_extract(_SAME_WHAT_TEXT, call1_for=_same_what_call1, document_date="2025-03-12")
    assert result.staged is not None
    assert len([o for o in result.observations if o["entity_class"] == "EVENT"]) == 2
    asserts = _committed_asserts(result)
    by_person = {src: tgt for src, tgt, rel in asserts if rel == "PARTICIPATES_IN"}
    assert by_person, asserts
    mara = next(k for k in by_person if "mara" in k.lower())
    tobin = next(k for k in by_person if "tobin" in k.lower())
    assert "2025-03-07" in by_person[mara]
    assert "2025-03-10" in by_person[tobin]
    roles = [r for r in result.relationships if r["rel_type"] == "PARTICIPATES_IN"]
    assert roles and all(r.get("source_observation_id") and r.get("target_observation_id") for r in roles)


def test_a_linking_document_with_an_empty_vocabulary_warns_once(run_extract, monkeypatch):
    from loguru import logger

    seen: list[str] = []
    sink = logger.add(lambda m: seen.append(str(m)), level="WARNING")
    monkeypatch.setattr(vocab_model, "load", lambda domain: vocab_model.Vocabulary(domain, []))
    try:
        run_extract("We met at the harbour.", call1={"occasions": []}, document_date="2025-03-12")
    finally:
        logger.remove(sink)
    hits = [m for m in seen if "vocabulary" in m.lower() and "journal" in m]
    assert len(hits) == 1


def test_proposed_names_counts_the_distinct_document_scoped_keys(run_extract):
    text = "Mara met Pell Rowan at the harbour."
    result = run_extract(text, call1={"mentions": [
        {"m": 1, "span": "Mara", "link": "@Mara Quill"},
        {"m": 2, "span": "Pell Rowan", "proposed": {"name": "Pell Rowan", "class": "PERSON"}}]})
    scoped = {o["key"] for o in result.observations if "#d-" in o["key"].split("|")[0]}
    assert len(scoped) == 1
    assert result.file_result["proposed_names"] == 1


def test_an_undated_occasion_is_not_a_proposed_name(run_extract):
    text = "Mara met Pell Rowan at the harbour."
    result = run_extract(text, call1={
        "mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"},
                     {"m": 2, "span": "Pell Rowan", "proposed": {"name": "Pell Rowan", "class": "PERSON"}}],
        "occasions": [{"o": 1, "class": "EVENT", "what": "harbour meeting", "type": "meeting",
                       "context": "Mara met Pell Rowan at the harbour.", "derivation": "stated",
                       "who": [{"ref": "m1", "rel": "PARTICIPATES_IN"}]}]})
    events = [o for o in result.observations if o["entity_class"] == "EVENT"]
    assert events and "#d-" in events[0]["key"].split("|")[0]  # the occasion is document-keyed...
    assert result.file_result["proposed_names"] == 1  # ...but is not a name awaiting review


def test_no_proposed_names_is_not_reported(run_extract):
    result = run_extract(NOTE, call1={"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]})
    assert "proposed_names" not in result.file_result


def test_an_unstorable_declared_value_is_in_the_drop_log(run_extract):
    schema = {**_linking.SCHEMA, "entity_types": {
        **_linking.SCHEMA["entity_types"],
        "EVENT": {**_linking.SCHEMA["entity_types"]["EVENT"],
                  "properties": {"held_on": {"temporal": "valid_from"}, "actions": {}, "tags": {}}}}}
    result = run_extract(
        "We met at the harbour.", schema=schema,
        call1={"occasions": [{**MEETING, "context": "We met at the harbour."}]},
        properties=[{"id": "o1", "properties": {"actions": {"a": "x", "b": "y"}, "tags": ["ok", {"n": 1}]}}],
    )
    meeting = _meeting(result)
    assert "actions" not in meeting and meeting["tags"] == ["ok"]  # the entity stays
    assert result.file_result["drops"] == {"unstorable_value": 2}
    assert result.drops_json["counts"] == {"unstorable_value": 2}
    name = meeting["name"]
    assert sorted(i["item"] for i in result.drops_json["items"]) == [
        f"EVENT.actions ({name})", f"EVENT.tags ({name})"]


# --- P8c: a schema that breaks the contract is refused before any call or write -------------

_FAILING = {**_linking.SCHEMA,
            "entity_types": {**_linking.SCHEMA["entity_types"],
                             "PLACE": {"kind": "recurrent", "description": "A place."}}}  # no `identity:`


def test_a_schema_breaking_the_contract_is_refused_without_a_call_or_a_write(run_extract):
    result = run_extract(NOTE, schema=_FAILING, call1={"mentions": []})
    assert result.staged is None
    assert result.prompts == [] and result.other_calls == 0   # the LLM seam was never reached
    assert not result.folder.exists()                         # nothing staged
    error = result.file_result["kg_error"]
    assert "1 issue(s)" in error
    assert "journal.entity_types.PLACE" in error and "identity" in error
    assert "docs/schema-port-guide.md" in error


def test_a_chunks_only_schema_with_issues_is_never_refused(run_extract):
    schema = {**_FAILING, "graph_extraction": False}
    result = run_extract(NOTE, schema=schema)
    assert result.staged is not None
    assert "kg_error" not in result.file_result
    assert result.prompts == []  # chunks-only makes no LLM call, and was not refused


# --- a first-person domain needs its narrator before any call ------------------------------

_NARRATING = {**_linking.SCHEMA, "narrator": {"entity_class": "PERSON"}}


def _drop_narrator():
    vocab = _linking.vocabulary()
    for e in vocab.entries:
        e.narrator = False
    vocab_model.save(vocab)


def test_a_narrator_domain_without_a_narrator_is_refused_without_a_call_or_a_write(run_extract, monkeypatch):
    from artmind.vocabulary import status

    _drop_narrator()
    monkeypatch.setattr(status, "manifest_narrator", lambda: None)
    result = run_extract(NOTE, schema=_NARRATING, call1={"mentions": []})
    assert result.staged is None
    assert result.prompts == [] and result.other_calls == 0
    assert not result.folder.exists()
    assert "artmind vocabulary narrator --domain journal" in result.file_result["kg_error"]


def test_the_manifest_narrator_is_set_at_ingest(run_extract, monkeypatch):
    import yaml
    from artmind.vocabulary import status

    _drop_narrator()
    monkeypatch.setattr(status, "manifest_narrator", lambda: "Mara Quill")
    result = run_extract(NOTE, schema=_NARRATING, call1={"mentions": []})
    assert result.staged is not None
    saved = yaml.safe_load(vocab_model.vocabulary_file("journal").read_text())["entries"]
    assert [e["name"] for e in saved if e.get("narrator")] == ["Mara Quill"]
    assert [e["status"] for e in saved if e["name"] == "Mara Quill"] == ["accepted"]


def test_a_schema_without_a_narrator_key_is_unaffected(run_extract):
    _drop_narrator()
    assert run_extract(NOTE, call1={"mentions": []}).staged is not None


def test_an_html_page_is_converted_and_extracted_by_linking(run_extract, ingest_env, monkeypatch):
    """Master's html converter feeds the linking pipeline (merge check, 2026-12-17)."""
    pytest.importorskip("docling")
    vault, _ = ingest_env
    page = vault / "notes" / "page.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("<html><body><h1>Harbour</h1><p>" + NOTE + "</p></body></html>", encoding="utf-8")
    run_extract("seed")  # writes the schema and installs the LLM seam; its own note is ignored
    seen = []

    def llm(step_name, model, prompt, debug_dir):
        seen.append(_kind(prompt))
        if _kind(prompt) == "call1":
            return _resolve_links({"mentions": [{"m": 1, "span": "Mara", "link": "@Mara Quill"}]}, prompt), True
        return ({"relationships": []} if _kind(prompt) == "call2" else []), True

    monkeypatch.setattr(ing, "_llm_extract", llm)
    file_result = ing.ingest_file(page, "m", "journal")
    staged = ing.extract_kg(file_result, "journal", max_workers=1)
    folder = ing._document_staging_dir("journal", Path(file_result["registered_path"]),
                                       file_result.get("artmind_id") or "")
    assert staged is not None and "call1" in seen
    chunks = json.loads((folder / "chunks.json").read_text())
    assert any("Northwind Harbour" in c["text"] for c in chunks)
    obs = json.loads((folder / "observations.json").read_text())
    assert any(o.get("_vocabulary_id") == "v-00000001" for o in obs)

"""A re-extraction may never cost a note its previous extraction (spec
2026-10-18-extraction-loss-guard-design.md).

`--reextract` sets the chunk cache aside instead of deleting it, and
`extract_kg` refuses to replace staging while a chunk step is still failed, or
with nothing when an unchanged note had something. No Neo4j, no LLM: the
extraction seams are mocked as in test_vault_chunk_cache_merge.py, on a real
temp vault (`ingest_env`). Synthetic text only."""
import json
from pathlib import Path

import pytest

import artmind.ingest as ing
from conftest import stage_as_extracted

PRIOR_OBSERVATIONS = [{"id": "o1", "key": "alpha", "name": "Alpha"}]
PRIOR_RELATIONSHIPS = [{"source_id": "o1", "target_id": "c1", "rel_type": "EXTRACTED_FROM"}]


@pytest.fixture()
def stash_root(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    monkeypatch.setattr(ing, "LOGS_DIR", root)
    return root


def _rows(sha):
    conn = ing._get_db()
    try:
        return [tuple(r) for r in conn.execute(
            "SELECT doc_sha256, doc_id, chunk_seq, entities_status, properties_status,"
            " relationships_status, updated_at FROM kg_chunk_status WHERE doc_sha256 = ?"
            " ORDER BY chunk_seq", (sha,))]
    finally:
        conn.close()


def test_reset_moves_the_cache_aside_and_returns_a_stash(ingest_env, stash_root):
    cache = ing.KG_DIR / "general" / "a" / "chunks" / "sha-1"
    cache.mkdir(parents=True)
    (cache / "chunk_001.json").write_text('{"raw_entities": ["kept"]}', encoding="utf-8")
    ing._init_chunk_rows("sha-1", "doc-1", 1)
    ing._update_chunk_step("sha-1", 1, "entities", "ok")
    before = _rows("sha-1")

    stash = ing._reset_extraction_cache(cache, "sha-1")

    assert not cache.exists()
    assert ing._get_chunk_statuses("sha-1") == {}
    assert stash["rows"] == before
    assert Path(stash["dir"]).parent == stash_root / "reextract-stash"
    assert json.loads((Path(stash["dir"]) / "chunk_001.json").read_text()) == {"raw_entities": ["kept"]}


def test_restore_puts_the_cache_and_rows_back_over_a_failed_run(ingest_env, stash_root):
    cache = ing.KG_DIR / "general" / "a" / "chunks" / "sha-1"
    cache.mkdir(parents=True)
    (cache / "chunk_001.json").write_text('{"raw_entities": ["kept"]}', encoding="utf-8")
    ing._init_chunk_rows("sha-1", "doc-1", 1)
    ing._update_chunk_step("sha-1", 1, "entities", "ok")
    before = _rows("sha-1")
    stash = ing._reset_extraction_cache(cache, "sha-1")
    # what a failed re-extraction leaves behind
    cache.mkdir(parents=True)
    (cache / "chunk_001.json").write_text('{"raw_entities": []}', encoding="utf-8")
    ing._init_chunk_rows("sha-1", "doc-1", 1)
    ing._update_chunk_step("sha-1", 1, "entities", "failed")

    ing._restore_extraction_cache(stash, cache, "sha-1")

    assert json.loads((cache / "chunk_001.json").read_text()) == {"raw_entities": ["kept"]}
    assert _rows("sha-1") == before
    assert not Path(stash["dir"]).exists()


def test_restore_and_drop_accept_no_stash(ingest_env, stash_root):
    cache = ing.KG_DIR / "general" / "a" / "chunks" / "sha-1"
    cache.mkdir(parents=True)
    ing._restore_extraction_cache(None, cache, "sha-1")
    ing._drop_extraction_stash(None)
    assert cache.exists()


def test_drop_deletes_the_stash(ingest_env, stash_root):
    cache = ing.KG_DIR / "general" / "a" / "chunks" / "sha-1"
    cache.mkdir(parents=True)
    (cache / "chunk_001.json").write_text("{}", encoding="utf-8")
    stash = ing._reset_extraction_cache(cache, "sha-1")

    ing._drop_extraction_stash(stash)

    assert not Path(stash["dir"]).exists()


def test_reset_of_a_missing_cache_stashes_only_rows(ingest_env, stash_root):
    cache = ing.KG_DIR / "general" / "a" / "chunks" / "sha-1"
    stash = ing._reset_extraction_cache(cache, "sha-1")
    assert stash == {"dir": None, "rows": []}


# ── extract_kg end to end, LLM mocked ────────────────────────────────────────


def _schemas(vault, monkeypatch):
    schemas = vault / "schemas"
    schemas.mkdir(exist_ok=True)
    src = Path(ing.__file__).parent / "domains" / "schemas" / "general_schema.yaml"
    (schemas / "general_schema.yaml").write_text(src.read_text())
    monkeypatch.setattr(ing, "DOMAIN_SCHEMAS_DIR", schemas)


def _linking_answer(step_name, answer):
    """`llm(step_name)`'s `(entities as [{name, entity_class}], ok)` as the linking answer the
    step expects: each entity a proposed mention (its name is written in the notes below), an
    empty list the empty answer (`{"mentions": []}` / `{"relationships": []}`)."""
    items, ok = answer
    if not ok or not step_name.rsplit("_", 1)[-1] in ("entities", "relationships") or not isinstance(items, list):
        return items, ok
    if step_name.endswith("_relationships"):
        return {"relationships": items}, ok
    return {"mentions": [{"m": i, "span": e["name"], "proposed": {"name": e["name"], "class": e["entity_class"]}}
                         for i, e in enumerate(items, start=1)]}, ok


def _seams(monkeypatch, llm):
    """No embedder; `llm(step_name)` answers every LLM step (entities in the old list form,
    turned into the linking answer by `_linking_answer`)."""
    monkeypatch.setattr(ing, "_embed_text", lambda model, text: [0.0, 0.1])
    monkeypatch.setattr(ing, "build_properties_prompt",
                        lambda text, ents, schema, vocabulary=None, anchor_date=None: "p")
    monkeypatch.setattr(ing, "_llm_extract",
                        lambda step_name, model, prompt, debug_dir: _linking_answer(step_name, llm(step_name)))


def _note(vault, text="A synthetic note about Alpha meeting Beta.\n"):
    note = vault / "notes" / "a.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(text, encoding="utf-8")
    return note


def _previously_extracted(vault, monkeypatch, observations=PRIOR_OBSERVATIONS):
    """A note whose earlier extraction is staged (non-empty by default) with a
    complete chunk cache: the state a `--reextract` finds it in. Returns the
    re-extraction's file_result and the staging folder."""
    _schemas(vault, monkeypatch)
    note = _note(vault)
    first = ing.ingest_file(note, "m", "general")
    folder = stage_as_extracted(ing.KG_DIR, first)
    (folder / "observations.json").write_text(json.dumps(observations), encoding="utf-8")
    (folder / "relationships.json").write_text(json.dumps(PRIOR_RELATIONSHIPS), encoding="utf-8")
    result = ing.ingest_file(note, "m", "general", reextract=True)
    result["reextract"] = True
    cache = folder / "chunks" / result["sha256"]
    cache.mkdir(parents=True)
    (cache / "chunk_001.json").write_text('{"raw_entities": ["prior"]}', encoding="utf-8")
    ing._init_chunk_rows(result["sha256"], result["artmind_id"], 1)
    for step in ("entities", "properties", "relationships"):
        ing._update_chunk_step(result["sha256"], 1, step, "ok")
    return result, folder


def _snapshot(folder):
    return {name: (folder / name).read_bytes()
            for name in ("document.json", "observations.json", "relationships.json")}


def test_a_failed_reextraction_leaves_staging_cache_and_rows_as_they_were(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch)
    before_files, before_rows = _snapshot(folder), _rows(result["sha256"])
    _seams(monkeypatch, lambda step: ([], False))

    assert ing.extract_kg(result, "general", max_workers=1) is None

    assert _snapshot(folder) == before_files
    assert _rows(result["sha256"]) == before_rows
    cache = folder / "chunks" / result["sha256"]
    assert json.loads((cache / "chunk_001.json").read_text()) == {"raw_entities": ["prior"]}
    assert list((stash_root / "reextract-stash").iterdir()) == []


def test_an_exception_during_reextraction_restores_the_cache(ingest_env, monkeypatch, stash_root):
    """A step that raises is that chunk's failure, not the file's abort: the
    extraction is refused (None) and the stash put back, as for any failed step."""
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch)
    before_files = _snapshot(folder)

    def boom(step):
        raise RuntimeError("provider down")

    _seams(monkeypatch, boom)

    assert ing.extract_kg(result, "general", max_workers=1) is None

    assert result["failed_chunks"] == [1]
    assert _snapshot(folder) == before_files
    cache = folder / "chunks" / result["sha256"]
    assert json.loads((cache / "chunk_001.json").read_text()) == {"raw_entities": ["prior"]}
    assert list((stash_root / "reextract-stash").iterdir()) == []


def test_a_crash_outside_the_chunk_steps_still_restores_the_cache(ingest_env, monkeypatch, stash_root):
    """What the stash `except BaseException` guards now: a failure that is not a
    chunk step's (here the merge's canonicalization)."""
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch)
    before_files = _snapshot(folder)
    _seams(monkeypatch, lambda step: ([{"id": "e1", "entity_class": "Thing", "name": "Alpha"}], True)
           if step.endswith("_entities") else ([], True))

    def crash(*a, **k):
        raise RuntimeError("merge down")

    monkeypatch.setattr(ing, "_document_names", crash)
    with pytest.raises(RuntimeError, match="merge down"):
        ing.extract_kg(result, "general", max_workers=1)

    assert _snapshot(folder) == before_files


def test_a_first_ingest_with_failed_steps_stages_nothing_and_keeps_rows_for_resume(
    ingest_env, monkeypatch, stash_root,
):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_note(vault), "m", "general")
    _seams(monkeypatch, lambda step: ([], False))

    assert ing.extract_kg(result, "general", max_workers=1) is None

    folder = ing.KG_DIR / "general" / "a"
    assert not (folder / "observations.json").exists()
    assert ing._get_chunk_statuses(result["sha256"])[1]["entities_status"] == "failed"


def test_a_refused_reextraction_says_a_rerun_redoes_every_chunk(ingest_env, monkeypatch, stash_root):
    """The restore discards this run's finished chunks, so the message must not
    promise that a re-run redoes only the failed ones."""
    vault, _ = ingest_env
    result, _folder = _previously_extracted(vault, monkeypatch)
    _seams(monkeypatch, lambda step: ([], False))

    assert ing.extract_kg(result, "general", max_workers=1) is None

    assert "redoes every chunk" in result["kg_error"]
    assert "redo only those chunks" not in result["kg_error"]


def test_a_refused_first_extraction_says_a_rerun_redoes_only_the_failed_chunks(
    ingest_env, monkeypatch, stash_root,
):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_note(vault), "m", "general")
    _seams(monkeypatch, lambda step: ([], False))

    assert ing.extract_kg(result, "general", max_workers=1) is None

    assert "redo only those chunks" in result["kg_error"]
    assert "redoes every chunk" not in result["kg_error"]


# ── an unchanged note may not re-extract to nothing ──────────────────────────


def test_an_unchanged_note_that_reextracts_to_nothing_keeps_its_previous_extraction(
    ingest_env, monkeypatch, stash_root,
):
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch)
    before_files = _snapshot(folder)
    _seams(monkeypatch, lambda step: ([], True))  # every step "succeeds" with nothing

    assert ing.extract_kg(result, "general", max_workers=1) is None

    assert _snapshot(folder) == before_files
    cache = folder / "chunks" / result["sha256"]
    assert json.loads((cache / "chunk_001.json").read_text()) == {"raw_entities": ["prior"]}


def test_a_reextraction_over_an_empty_previous_result_is_staged_and_drops_the_stash(
    ingest_env, monkeypatch, stash_root,
):
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch, observations=[])
    _seams(monkeypatch, lambda step: ([], True))

    assert ing.extract_kg(result, "general", max_workers=1) == folder

    assert json.loads((folder / "observations.json").read_text()) == []
    cache = folder / "chunks" / result["sha256"]
    assert json.loads((cache / "chunk_001.json").read_text())["raw_entities"] == []
    assert list((stash_root / "reextract-stash").iterdir()) == []


def test_without_reextract_an_emptied_result_is_staged(ingest_env, monkeypatch, stash_root):
    """The guard is for an unchanged body only: a note whose text was cut down
    may legitimately extract to nothing."""
    vault, _ = ingest_env
    result, folder = _previously_extracted(vault, monkeypatch)
    result["reextract"] = False
    conn = ing._get_db()
    try:
        conn.execute("DELETE FROM kg_chunk_status WHERE doc_sha256 = ?", (result["sha256"],))
        conn.commit()
    finally:
        conn.close()
    _seams(monkeypatch, lambda step: ([], True))

    assert ing.extract_kg(result, "general", max_workers=1) == folder

    assert json.loads((folder / "observations.json").read_text()) == []


# ── raw answers stay out of the staging folder (review A4) ───────────────────


def test_a_failed_steps_raw_answer_is_saved_under_logs_not_in_staging(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_note(vault), "m", "general")
    monkeypatch.setattr(ing, "_embed_text", lambda model, text: [0.0, 0.1])
    monkeypatch.setattr("artmind.extraction.call_llm", lambda model, prompt, **k: "not json and not usable")
    monkeypatch.setattr("artmind.extraction.parse_json_response",
                        lambda text: (_ for _ in ()).throw(ValueError("unparseable")))

    assert ing.extract_kg(result, "general", max_workers=1) is None

    name = ing._document_staging_dir("general", Path(result["registered_path"]), result["artmind_id"]).name
    folder = ing.KG_DIR / "general" / name
    assert not list(folder.glob("debug_*.txt")), "the staging folder is committed"
    saved = list((stash_root / "extraction-debug" / "general" / name).glob("debug_*.txt"))
    assert saved and saved[0].read_text() == "not json and not usable"


# ── every refusal says why (review A6) ───────────────────────────────────────


def test_a_schema_that_is_not_yaml_is_the_files_kg_error(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_note(vault), "m", "general")
    (ing.DOMAIN_SCHEMAS_DIR / "general_schema.yaml").write_text("name: general\nentity_types: [\n")

    assert ing.extract_kg(result, "general", max_workers=1) is None
    assert "not valid YAML" in result["kg_error"]


def test_an_empty_reextraction_is_the_files_kg_error(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    result, _folder = _previously_extracted(vault, monkeypatch)
    _seams(monkeypatch, lambda step: ([], True))

    assert ing.extract_kg(result, "general", max_workers=1) is None
    assert "produced no observations" in result["kg_error"]


# ── the summary sidecar is staged with the extraction (review B11) ──────────


def _two_chunk_note(vault):
    return _note(vault, "# One\n\n" + "Alpha met Beta. " * 40 + "\n\n# Two\n\n" + "Gamma met Delta. " * 40 + "\n")


def _summary_seams(monkeypatch, chunk_answer):
    def llm(step):
        if step == "document_summary":
            return {"summary": "A note about four people.", "identifiers": ["Alpha"]}, True
        return chunk_answer(step)

    _seams(monkeypatch, llm)


def test_a_refused_extraction_does_not_write_the_summary_sidecar(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_two_chunk_note(vault), "m", "general", chunk_size=400)
    assert result["chunk_count"] > 1
    _summary_seams(monkeypatch, lambda step: ([], False))

    assert ing.extract_kg(result, "general", max_workers=1) is None
    assert not (ing.KG_DIR / "general" / "a" / ing.DOCUMENT_CONTEXT_FILE).exists()


def test_a_staged_extraction_writes_the_summary_sidecar_with_it(ingest_env, monkeypatch, stash_root):
    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_two_chunk_note(vault), "m", "general", chunk_size=400)
    _summary_seams(monkeypatch, lambda step: (
        [{"id": "e1", "entity_class": "Thing", "name": "Alpha"}], True) if step.endswith("_entities") else ([], True))

    folder = ing.extract_kg(result, "general", max_workers=1)

    sidecar = json.loads((folder / ing.DOCUMENT_CONTEXT_FILE).read_text())
    assert sidecar["summary"] == "A note about four people." and sidecar["identifiers"] == ["Alpha"]


def test_a_meta_without_the_occasion_rule_fails_the_file_once(ingest_env, monkeypatch, stash_root):
    """Spec 2026-11-15 §8: one kg_error naming the migration, no chunk step and no LLM call."""
    import artmind.prompt_builder as prompt_builder

    vault, _ = ingest_env
    _schemas(vault, monkeypatch)
    result = ing.ingest_file(_note(vault), "m", "general")
    monkeypatch.setattr(prompt_builder, "load_meta", lambda: {"kind_naming_rules": {}})
    calls = []
    monkeypatch.setattr(ing, "_llm_extract", lambda *a, **k: calls.append(a) or [])

    assert ing.extract_kg(result, "general", max_workers=1) is None
    assert "identity_naming_rules.occasion" in result["kg_error"]
    assert "temporal_v1 sunset" in result["kg_error"]
    assert calls == []

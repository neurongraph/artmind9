"""`artmind ingest preprocess` and the preprocess part of the ingest plan (spec 2026-12-05 §8.2,
§10). Converter, graph, provider and extraction stubbed; invented names and text only."""
import json
import shutil

import pytest
import yaml
from click.testing import CliRunner

import artmind.ingest as ing
import paths
from artmind import ingest_plan
from artmind.cli import cli
from artmind.preprocess.model import RecipeError
from conftest import _fake_docling, stage_as_extracted
from test_ingest_preprocess import SCHEMA, TRANSCRIPT, _body, _chunks, _setup, graph, llm  # noqa: F401


@pytest.fixture
def extracted(monkeypatch):
    calls = []
    monkeypatch.setattr(ing, "ingest_to_kg", lambda result, domain, *a, **k: calls.append((result, domain)) or True)
    monkeypatch.setattr(ing, "rebuild_projection", lambda domain=None, keys=None: {"domain": domain})
    return calls


def _bind(bound=True):
    schema = dict(SCHEMA, **({"preprocess": {"audio": "voice-note"}} if bound else {}))
    (paths.DOMAIN_SCHEMAS_DIR / "journal_schema.yaml").write_text(yaml.safe_dump(schema), encoding="utf-8")


def _invoke(*args):
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", *args, "--compact"])
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout.strip().splitlines()[-1])


def _ingest(source, monkeypatch, bodies=(TRANSCRIPT,)):
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling(list(bodies)))
    r = ing.ingest_file(source, "img", "journal", chunk_size=6000)
    stage_as_extracted(ing.KG_DIR, r, domain="journal")
    return r


def test_approved_correction_reaches_an_earlier_transcript(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    r1 = _ingest(source, monkeypatch)
    assert "Jonn" in _body(r1)
    from artmind import domain_config

    domain_config.write_name_correction("journal", "Jonn", "John", "PERSON")

    out = _invoke()
    assert [p["path"] for p in out["prepared"]] == [r1["provenance"]["source_path"]]
    assert out["prepared"][0]["version"] == r1["version"] + 1
    assert "John and Marlowe walked" in _body(r1)
    assert (_chunks(r1) / "raw.md").read_text() == TRANSCRIPT
    assert len(extracted) == 1 and extracted[0][1] == "journal"
    block = json.loads((_chunks(r1) / "conversion.json").read_text())["preprocess"]
    assert block["steps"][0]["corrections"] == 3
    stage_as_extracted(ing.KG_DIR, extracted[0][0], domain="journal")

    again = _invoke()
    assert again["prepared"] == [] and again["unchanged"] == [r1["provenance"]["source_path"]]
    assert len(extracted) == 1


def test_document_never_preprocessed_is_prepared_from_its_stored_body(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=False)
    r1 = _ingest(source, monkeypatch)
    assert not (_chunks(r1) / "raw.md").exists()
    _bind()

    out = _invoke()
    assert len(out["prepared"]) == 1
    assert (_chunks(r1) / "raw.md").read_text() == TRANSCRIPT
    assert "Marlowe" in _body(r1)


def test_missing_raw_after_preprocessing_is_skipped(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    r1 = _ingest(source, monkeypatch)
    (_chunks(r1) / "raw.md").unlink()
    before = _body(r1)

    out = _invoke()
    assert out["prepared"] == [] and "raw.md is missing" in out["skipped"][0]["reason"]
    assert _body(r1) == before and extracted == []


def test_unbound_document_is_skipped(tmp_path, monkeypatch, graph, llm, extracted):
    _, source = _setup(tmp_path, monkeypatch, bound=False)
    _ingest(source, monkeypatch)
    out = _invoke()
    assert "binds no preprocess recipe" in out["skipped"][0]["reason"]
    assert out["effect"]["changes"] == [] and out["effect"]["llm"]["calls"] == 0


def test_refuses_while_the_worker_runs(tmp_path, monkeypatch, graph, llm, extracted):
    import artmind.backfill as bf

    _, source = _setup(tmp_path, monkeypatch, bound=True)
    _ingest(source, monkeypatch)
    monkeypatch.setattr(bf, "worker_is_running", lambda: True)
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal"])
    assert r.exit_code == 1 and "worker is running" in r.output


# ── the plan (ingest sync --dryRun) ───────────────────────────────────────────


def _plan(source):
    return ingest_plan.plan_file(source, domain="journal", set_domain=None, fork=False, adopt=False,
                                 reextract=False, chunk_size=6000, root=None)


def test_plan_counts_estimated_preprocess_calls(tmp_path, monkeypatch):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    p = _plan(source)
    assert p["preprocess_calls"] == p["chunks"] == 1  # one per-paragraph step, one estimated chunk
    assert p["estimated"] is True
    effect = ingest_plan.effect_for({"files": [p], "errors": []}, model="m", stage_only=False, reextract=False)
    assert "1 preprocess call(s) send converted text to the configured provider" in effect.summary


def test_unbound_plan_has_no_preprocess_key(tmp_path, monkeypatch):
    _, source = _setup(tmp_path, monkeypatch, bound=False)
    p = _plan(source)
    assert "preprocess_calls" not in p
    effect = ingest_plan.effect_for({"files": [p], "errors": []}, model="m", stage_only=False, reextract=False)
    assert "preprocess" not in effect.summary


def test_missing_recipe_is_a_plan_error(tmp_path, monkeypatch):
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    shutil.rmtree(paths.DOMAIN_PREPROCESS_DIR / "voice-note")
    with pytest.raises(RecipeError, match="no preprocess recipe"):
        _plan(source)
    out = ingest_plan.plan_sync([source], domain_for=lambda f: "journal", set_domain=None, fork=False,
                                adopt=False, reextract=False, chunk_size=6000, root=None)
    assert "no preprocess recipe" in out["errors"][0]["error"]


def test_exact_count_from_kept_raw_text():
    from artmind.preprocess.store import LoadedRecipe
    from artmind.preprocess.model import parse_recipe

    data = {"name": "r", "version": 1, "applies_to": ["audio"], "steps": [
        {"id": "a", "kind": "names"},
        {"id": "b", "kind": "llm", "mode": "per_paragraph", "prompt": "b.md"},
        {"id": "c", "kind": "llm", "mode": "whole", "prompt": "c.md"}]}
    recipe = LoadedRecipe(parse_recipe(data, "r"), {"b.md": "x", "c.md": "x"}, None)
    assert ingest_plan.preprocess_calls(recipe, TRANSCRIPT, 99) == 3
    assert ingest_plan.preprocess_calls(recipe, None, 4) == 5

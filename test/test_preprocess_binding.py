"""Binding a domain to a preprocess recipe (spec 2026-12-05 §4.3). Synthetic schemas only."""
import json

import pytest
import yaml
from click.testing import CliRunner

import artmind.cli as cli_module
import paths
from artmind import schema_validate as sv
from artmind.cli import cli
from artmind.mart import validate as mv
from artmind.preprocess import store

RECIPE = """\
name: voice-note
version: 1
applies_to: [audio]
steps:
  - id: names
    kind: names
"""


@pytest.fixture()
def env(tmp_path, monkeypatch):
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    recipes = tmp_path / "preprocess"
    plan = tmp_path / "plan"
    plan.mkdir()
    monkeypatch.setattr(cli_module, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(paths, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(paths, "DOMAIN_PREPROCESS_DIR", recipes)
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", plan)
    monkeypatch.setattr(sv, "validate_all", lambda: {})
    monkeypatch.setattr(sv, "warn_all", lambda: {})
    monkeypatch.setattr(mv, "validate_all", lambda: {})
    monkeypatch.setattr(sv, "meta_template_warnings", lambda: [])
    return {"schemas": schemas, "recipes": recipes, "plan": plan, "tmp": tmp_path}


def _schema(env, name, **extra):
    data = {"name": name, "entity_types": {"PERSON": {"kind": "occurrent"}}, **extra}
    (env["schemas"] / f"{name}_schema.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")


def _recipe(env, text=RECIPE):
    d = env["tmp"] / "draft" / "voice-note"
    d.mkdir(parents=True, exist_ok=True)
    (d / "preprocess.yaml").write_text(text)
    store.save_recipe(d)


def _validate():
    r = CliRunner().invoke(cli, ["domains", "validate", "--compact"])
    return r, json.loads(next(line for line in r.stdout.splitlines() if line.startswith("{")))


def test_reader():
    assert sv.preprocess_binding({"preprocess": {"audio": "voice-note"}}) == {"audio": "voice-note"}
    assert sv.preprocess_binding({}) == {}
    assert sv.preprocess_binding({"preprocess": "x"}) == {}


def test_suffix_beats_group_and_children_do_not_inherit(env):
    _schema(env, "journal", preprocess={"audio": "voice-note", "m4a": "m4a-note"})
    assert sv.domain_preprocess_recipe("journal", "m4a") == "m4a-note"
    assert sv.domain_preprocess_recipe("journal", ".wav") == "voice-note"
    assert sv.domain_preprocess_recipe("journal", "pdf") is None
    assert sv.domain_preprocess_recipe("journal.work", "wav") is None
    assert sv.domain_preprocess_recipe("missing", "wav") is None


@pytest.mark.parametrize("bad", [["voice-note"], {"audio": ""}, {".m4a": "x"}, {"Audio": "x"}])
def test_malformed_key_is_a_schema_error(bad):
    errors = sv.validate_schema({"name": "j", "preprocess": bad}, {}, "j")
    assert any("j.preprocess" in e for e in errors)


def test_well_formed_key_is_not_a_schema_error():
    assert sv.validate_schema({"name": "j", "preprocess": {"audio": "voice-note"}}, {}, "j") == []


def test_clean_binding(env):
    _recipe(env)
    _schema(env, "journal", preprocess={"audio": "voice-note"})
    r, p = _validate()
    assert r.exit_code == 0, r.output
    assert p["ok"] is True and p["preprocess_bindings"] == {}


def test_missing_recipe_fails_validate(env):
    _schema(env, "journal", preprocess={"audio": "voice-note"})
    r, p = _validate()
    assert r.exit_code == 1
    assert "no preprocess recipe named 'voice-note'" in p["preprocess_bindings"]["journal"]["errors"][0]
    assert "broken preprocess binding" in r.stderr


def test_invalid_recipe_fails_validate(env):
    _recipe(env)
    f = env["recipes"] / "voice-note" / "preprocess.yaml"
    f.write_text(f.read_text().replace("kind: names", "kind: code"))
    _schema(env, "journal", preprocess={"audio": "voice-note"})
    _, p = _validate()
    assert "reserved" in p["preprocess_bindings"]["journal"]["errors"][0]


def test_source_type_not_in_applies_to(env):
    _recipe(env)
    _schema(env, "journal", preprocess={"pdf": "voice-note"})
    _, p = _validate()
    assert "does not list 'pdf'" in p["preprocess_bindings"]["journal"]["errors"][0]


def test_unknown_source_type_warns(env):
    _recipe(env, RECIPE.replace("[audio]", "[audio, xyz]"))
    _schema(env, "journal", preprocess={"xyz": "voice-note"})
    r, p = _validate()
    assert r.exit_code == 0
    assert "not a source type artmind ingests" in p["preprocess_bindings"]["journal"]["warnings"][0]


def test_undeclared_correction_class_warns(env):
    _schema(env, "journal")
    (env["plan"] / "journal.yaml").write_text("name_corrections: {PET: {Rexx: Rex}}\n")
    r, p = _validate()
    assert r.exit_code == 0
    assert "'PET' is not declared" in p["preprocess_bindings"]["journal"]["warnings"][0]


def test_setup_does_not_check_the_recipe(tmp_path, monkeypatch):
    # `setup` runs validate_all_or_raise: a binding to a recipe not pulled yet must not stop it.
    monkeypatch.setattr(paths, "DOMAIN_PREPROCESS_DIR", tmp_path / "none")
    d = tmp_path / "schemas"
    d.mkdir()
    data = {"name": "journal", "entity_types": {"PERSON": {"kind": "occurrent", "identity": "name"}},
            "preprocess": {"audio": "voice-note"}}
    (d / "journal_schema.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    sv.validate_all_or_raise(schemas_dir=d)
    data["preprocess"] = ["voice-note"]
    (d / "journal_schema.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(sv.SchemaValidationError):
        sv.validate_all_or_raise(schemas_dir=d)

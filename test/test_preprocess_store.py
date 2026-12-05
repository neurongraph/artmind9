"""Preprocess recipes on disk and the version guard (spec 2026-12-05 §4, plan amendment A1)."""
import pytest
import yaml

from artmind.preprocess import store
from artmind.preprocess.model import RecipeError, expand_applies_to

RECIPE = """\
name: voice-note
version: 1
description: Clean a spoken note.
applies_to: [audio]
steps:
  - id: names
    kind: names
    names: [Marlowe]
  - id: clean
    kind: llm
    mode: per_paragraph
    prompt: clean.md
    check: {max_shrink: 0.25, keep_numbers: true}
"""


@pytest.fixture
def recipes(tmp_path, monkeypatch):
    import paths

    d = tmp_path / "preprocess"
    monkeypatch.setattr(paths, "DOMAIN_PREPROCESS_DIR", d)
    return d


def _draft(tmp_path, text=RECIPE, prompt="Fix punctuation.\n\n{text}\n", name="voice-note"):
    d = tmp_path / "drafts" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "preprocess.yaml").write_text(text)
    if prompt is not None:
        (d / "clean.md").write_text(prompt)
    return d


def test_load_valid_recipe(tmp_path):
    loaded = store.load_recipe_dir(_draft(tmp_path))
    assert loaded.spec.name == "voice-note"
    assert [s.id for s in loaded.spec.steps] == ["names", "clean"]
    assert loaded.spec.steps[0].names == ("Marlowe",)
    assert loaded.prompts["clean.md"].startswith("Fix")


@pytest.mark.parametrize("edit, needle", [
    (lambda t: t.replace("version: 1", "version: 0"), "positive integer"),
    (lambda t: t.replace("name: voice-note", "name: other"), "folder name"),
    (lambda t: t.replace("[audio]", "[]"), "non-empty list"),
    (lambda t: t.replace("[audio]", "[.m4a]"), "suffix without the dot"),
    (lambda t: t.replace("kind: names", "kind: code"), "reserved and not built"),
    (lambda t: t.replace("kind: names", "kind: magic"), "kind must be one of"),
    (lambda t: t.replace("per_paragraph", "per_line"), "mode must be one of"),
    (lambda t: t.replace("max_shrink: 0.25", "max_shrink: 2"), "between 0 and 1"),
    (lambda t: t.replace("keep_numbers: true", "keep_dates: true"), "unknown check key"),
    (lambda t: t.replace("id: clean", "id: names"), "used twice"),
    (lambda t: t.replace("prompt: clean.md", "prompt: ../clean.md"), ".md file name"),
    (lambda t: t + "extra: 1\n", "unknown key"),
])
def test_parse_errors(tmp_path, edit, needle):
    with pytest.raises(RecipeError, match=needle):
        store.load_recipe_dir(_draft(tmp_path, edit(RECIPE)))


def test_missing_and_empty_prompt(tmp_path):
    with pytest.raises(RecipeError, match="clean.md is missing"):
        store.load_recipe_dir(_draft(tmp_path, prompt=None))
    with pytest.raises(RecipeError, match="empty"):
        store.load_recipe_dir(_draft(tmp_path, prompt="  \n"))


def test_audio_expands_to_audio_suffixes():
    assert {"m4a", "mp3", "wav"} <= expand_applies_to(["audio"])
    assert expand_applies_to(["pdf"]) == {"pdf"}


def test_save_new_recipe_stamps_saved(tmp_path, recipes):
    r = store.save_recipe(_draft(tmp_path))
    assert r["saved"] == "voice-note" and not r["replaced"]
    assert r["effect"]["undo"] == "artmind preprocess delete voice-note"
    stored = yaml.safe_load((recipes / "voice-note" / "preprocess.yaml").read_text())
    assert stored["saved"]["version"] == 1 and len(stored["saved"]["fingerprint"]) == 16
    assert (recipes / "voice-note" / "clean.md").is_file()
    assert store.load_recipe("voice-note").spec.version == 1
    # the draft's comments and layout survive above the stamp
    assert (recipes / "voice-note" / "preprocess.yaml").read_text().startswith(RECIPE)


def test_save_changed_without_bump_is_refused(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path))
    with pytest.raises(RecipeError, match="bump `version`"):
        store.save_recipe(_draft(tmp_path, prompt="Fix punctuation better.\n{text}\n"))


def test_save_downgrade_is_refused(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path, RECIPE.replace("version: 1", "version: 3")))
    with pytest.raises(RecipeError, match="downgrade"):
        store.save_recipe(_draft(tmp_path))


def test_save_same_content_same_version_and_bump_both_allowed(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path))
    assert store.save_recipe(_draft(tmp_path))["replaced"]
    r = store.save_recipe(_draft(tmp_path, RECIPE.replace("version: 1", "version: 2"), prompt="New.\n{text}\n"))
    assert r["version"] == 2 and r["effect"]["reversible"] is False


def test_draft_with_a_stamp_is_restamped(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path))
    copied = (recipes / "voice-note" / "preprocess.yaml").read_text().replace("version: 1\n", "version: 2\n", 1)
    store.save_recipe(_draft(tmp_path, copied, prompt="Changed.\n{text}\n"))
    assert store.load_recipe("voice-note").spec.saved["version"] == 2


def test_in_place_edit_without_bump_is_refused_on_load(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path))
    (recipes / "voice-note" / "clean.md").write_text("Edited in place.\n{text}\n")
    with pytest.raises(RecipeError, match="was not bumped"):
        store.load_recipe("voice-note")
    f = recipes / "voice-note" / "preprocess.yaml"
    f.write_text(f.read_text().replace("version: 1\n", "version: 2\n", 1))
    assert store.load_recipe("voice-note").spec.version == 2


def test_in_place_downgrade_is_refused_on_load(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path, RECIPE.replace("version: 1", "version: 2")))
    f = recipes / "voice-note" / "preprocess.yaml"
    f.write_text(f.read_text().replace("version: 2\n", "version: 1\n", 1))
    with pytest.raises(RecipeError, match="downgrade"):
        store.load_recipe("voice-note")


def test_dry_run_writes_nothing(tmp_path, recipes):
    r = store.save_recipe(_draft(tmp_path), dry_run=True)
    assert r["dry_run"] is True and r["effect"]["changes"][0]["kind"] == "preprocess_save"
    assert not (recipes / "voice-note").exists()


def test_delete(tmp_path, recipes):
    store.save_recipe(_draft(tmp_path))
    assert store.delete_recipe("voice-note", dry_run=True)["dry_run"] is True
    assert (recipes / "voice-note").is_dir()
    store.delete_recipe("voice-note")
    assert not (recipes / "voice-note").exists()
    with pytest.raises(RecipeError, match="no preprocess recipe"):
        store.delete_recipe("voice-note")


def test_load_unknown_and_bad_names(recipes):
    with pytest.raises(RecipeError, match="no preprocess recipe"):
        store.load_recipe("nope")
    with pytest.raises(RecipeError, match="not a valid recipe name"):
        store.load_recipe("../x")


def test_interrupted_save_is_recovered(tmp_path, recipes):
    from artmind.atomic_dir import _siblings

    store.save_recipe(_draft(tmp_path))
    target = recipes / "voice-note"
    _, old = _siblings(target)
    target.rename(old)  # a crash between the two renames leaves only the old copy aside
    store.save_recipe(_draft(tmp_path))
    assert store.load_recipe("voice-note").spec.version == 1
    assert store.recipe_folders() == [target]

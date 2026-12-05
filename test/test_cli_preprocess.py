"""`artmind preprocess validate|test|names list` (spec 2026-12-05 §8.1). Invented names only."""
import json
from contextlib import contextmanager

import pytest

import artmind.preprocess.llm_step as llm_step
import artmind.preprocess.names_step as names_step
from _preprocess_cli import RECIPE, draft, pp_home, run  # noqa: F401

TEXT = "[00:00:01] Jonn went home at 9.\n\n[00:00:20] Marlo stayed.\n"


@pytest.fixture
def no_graph(monkeypatch):
    @contextmanager
    def factory():
        class S:
            def run(self, *a, **k):
                class R:
                    def data(self):
                        return [{"name": "John", "entity_class": "PERSON", "aliases": [], "observations": 4}]

                return R()

        yield S()

    monkeypatch.setattr(names_step, "_default_session_factory", factory)


def test_validate_all_one_and_draft(pp_home):
    run("save", "--path", str(draft(pp_home)))
    out = run("validate")
    assert out["results"][0]["valid"] is True and out["results"][0]["steps"] == ["names", "clean"]
    assert run("validate", "voice-note")["results"][0]["version"] == 1
    bad = draft(pp_home, RECIPE.replace("kind: names", "kind: code"))
    out = run("validate", "--path", str(bad), code=1)
    assert out["results"][0]["valid"] is False and "reserved" in out["results"][0]["error"]


def test_test_dry_run_counts_and_calls_nothing(pp_home, monkeypatch):
    calls = []
    monkeypatch.setattr(llm_step, "_preprocess_llm", lambda m, p: calls.append(p) or p)
    f = pp_home / "note.md"
    f.write_text(TEXT)
    out = run("test", "--path", str(draft(pp_home)), "--file", str(f), "--domain", "journal", "--dryRun")
    assert out["dry_run"] is True and out["paragraphs"] == 2 and out["calls"] == 2
    assert "configured provider" in out["warnings"][0]
    assert calls == [] and not (pp_home / "logs").exists()


def test_test_runs_the_recipe_and_reports_counts(pp_home, monkeypatch, no_graph):
    import yaml

    import artmind.cli as cli_module

    schemas = pp_home / "schemas"
    schemas.mkdir()
    (schemas / "journal_schema.yaml").write_text(yaml.safe_dump(
        {"name": "journal", "entity_types": {"PERSON": {"kind": "occurrent", "identity": "name"}}}))
    monkeypatch.setattr(cli_module, "DOMAIN_SCHEMAS_DIR", schemas)
    monkeypatch.setattr(llm_step, "_preprocess_llm",
                        lambda m, p: p.split("TEXT:\n", 1)[1].replace("went", "walked"))
    (pp_home / "plan" / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    f = pp_home / "note.md"
    f.write_text(TEXT)
    out = run("test", "--path", str(draft(pp_home)), "--file", str(f), "--domain", "journal", "--showText")
    assert out["prepared"]["changed"] is True and out["raw"]["paragraphs"] == 2
    assert out["prepared_text"] == "[00:00:01] Jonn walked home at 9.\n\n[00:00:20] Marlowe stayed.\n"
    assert out["raw_text"] == TEXT
    assert [c["to"] for c in out["corrections"]] == ["Marlowe"]
    assert [p["heard"] for p in out["proposals"]] == ["Jonn"]
    assert f.read_text() == TEXT  # the input is never changed


def test_test_needs_a_converted_source(pp_home):
    f = pp_home / "memo.m4a"
    f.write_bytes(b"audio")
    r = run("test", "--path", str(draft(pp_home)), "--file", str(f), "--domain", "journal", code=1)
    assert "not been converted yet" in r.output


def test_test_needs_name_or_path(pp_home):
    f = pp_home / "note.md"
    f.write_text(TEXT)
    r = run("test", "--file", str(f), "--domain", "journal", code=2)
    assert "NAME or --path" in r.output


def _write_details(root, key, source_path, proposals, domain="journal"):
    import artmind.ingest as ing

    md = ing.MARKDOWNS_DIR
    (md / f"{key}.md").write_text(f"---\n_artmind_id: id-{key}\n_domain: {domain}\n---\n\nbody\n")
    chunks = md / f"{key}_chunks"
    chunks.mkdir(parents=True)
    (chunks / "conversion.json").write_text(json.dumps({"source_path": source_path, "source_type": "m4a",
                                                        "source_sha256": "x", "preprocess": {}}))
    (chunks / "preprocess.json").write_text(json.dumps({"proposals": proposals}))


def test_names_list_groups_and_hides_decided(pp_home, monkeypatch):
    import artmind.ingest as ing

    monkeypatch.setattr(ing, "MARKDOWNS_DIR", pp_home / "markdowns")
    (pp_home / "markdowns").mkdir()
    jonn = {"heard": "Jonn", "candidates": [{"name": "John", "class": "PERSON", "score": 0.75}], "at": [3, 40]}
    teo = {"heard": "Teodor", "candidates": [{"name": "Theodore", "class": "PERSON", "score": 0.857}], "at": [7]}
    marla = {"heard": "Marla", "candidates": [{"name": "Marlowe", "class": "PERSON", "score": 0.8}], "at": [1]}
    _write_details(pp_home, "a", "Audio/a.m4a", [jonn, teo])
    _write_details(pp_home, "b", "Audio/b.m4a", [dict(jonn, heard="jonn", at=[9]), marla])
    _write_details(pp_home, "c", "Other/c.m4a", [jonn], domain="work")
    (pp_home / "plan" / "journal.yaml").write_text(
        "name_corrections: {PERSON: {Marla: Marlowe}}\nname_rejections: [Teodor]\n")

    out = run("names", "list", "--domain", "journal")
    assert out["rows_total"] == 1 and out["truncated"] is False and out["documents_read"] == 2
    row = out["rows"][0]
    assert row == {"heard": "Jonn", "occurrences": 3, "documents": 2, "sources": ["Audio/a.m4a", "Audio/b.m4a"],
                   "candidates": [{"name": "John", "class": "PERSON", "score": 0.75}]}

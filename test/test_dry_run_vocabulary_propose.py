"""`vocabulary propose --dryRun`: counts documents, windows and calls; no LLM call, no file."""
import json

from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, stage, voc_home  # noqa: F401
from artmind.vocabulary import sources

ANSWER = {"things": [{"name": "Mara Quill", "class": "PERSON", "forms": ["Mara"]},
                     {"name": "Northwind Mills", "class": "ORGANIZATION", "forms": []},
                     {"name": "Ines Ward", "class": "PERSON", "forms": []}]}


def test_dry_run_makes_no_call_and_writes_nothing(voc_home, monkeypatch):
    stage(voc_home, "a", "Mara Quill came. Northwind Mills called.")
    stage(voc_home, "b", "Mara was late. Ines Ward waved.")
    calls = []
    monkeypatch.setattr(sources, "_call", lambda model, text: calls.append(1) or json.dumps(ANSWER))
    dry = run("propose", "--domain", "journal", "--dryRun")
    assert dry["dry_run"] is True and calls == [] and not (voc_home / "vocabulary").exists()
    assert not (voc_home / "logs").exists()
    assert_effect_shape(dry["effect"], llm_calls=1)
    assert dry["documents"] == 2 and dry["windows"] == 1 and dry["effect"]["llm"]["calls"] == 1
    real = run("propose", "--domain", "journal")
    assert calls == [1] and real["effect"] == dry["effect"]
    assert real["stats"] == {"added": 2, "updated": 0, "previously_rejected": 0, "document_scoped": 1}
    again = run("propose", "--domain", "journal", "--dryRun")
    assert again["effect"]["llm"]["calls"] == 0                     # answers are cached


def test_dry_run_leaves_an_existing_vocabulary_untouched(voc_home, monkeypatch):
    stage(voc_home, "a", "Mara Quill came.")
    f = seed(voc_home, {"id": "v-a", "name": "Tobin Vale", "class": "PERSON", "status": "accepted"})
    before = f.read_bytes()
    monkeypatch.setattr(sources, "_call", lambda model, text: (_ for _ in ()).throw(AssertionError("called")))
    run("propose", "--domain", "journal", "--dryRun")
    assert f.read_bytes() == before

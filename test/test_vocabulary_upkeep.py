"""Vocabulary upkeep (plan P4b task 8): extraction reads through `load_for`, `propose` lets a bug
propagate, an open-mode extraction removes a stale `drops.json`. Invented names only."""
from artmind.vocabulary import model as vocab_model, sources

from _vocabulary_cli import run, stage, voc_home  # noqa: F401
from test_linking_extract_kg import run_extract  # noqa: F401


def test_a_bug_in_the_provider_call_propagates_not_exit_1(voc_home, monkeypatch):
    stage(voc_home, "a", "Tobin Vale was here.")

    def bug(m, t):
        raise TypeError("programming error")
    monkeypatch.setattr(sources, "_call", bug)
    r = run("propose", "--domain", "journal", code=1)
    assert isinstance(r.exception, TypeError)


def test_linking_extraction_reads_the_vocabulary_through_load_for(run_extract, monkeypatch):
    seen = []
    real = vocab_model.load_for
    monkeypatch.setattr(vocab_model, "load_for", lambda d: seen.append(d) or real(d))
    run_extract("Mara walked.", call1={})
    assert seen == ["journal"]


def test_an_open_mode_extraction_removes_a_stale_drops_file(run_extract):
    first = run_extract("Mara walked.", call1={"mentions": [{"m": 1, "span": "Zed", "link": "@Mara Quill"}]})
    assert first.drops_file_exists
    open_schema = {"domain": "journal", "entity_types": {"PERSON": {"identity": "name", "description": "A person."}}}
    second = run_extract("Mara walked far.", schema=open_schema, entities=[])
    assert second.drops_file_exists is False

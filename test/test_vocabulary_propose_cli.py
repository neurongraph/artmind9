"""`vocabulary propose`: --match scope, unusable answers, provider failures, narrator status."""
import json

import yaml

from _vocabulary_cli import run, stage, voc_home  # noqa: F401
from artmind.vocabulary import sources
from artmind.vocabulary.model import Entry, Vocabulary

TOBIN = {"name": "Tobin Vale", "class": "PERSON", "forms": []}


def _answer(*things):
    return json.dumps({"things": list(things)})


def test_match_chooses_windows_but_counts_over_the_whole_domain(voc_home, monkeypatch):
    for f in ("a", "b", "c"):
        stage(voc_home, f, "Tobin Vale was here in " + f + ".")
    calls = []
    monkeypatch.setattr(sources, "_call", lambda m, t: calls.append(t) or _answer(TOBIN))
    dry = run("propose", "--domain", "journal", "--match", "b", "--dryRun")
    assert dry["effect"]["llm"]["calls"] == 1 and calls == []
    out = run("propose", "--domain", "journal", "--match", "b")
    assert len(calls) == 1
    assert out["stats"]["added"] == 1 and out["stats"]["document_scoped"] == 0
    entries = yaml.safe_load((voc_home / "vocabulary" / "journal.yaml").read_text())["entries"]
    assert [(e["name"], e["documents"], e["status"]) for e in entries] == [("Tobin Vale", 3, "pending")]


def test_windows_without_a_usable_answer_are_reported(voc_home, monkeypatch):
    stage(voc_home, "a", "Tobin Vale was here.")
    monkeypatch.setattr(sources, "_call", lambda m, t: "not json at all")
    out = run("propose", "--domain", "journal")
    assert any("1 windows got no usable answer; re-run to retry them" in w for w in out["warnings"])


def test_a_provider_failure_names_the_window_and_the_cache(voc_home, monkeypatch):
    stage(voc_home, "a", "Tobin Vale was here.")

    def boom(m, t):
        raise RuntimeError("provider down")
    monkeypatch.setattr(sources, "_call", boom)
    r = run("propose", "--domain", "journal", code=1)
    assert "window 1" in r.output and "cached" in r.output and "provider down" in r.output


def test_narrator_is_only_an_accepted_entry():
    e = Entry(id="v-1", name="A", entity_class="PERSON", status="pending", narrator=True)
    assert Vocabulary("journal", [e]).narrator() is None
    e.status = "accepted"
    assert Vocabulary("journal", [e]).narrator() is e


def test_one_long_document_counts_its_windows(voc_home, monkeypatch):
    """A single-document domain (a novel): a name in two windows recurs; one in one window does not."""
    para = "Tobin Vale walked along the harbour wall and looked at the boats. " * 30
    stage(voc_home, "novel", para + "\n\n" + para + "\n\nOnce, Wren Holt waved.")
    monkeypatch.setenv(sources.WINDOW_ENV, "2000")
    monkeypatch.setattr(sources, "_call", lambda m, t: _answer(TOBIN, {"name": "Wren Holt", "class": "PERSON", "forms": []}))
    out = run("propose", "--domain", "journal")
    assert out["counted_over"].endswith("windows of the one document")
    entries = yaml.safe_load((voc_home / "vocabulary" / "journal.yaml").read_text())["entries"]
    assert [e["name"] for e in entries] == ["Tobin Vale"] and entries[0]["documents"] >= 2
    assert out["stats"]["document_scoped"] == 1

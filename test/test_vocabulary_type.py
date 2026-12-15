"""A vocabulary entry's `type`: stored, checked against its class's declared types, shown to the linker."""
import json

import yaml

import paths
from _dry_run import assert_effect_shape
from _vocabulary_cli import run, seed, voc_home  # noqa: F401
from artmind.linking import candidates, prompts
from artmind.vocabulary import model, review

A = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "accepted", "documents": 3, "source": "proposal"}
B = {"id": "v-b", "name": "Northwind Mills", "class": "ORGANIZATION", "status": "pending", "documents": 2, "source": "proposal"}
CLOSED = """\
domain: journal
entity_types:
  PERSON: {identity: name, description: A person., type_examples: [friend, colleague]}
  ORGANIZATION: {identity: name, admit: always, description: An organisation., types: [employer, club]}
  EMOTION: {identity: category, description: A feeling.}
"""


def entries(f):
    return {e["id"]: e for e in yaml.safe_load(f.read_text())["entries"]}


def schema(root):
    (root / "schemas" / "journal_schema.yaml").write_text(CLOSED)


def test_type_round_trips_and_is_omitted_when_empty(voc_home):
    f = seed(voc_home, A, {**B, "type": "club"})
    v = model.load("journal")
    assert v.get("v-b").type == "club" and v.get("v-a").type == ""
    model.save(v)
    e = entries(f)
    assert e["v-b"]["type"] == "club" and "type" not in e["v-a"]


def test_retype_closed_list_refuses_another_value_and_examples_only_warn(voc_home):
    schema(voc_home)
    f = seed(voc_home, A, B)
    ok = run("retype", "v-b", "--domain", "journal", "--type", "club")
    assert entries(f)["v-b"]["type"] == "club" and ok["warnings"] == []
    bad = run("batch", "--domain", "journal",
              "--ops", json.dumps([{"action": "retype", "id": "v-b", "type": "bakery"},
                                   {"action": "retype", "id": "v-a", "type": "neighbour"}]))
    assert [r["id"] for r in bad["refused"]] == ["v-b"] and "bakery" in bad["refused"][0]["error"]
    assert entries(f)["v-a"]["type"] == "neighbour"       # type_examples: stored, with a warning
    assert any("neighbour" in w for w in bad["warnings"])
    assert entries(f)["v-b"]["type"] == "club"


def test_accept_with_type_and_dry_run_writes_nothing(voc_home):
    f = seed(voc_home, A, B)
    before = f.read_text()
    dry = run("accept", "v-b", "--domain", "journal", "--type", "employer", "--dryRun")
    assert dry["dry_run"] is True and f.read_text() == before
    assert_effect_shape(dry["effect"])
    run("accept", "v-b", "--domain", "journal", "--type", "employer")
    assert entries(f)["v-b"]["type"] == "employer"


def test_merge_keeps_a_type_and_reclass_clears_it_unless_given():
    v = model.Vocabulary("journal", [
        model.Entry("v-1", "Hilton", "LOCATION", type="venue"),
        model.Entry("v-2", "Hilton EGL", "LOCATION"),
        model.Entry("v-3", "Acme", "ORGANIZATION", type="employer")])
    merged, _ = review.merge(v, "v-2", "v-1")
    assert merged.get("v-2").type == "venue"
    moved, line = review.reclass(v, "v-3", "LOCATION")
    assert moved.get("v-3").type == "" and "cleared" in line


def test_split_copies_the_type():
    v = model.Vocabulary("journal", [model.Entry("v-1", "Acme", "ORGANIZATION", aliases=["Acme Ltd"], type="employer")])
    new, _ = review.split(v, "v-1", "Acme Ltd")
    assert [e.type for e in new.entries] == ["employer", "employer"]


def test_linking_prompt_shows_class_slash_type():
    v = model.Vocabulary("journal", [model.Entry("v-1", "Mara Quill", "PERSON", status="accepted", type="friend"),
                                     model.Entry("v-2", "Mara Mills", "PERSON", status="accepted")])
    schema = {"entity_types": {"PERSON": {"identity": "name", "description": "A person."}}}
    cands, _ = candidates.build("Mara Quill met Mara Mills", v, schema)
    text = prompts.call1("Mara Quill met Mara Mills", schema, cands)
    assert "PERSON/friend Mara Quill" in text and "PERSON Mara Mills" in text

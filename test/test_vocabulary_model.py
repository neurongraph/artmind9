import pytest
import yaml

import paths
from artmind.vocabulary import model
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError


@pytest.fixture
def voc_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocabulary")
    return tmp_path / "vocabulary"


def test_missing_file_is_an_empty_vocabulary(voc_dir):
    v = model.load("journal")
    assert v.domain == "journal" and v.entries == []


def test_round_trip_keeps_order_and_omits_empty_optionals(voc_dir):
    v = Vocabulary("journal", [])
    e = Entry(id=v.new_id("PERSON", "Mara Quill"), name="Mara Quill", entity_class="PERSON",
              aliases=["Mara"], documents=3)
    v.entries.append(e)
    model.save(v)
    raw = yaml.safe_load((voc_dir / "journal.yaml").read_text())
    assert raw["format"] == model.FORMAT and raw["domain"] == "journal"
    assert raw["entries"] == [{"id": e.id, "name": "Mara Quill", "class": "PERSON", "status": "pending",
                               "aliases": ["Mara"], "documents": 3, "source": "proposal"}]
    again = model.load("journal")
    assert again.entries == [e]


def test_ids_are_stable_and_never_collide():
    v = Vocabulary("journal", [])
    a = v.new_id("PERSON", "Mara Quill")
    assert a == Vocabulary("x", []).new_id("PERSON", "mara  quill") and a.startswith("v-")
    v.entries.append(Entry(id=a, name="Mara Quill", entity_class="PERSON"))
    b = v.new_id("PERSON", "Mara Quill")
    assert b != a


def test_forms_and_lookup():
    e = Entry(id="v-1", name="Mara Quill", entity_class="PERSON", aliases=["Mara", "M. Quill"])
    assert e.forms() == {"mara quill", "mara", "m quill"}
    v = Vocabulary("journal", [e])
    assert v.by_form("PERSON", "mara") == [e] and v.by_form("ORGANIZATION", "mara") == []
    assert v.get("v-1") is e
    with pytest.raises(VocabularyError, match="no entry v-9"):
        v.get("v-9")


@pytest.mark.parametrize("entries, message", [
    ([{"id": "v-1", "name": "A", "class": "PERSON", "status": "maybe"}], "status"),
    ([{"id": "v-1", "name": "A", "class": "PERSON"}, {"id": "v-1", "name": "B", "class": "PERSON"}], "duplicate id"),
    ([{"id": "v-1", "name": "", "class": "PERSON"}], "name"),
    ([{"id": "v-1", "name": "A", "class": "PERSON", "narrator": True},
      {"id": "v-2", "name": "B", "class": "PERSON", "narrator": True}], "one narrator"),
    ([{"id": "v-1", "name": "A", "class": "PERSON"}, {"id": "v-2", "name": "a", "class": "PERSON"}],
     "same name"),
])
def test_invalid_files_are_refused(voc_dir, entries, message):
    voc_dir.mkdir()
    (voc_dir / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": entries}))
    with pytest.raises(VocabularyError, match=message):
        model.load("journal")


def test_same_name_is_allowed_with_different_disambiguators(voc_dir):
    voc_dir.mkdir()
    (voc_dir / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": [
        {"id": "v-1", "name": "Sam Reed", "class": "PERSON", "disambiguator": "neighbour"},
        {"id": "v-2", "name": "Sam Reed", "class": "PERSON", "disambiguator": "colleague"}]}))
    assert len(model.load("journal").entries) == 2


def test_bad_domain_name_is_refused():
    with pytest.raises(VocabularyError, match="domain"):
        model.vocabulary_file("../etc")


def test_classes_are_the_name_identity_classes():
    schema = {"entity_types": {
        "PERSON": {"identity": "name"}, "EMOTION": {"identity": "category"},
        "MEETING": {"identity": "occasion"}, "CLAUSE": {"identity": "part"}, "ORGANIZATION": {"kind": "recurrent"}}}
    assert model.classes(schema) == ["ORGANIZATION", "PERSON"]


def _write(voc_dir, body):
    voc_dir.mkdir(exist_ok=True)
    (voc_dir / "journal.yaml").write_text(yaml.safe_dump(body))


def test_empty_entries_is_an_empty_vocabulary(voc_dir):
    _write(voc_dir, {"format": 1, "domain": "journal", "entries": None})
    assert model.load("journal").entries == []


@pytest.mark.parametrize("extra, message", [
    ({"documents": True}, "documents"),
    ({"narrator": "yes"}, "narrator"),
])
def test_bad_scalar_values_are_refused(voc_dir, extra, message):
    _write(voc_dir, {"format": 1, "domain": "journal",
                     "entries": [{"id": "v-1", "name": "A", "class": "PERSON", **extra}]})
    with pytest.raises(VocabularyError, match=message):
        model.load("journal")


@pytest.mark.parametrize("entries", [{}, 0])
def test_non_list_entries_are_refused(voc_dir, entries):
    _write(voc_dir, {"format": 1, "domain": "journal", "entries": entries})
    with pytest.raises(VocabularyError, match="entries list"):
        model.load("journal")


def test_file_for_another_domain_is_refused(voc_dir):
    _write(voc_dir, {"format": 1, "domain": "banking", "entries": []})
    with pytest.raises(VocabularyError, match="domain"):
        model.load("journal")


def test_new_id_skips_ids_listed_in_merged_ids():
    taken = Vocabulary("journal", []).new_id("PERSON", "Ada Vale")
    v = Vocabulary("journal", [Entry(id="v-k", name="Kept", entity_class="PERSON", merged_ids=[taken])])
    assert v.new_id("PERSON", "Ada Vale") != taken


def test_check_refuses_a_live_id_listed_in_merged_ids():
    v = Vocabulary("journal", [
        Entry(id="v-a", name="A", entity_class="PERSON", merged_ids=["v-b"]),
        Entry(id="v-b", name="B", entity_class="PERSON"),
    ])
    with pytest.raises(VocabularyError, match="merged"):
        model.check(v)


def test_split_alias_round_trips(voc_dir):
    v = Vocabulary("journal", [Entry(id="v-a", name="A", entity_class="PERSON", split_from="v-z",
                                     split_alias="Ay")])
    model.save(v)
    assert model.load("journal").get("v-a").split_alias == "Ay"


def test_split_alias_is_trimmed_on_load(voc_dir):
    voc_dir.mkdir(parents=True)
    (voc_dir / "journal.yaml").write_text(
        "format: 1\ndomain: journal\nentries:\n- {id: v-a, name: Ana, class: PERSON, split_alias: '  Ay '}\n")
    assert model.load("journal").get("v-a").split_alias == "Ay"

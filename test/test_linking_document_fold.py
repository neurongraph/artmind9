from artmind.linking.document import fold_variants, title_words
from artmind.schema_validate import validate_schema

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def ent(name, cls="PERSON", **kw):
    return {"name": name, "entity_class": cls, "_scope": "document", **kw}


def test_case_spacing_and_title_fold():
    mapping, ambiguous = fold_variants([ent("Mr Fowler"), ent("mr  fowler"), ent("Fowler")], {})
    assert set(mapping.values()) == {"Fowler"} and ambiguous == []


def test_surname_folds_onto_the_one_full_name():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Fowler"), ent("Mr Fowler")], {})
    assert mapping == {"Fowler": "Edward Fowler", "Mr Fowler": "Edward Fowler"} and ambiguous == []


def test_two_full_names_leave_the_surname_ambiguous():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Alice Fowler"), ent("Fowler")], {})
    assert "Fowler" not in mapping
    assert ambiguous == [{"name": "Fowler", "class": "PERSON", "options": ["Alice Fowler", "Edward Fowler"]}]


def test_classes_never_fold_together():
    mapping, _ = fold_variants([ent("Harbour", "PLACE"), ent("Harbour", "PERSON")], {})
    assert mapping == {}


def test_linked_and_described_entities_are_left_alone():
    mapping, _ = fold_variants([ent("Fowler"), {"name": "Edward Fowler", "entity_class": "PERSON",
                                                "_vocabulary_id": "v-1"},
                                ent("a man in grey", _described=True)], {})
    assert mapping == {}


def test_titles_are_overridable():
    assert title_words({"name_titles": ["Herr"]}) == ("herr",)
    mapping, _ = fold_variants([ent("Herr Vale"), ent("Vale")], {"name_titles": ["Herr"]})
    assert set(mapping.values()) == {"Vale"}


def test_name_titles_validated():
    bad = {"domain": "d", "name_titles": "Mr", "entity_types": {}}
    assert any("name_titles" in e for e in validate_schema(bad, META, "d"))
    ok = {"domain": "d", "name_titles": ["Mr"], "entity_types": {}}
    assert not [e for e in validate_schema(ok, META, "d") if "name_titles" in e]

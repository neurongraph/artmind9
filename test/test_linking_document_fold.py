from artmind.linking.document import fold_variants, title_words
from artmind.schema_validate import validate_schema

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


P = {"surname_classes": ["PERSON"]}


def ent(name, cls="PERSON", **kw):
    return {"name": name, "entity_class": cls, "_scope": "document", **kw}


def test_case_spacing_and_title_fold():
    mapping, ambiguous = fold_variants([ent("Mr Fowler"), ent("mr  fowler"), ent("Fowler")], {})
    assert set(mapping.values()) == {"Fowler"} and ambiguous == []


def test_surname_folds_onto_the_one_full_name():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Fowler"), ent("Mr Fowler")], P)
    assert mapping == {"Fowler": "Edward Fowler", "Mr Fowler": "Edward Fowler"} and ambiguous == []


def test_two_full_names_leave_the_surname_ambiguous():
    mapping, ambiguous = fold_variants([ent("Edward Fowler"), ent("Alice Fowler"), ent("Fowler")], P)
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


def test_surname_folding_is_opt_in_per_class():
    names = [ent("Harbour", "PLACE"), ent("North Harbour", "PLACE"),
             ent("Bank", "ORG"), ent("Northwind Bank", "ORG")]
    assert fold_variants(names, P) == ({}, [])
    assert fold_variants(names, {}) == ({}, [])
    mapping, _ = fold_variants([ent("Mr Vale", "PLACE"), ent("vale", "PLACE")], {})
    assert mapping == {"Mr Vale": "Vale", "vale": "Vale"}


def test_surname_is_the_raw_last_token():
    mapping, _ = fold_variants([ent("Sean O'Neil"), ent("O'Neil"), ent("Neil")], P)
    assert mapping == {"O'Neil": "Sean O'Neil"}


def test_first_word_match_makes_it_ambiguous():
    mapping, ambiguous = fold_variants([ent("Vale"), ent("Vale Tobin"), ent("Ash Vale")], P)
    assert mapping == {}
    assert ambiguous == [{"name": "Vale", "class": "PERSON", "options": ["Ash Vale", "Vale Tobin"]}]


def test_spelling_prefers_mixed_case():
    mapping, _ = fold_variants([ent("edward fowler"), ent("Edward Fowler"), ent("EDWARD FOWLER")], {})
    assert set(mapping.values()) == {"Edward Fowler"}


def test_surname_classes_validated():
    base = {"domain": "d", "entity_types": {"PERSON": {"kind": "recurrent", "description": "p"}}}
    assert any("surname_classes" in e for e in validate_schema({**base, "surname_classes": "PERSON"}, META, "d"))
    assert any("surname_classes" in e for e in validate_schema({**base, "surname_classes": ["GHOST"]}, META, "d"))
    assert not [e for e in validate_schema({**base, "surname_classes": ["PERSON"]}, META, "d")
                if "surname_classes" in e]

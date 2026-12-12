"""P6 Task 1: schema readers for roles and families, and the stated predicate."""
from artmind.graph_query import stated_predicate
from artmind.schema_validate import declares_roles, family_classes_types, role_classes


def _schema() -> dict:
    return {
        "entity_types": {
            "EVENT": {
                "identity": "occasion",
                "types": {"joined": {"family": "transition"}, "lunch": {"family": "social"}},
                "relates_to": {"PLACE": [{"name": "HELD_AT", "role": "where"}],
                               "CLAUSE": [{"name": "CITES", "role": "about"}]},
            },
            "PERSON": {
                "identity": "name",
                "relates_to": {"EVENT": [{"name": "ATTENDED", "role": "who"}]},
            },
            "PLACE": {"identity": "name"},
            "CLAUSE": {"identity": "part",
                       "relates_to": {"EVENT": [{"name": "MENTIONS_WHO", "role": "who"}]}},
        }
    }


def test_declares_roles():
    assert declares_roles(_schema())
    assert not declares_roles({"entity_types": {"A": {"relates_to": {"B": ["KNOWS"]}}}})
    assert not declares_roles({})


def test_role_classes():
    assert role_classes(_schema(), "who") == ["PERSON"]
    assert role_classes(_schema(), "where") == ["PLACE"]
    assert role_classes(_schema(), "why") == []


def test_role_classes_never_returns_a_part_class():
    schema = _schema()
    schema["entity_types"]["EVENT"]["relates_to"]["CLAUSE"] = [{"name": "X", "role": "who"}]
    assert role_classes(schema, "who") == ["PERSON"]


def test_role_classes_sorted_by_count_then_name():
    schema = _schema()
    schema["entity_types"]["GROUP"] = {"identity": "name"}
    schema["entity_types"]["EVENT"]["relates_to"]["GROUP"] = [
        {"name": "HOSTED_BY", "role": "who"}, {"name": "JOINED_BY", "role": "who"}]
    assert role_classes(schema, "who") == ["GROUP", "PERSON"]


def test_family_classes_types():
    assert family_classes_types(_schema(), "transition") == {"EVENT": ["joined"]}
    assert family_classes_types(_schema(), "nothing") == {}


def test_stated_predicate():
    assert stated_predicate("r") == "coalesce(r._derivation, 'stated') <> 'inferred'"

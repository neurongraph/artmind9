"""The schema contract for schema-led extraction (plan P1; spec 2026-12-10 §7, §11)."""
import pytest

from artmind import schema_validate as sv

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def _schema(**classes):
    return {"name": "s", "entity_types": classes}


# ── Task 1: identity part ────────────────────────────────────────────────────

def test_part_is_a_valid_identity():
    schema = _schema(PROVISION={"kind": "recurrent", "identity": "part", "types": ["rule"]})
    assert sv.validate_schema(schema, META) == []
    assert sv.class_identity(schema, "PROVISION") == "part"


def test_identity_tools_apply_to_every_kind_but_part():
    schema = _schema(
        PERSON={"kind": "recurrent"},
        EVENT={"kind": "occurrent"},
        EMOTION={"kind": "recurrent", "identity": "category"},
        PROVISION={"kind": "recurrent", "identity": "part", "types": ["rule"]},
    )
    assert sv.identity_tools_apply(schema, "PERSON")
    assert sv.identity_tools_apply(schema, "EVENT")
    assert sv.identity_tools_apply(schema, "EMOTION")
    assert not sv.identity_tools_apply(schema, "PROVISION")
    assert sv.classes_without_identity_tools(schema) == {"PROVISION"}


def test_meta_describes_every_identity():
    meta = sv.load_meta()
    assert set(meta["identities"]) == set(sv.IDENTITIES)


# ── Task 3: types with families ──────────────────────────────────────────────

MAP_TYPES = {"kind": "recurrent", "identity": "part",
             "types": {"approval_threshold": {"family": "authority"},
                       "operational_limit": {"family": "limit"},
                       "reminder": {}}}


def test_class_types_reads_the_map_form():
    assert sv.class_types(MAP_TYPES) == ["approval_threshold", "operational_limit", "reminder"]


def test_class_types_still_reads_lists():
    assert sv.class_types({"types": ["a", "b"]}) == ["a", "b"]
    assert sv.class_types({"type_examples": ["x"]}) == ["x"]


def test_type_family():
    assert sv.type_family(MAP_TYPES, "Approval Threshold") == "authority"
    assert sv.type_family(MAP_TYPES, "reminder") is None
    assert sv.type_family(MAP_TYPES, "unknown") is None
    assert sv.type_family({"types": ["a"]}, "a") is None


def test_map_types_validate():
    assert sv.validate_schema(_schema(P=MAP_TYPES), META) == []


@pytest.mark.parametrize("types, fragment", [
    ({}, "non-empty"),
    ({"a": "authority"}, "map of {family: NAME}"),
    ({"a": {"family": ""}}, "family"),
    ({"a": {"colour": "red"}}, "unknown key"),
])
def test_bad_map_types_are_errors(types, fragment):
    errors = sv.validate_schema(_schema(P={"kind": "recurrent", "types": types}), META)
    assert any(fragment in e for e in errors), errors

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

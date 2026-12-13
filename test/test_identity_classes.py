"""`named_classes`: the classes keyed by a name."""
from artmind.identity_classes import named_classes

SCHEMA = {
    "entity_types": {
        "RATE_ENTRY": {"kind": "recurrent", "description": "A published rate."},
        "PRODUCT": {"kind": "recurrent", "description": "A product."},
        "INCIDENT": {"kind": "occurrent", "description": "An incident."},
    }
}


def test_named_classes_follow_identity_not_kind():
    """Spec 2026-11-15 §5.3: `name` and `category` get the vocabulary, `occasion` does not."""
    assert named_classes(SCHEMA) == {"RATE_ENTRY", "PRODUCT"}
    schema = {"entity_types": {
        "PERSON": {"kind": "recurrent"},
        "MOOD": {"kind": "recurrent", "identity": "category"},
        "OUTING": {"kind": "occurrent"},
        "STAY": {"kind": "recurrent", "identity": "occasion"},
        "AMENDMENT": {"kind": "occurrent", "identity": "name"},
    }}
    assert named_classes(schema) == {"PERSON", "MOOD", "AMENDMENT"}

"""Synthetic schema and vocabulary for the linking tests. Every name is invented."""
from artmind.vocabulary.model import Entry, Vocabulary

SCHEMA = {
    "domain": "journal",
    "entity_types": {
        "PERSON": {
            "kind": "recurrent", "identity": "name", "description": "A person.",
            "relates_to": {
                "EVENT": [{"name": "PARTICIPATES_IN", "role": "who"}],
                "PERSON": ["KNOWS"],
                "PLACE": ["LIVES_IN"],
                "EMOTION": ["FEELS"],
            },
        },
        "PLACE": {"kind": "recurrent", "identity": "name", "description": "A place."},
        "EVENT": {
            "kind": "occurrent", "identity": "occasion", "description": "Something that happened.",
            "types": {"meeting": {"family": "work"}, "trip": {"family": "travel"}},
            "properties": {"held_on": {"temporal": "valid_from"}},
            "relates_to": {
                "PLACE": [{"name": "OCCURS_AT", "role": "where"}],
                "EVENT": [{"name": "CAUSED_BY", "role": "why"}],
            },
        },
        "EMOTION": {"identity": "category", "description": "A feeling.", "types": ["joy", "anxiety"]},
        "CLAUSE": {"identity": "part", "description": "A numbered clause.", "types": ["definition", "obligation"]},
    },
}


def vocabulary() -> Vocabulary:
    return Vocabulary("journal", [
        Entry("v-00000001", "Mara Quill", "PERSON", "accepted", aliases=["Mara"]),
        Entry("v-00000002", "Tobin Vale", "PERSON", "pending"),
        Entry("v-00000003", "Northwind Harbour", "PLACE", "accepted"),
        Entry("v-00000004", "Ash Ren", "PERSON", "accepted", narrator=True),
        Entry("v-00000005", "Old Name", "PERSON", "rejected"),
    ])


#: `SCHEMA` where a surname folds onto a full name (`surname_classes:`).
SURNAME_SCHEMA = {**SCHEMA, "surname_classes": ["PERSON"]}

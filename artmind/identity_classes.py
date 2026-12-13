"""Which classes of a schema are keyed by a name."""
from __future__ import annotations


def named_classes(schema: dict) -> set[str]:
    """The classes whose identity is `name` or `category` (spec 2026-11-15 §5.3). An `occasion`
    is keyed by its day, and a part is excluded by this allow-list."""
    from artmind.schema_validate import classes_with_identity

    return classes_with_identity(schema, "name", "category")

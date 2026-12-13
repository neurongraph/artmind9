"""Part-class validation (plan P5a task 8): HAS_MEMBER reserved, free-text properties, open-mode parts."""

from artmind import schema_validate as sv

META = {"reserved_prefix": "_", "kinds": {"recurrent": "...", "occurrent": "..."}}


def _schema(extraction=None, **types):
    schema = {"name": "s", "entity_types": types}
    if extraction:
        schema["extraction"] = extraction
    return schema


PART = {"kind": "recurrent", "identity": "part", "types": {"rule": {"family": "obligation"}}}


def test_has_member_relationship_is_an_error_in_any_spelling():
    for spelling in ("HAS_MEMBER", "has-member", "has member", {"name": "has_member", "role": "about"}):
        schema = _schema(
            LIST={"kind": "recurrent", "identity": "part", "relates_to": {"PERSON": [spelling]}},
            PERSON={"kind": "recurrent", "identity": "name"},
        )
        errors = sv.validate_schema(schema, META, "s")
        assert any("HAS_MEMBER" in e and "reserved" in e and "s.entity_types.LIST.relates_to.PERSON" in e
                   for e in errors), spelling


def test_non_part_class_may_declare_has_member():
    schema = _schema(
        UNIT={"kind": "recurrent", "identity": "name", "relates_to": {"PERSON": ["has_member"]}},
        PERSON={"kind": "recurrent", "identity": "name"},
    )
    assert not any("HAS_MEMBER" in e for e in sv.validate_schema(schema, META, "s"))


def test_other_relationships_are_not_flagged_as_has_member():
    schema = _schema(PERSON={"kind": "recurrent", "identity": "name", "relates_to": {"PERSON": ["KNOWS"]}})
    assert not any("HAS_MEMBER" in e for e in sv.validate_schema(schema, META, "s"))


def test_part_class_free_text_property_warns():
    schema = _schema("linking", P=dict(PART, properties={"summary": {"description": "text"},
                                                         "amount": {"description": "a", "unit": "GBP"}}))
    warnings = sv.contract_warnings(schema, "s")
    assert any("s.entity_types.P.properties.summary" in w and "free-text" in w and "not filled" in w
               for w in warnings)
    assert not any("properties.amount" in w for w in warnings)


def test_part_identifier_and_values_properties_do_not_warn():
    schema = _schema("linking", P=dict(PART, identifier="code", properties={
        "code": {"description": "c"}, "currency": {"description": "c", "values": ["GBP"]}}))
    assert not any("properties" in w for w in sv.contract_warnings(schema, "s"))


def test_part_class_in_open_schema_is_an_open_mode_error_only():
    schema = _schema("open", P=PART)
    assert sv.contract_warnings(schema, "s") == []   # no `mode` issue any more
    errors = sv.validate_schema(schema, META, "s")
    assert any("s.extraction" in e and "P8c" in e and "docs/schema-port-guide.md" in e for e in errors)


def test_part_class_in_linking_schema_has_no_mode_warning():
    schema = _schema("linking", P=PART)
    assert not any("extraction: linking" in w for w in sv.contract_warnings(schema, "s"))


def test_part_identifier_must_name_a_declared_property():
    schema = _schema("linking", P=dict(PART, identifier="ghost", properties={"a": {"description": "a"}}))
    errors = sv.validate_schema(schema, META, "s")
    assert any("P.identifier" in e and "'ghost'" in e for e in errors)

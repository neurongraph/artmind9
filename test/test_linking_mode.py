from artmind.schema_validate import EXTRACTION_MODES, extraction_mode, validate_schema
from _linking import SCHEMA

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def test_default_is_open():
    assert extraction_mode({"entity_types": {}}) == "open"
    assert extraction_mode(None) == "open"


def test_linking_is_read():
    assert extraction_mode(SCHEMA) == "linking"
    assert EXTRACTION_MODES == ("open", "linking")


def test_bad_value_is_an_error():
    bad = {**SCHEMA, "extraction": "closed"}
    errors = validate_schema(bad, META, "journal")
    assert any("extraction" in e and "closed" in e for e in errors)


def test_linking_schema_validates():
    assert not [e for e in validate_schema(SCHEMA, META, "journal") if "extraction" in e]

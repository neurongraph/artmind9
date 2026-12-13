from artmind.schema_validate import EXTRACTION_MODES, extraction_mode, validate_schema
from _linking import SCHEMA

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def test_default_is_linking():
    """Open mode ignores roles, types and parts; linking is the default (user, 2026-12-13, ahead of P8c)."""
    assert extraction_mode({"entity_types": {}}) == "linking"
    assert extraction_mode(None) == "linking"
    assert extraction_mode({"extraction": "bogus"}) == "linking"


def test_open_is_still_read_until_p8c():
    assert extraction_mode({"extraction": "open"}) == "open"


def test_linking_is_read():
    assert extraction_mode(SCHEMA) == "linking"
    assert EXTRACTION_MODES == ("open", "linking")


def test_bad_value_is_an_error():
    bad = {**SCHEMA, "extraction": "closed"}
    errors = validate_schema(bad, META, "journal")
    assert any("extraction" in e and "closed" in e for e in errors)


def test_linking_schema_validates():
    assert not [e for e in validate_schema(SCHEMA, META, "journal") if "extraction" in e]

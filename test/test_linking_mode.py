"""`extraction:` key after P8c: `open` is an error, `linking` a WARN, anything else an error."""
from artmind.schema_validate import schema_warnings, validate_schema
from _linking import SCHEMA

META = {"reserved_prefix": "_", "kinds": {"recurrent": "", "occurrent": ""}}


def test_open_is_an_error_naming_the_port_guide():
    errors = validate_schema({**SCHEMA, "extraction": "open"}, META, "journal")
    assert any("extraction" in e and "P8c" in e and "docs/schema-port-guide.md" in e for e in errors)


def test_bad_value_is_an_error():
    errors = validate_schema({**SCHEMA, "extraction": "closed"}, META, "journal")
    assert any("extraction" in e and "closed" in e for e in errors)


def test_linking_is_accepted_but_warned():
    schema = {**SCHEMA, "extraction": "linking"}
    assert not [e for e in validate_schema(schema, META, "journal") if "extraction" in e]
    warns = [w for w in schema_warnings(schema, "journal") if "extraction" in w]
    assert len(warns) == 1 and "remove the key" in warns[0]


def test_absent_key_is_silent():
    assert not [e for e in validate_schema(SCHEMA, META, "journal") if "extraction" in e]
    assert not [w for w in schema_warnings(SCHEMA, "journal") if "extraction" in w]


def test_validate_schema_returns_contract_issues_as_errors():
    bad = {"name": "d", "entity_types": {"Place": {"kind": "recurrent", "description": "x"}}}
    errors = validate_schema(bad, META, "d")
    assert any(e.startswith("[identity]") and "d.entity_types.Place" in e for e in errors)


def test_chunks_only_schema_has_no_contract_errors():
    schema = {"name": "d", "graph_extraction": False,
              "entity_types": {"Place": {"kind": "recurrent", "description": "x"}}}
    assert not [e for e in validate_schema(schema, META, "d") if e.startswith("[")]

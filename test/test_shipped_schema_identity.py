"""Every shipped schema declares `identity` on every class (spec 2026-11-15 §5.3, plan Q3)."""
from pathlib import Path

import pytest
import yaml

from artmind import schema_validate as sv

ROOT = Path(__file__).resolve().parent.parent / "artmind"
SCHEMAS = ROOT / "domains" / "schemas"
PATHS = sorted(SCHEMAS.glob("*_schema.yaml")) + sorted(
    (ROOT / "skills" / "artmind-create-schema" / "assets").glob("*_schema.yaml"))
JOURNAL = {"PERSON": "name", "LOCATION": "name", "ORGANIZATION": "name", "IDEA": "name", "OBJECT": "name",
           "HAPPENING": "occasion", "PLAN": "occasion", "EMOTION": "category"}
BANKING_PARTS = {"POLICY_PROVISION", "PROCESS_STEP", "ESCALATION_LEVEL", "TERMS_CLAUSE", "FEE"}
BANKING_OCCASIONS = {"TRANSACTION", "SAR", "INCIDENT_EVENT", "GOVERNANCE_DECISION", "AUDIT_FINDING",
                     "IMPACT_ASSESSMENT", "RETENTION_DECISION", "ACCESS_REQUEST", "DOCUMENT_VERSION",
                     "MILESTONE"}


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", PATHS, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_every_class_declares_identity(path):
    types = _load(path).get("entity_types") or {}
    assert [c for c, d in types.items() if "identity" not in (d or {})] == []


def test_journal_identities():
    schema = _load(SCHEMAS / "personal_journal_schema.yaml")
    types = schema["entity_types"]
    assert {c: sv.class_identity(schema, c) for c in types} == {c: JOURNAL[c] for c in types}
    assert types["HAPPENING"]["kind"] == "occurrent" and types["PLAN"]["kind"] == "occurrent"
    assert "state_change" in types["HAPPENING"]["types"]
    assert all(sv.type_family(types["HAPPENING"], t) for t in types["HAPPENING"]["types"])
    assert not {"EVENT", "ACTIVITY", "STATE_CHANGE"} & set(types)
    assert types["HAPPENING"]["properties"]["date_or_time"]["temporal"] == "valid_from"
    assert types["PLAN"]["properties"]["timeframe"]["temporal"] == "valid_from"
    assert "relationship_to_diarist" not in str(schema)


def test_journal_voice_note_filename_is_dated():
    import re
    schema = _load(SCHEMAS / "personal_journal_schema.yaml")
    pat = schema["temporal"]["document_patterns"]["valid_from"][0]["filename"]
    assert re.match(pat, "2026-04-15 voice").group(1) == "2026-04-15"
    assert re.match(pat, "2026-04-15").group(1) == "2026-04-15"
    assert not re.match(pat, "2026-04-15 notes")


def test_journal_asset_follows_the_happening_rework():
    """Decision 2 (roadmap, 2026-12-13): one HAPPENING occasion with typed families, PLAN apart,
    STATE_CHANGE a type, IDEA a name class."""
    schema = _load(ROOT / "skills" / "artmind-create-schema" / "assets" / "personal_journal_schema.yaml")
    types = schema["entity_types"]
    assert {c: sv.class_identity(schema, c) for c in types} == {
        "PERSON": "name", "LOCATION": "name", "HAPPENING": "occasion", "EMOTION": "category",
        "PLAN": "occasion", "IDEA": "name", "OBJECT": "name", "ORGANIZATION": "name"}
    assert "state_change" in types["HAPPENING"]["types"]
    assert all(sv.type_family(types["HAPPENING"], t) for t in types["HAPPENING"]["types"])
    assert not {"EVENT", "ACTIVITY", "STATE_CHANGE"} & set(types)
    assert types["PLAN"]["properties"]["timeframe"]["temporal"] == "valid_from"


def test_banking_identities():
    for path in sorted(SCHEMAS.glob("banking*_schema.yaml")):
        schema = _load(path)
        for cls in schema["entity_types"]:
            expected = ("occasion" if cls in BANKING_OCCASIONS else "part" if cls in BANKING_PARTS else "name")
            assert sv.class_identity(schema, cls) == expected, (path.stem, cls)


def test_contracts_amendment_is_a_name():
    schema = _load(SCHEMAS / "contracts_schema.yaml")
    identities = {c: sv.class_identity(schema, c) for c in schema["entity_types"]}
    assert identities.pop("TERM") == "part"
    assert identities["AMENDMENT"] == "name"
    assert set(identities.values()) == {"name"}


@pytest.mark.parametrize("path", PATHS, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_no_identity_warning_or_error_in_shipped_schemas(path):
    schema = _load(path)
    assert sv.identity_warnings(schema, path.stem) == []
    assert [e for e in sv.validate_schema(schema, sv.load_meta(), path.stem) if "identity" in e] == []


@pytest.mark.parametrize("path", PATHS, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_shipped_schemas_validate(path):
    assert sv.validate_schema(_load(path), sv.load_meta(), path.stem) == []


ASSETS = sorted((ROOT / "skills" / "artmind-create-schema" / "assets").glob("*_schema.yaml"))


@pytest.mark.parametrize("path", ASSETS, ids=lambda p: p.stem)
def test_skill_assets_meet_the_contract(path):
    """The schemas the artmind-create-schema skill copies follow the schema-led contract (spec 2026-12-10 §11)."""
    schema = _load(path)
    name = schema.get("name", path.stem)
    assert sv.contract_issues(schema, name) == []
    assert sv.validate_schema(schema, sv.load_meta(), schema_name=name) == []

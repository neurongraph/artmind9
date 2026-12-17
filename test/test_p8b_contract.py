"""P8b: every packaged schema meets the schema-led contract (plan 2026-12-13 P8b; spec 2026-12-10 §11).
The skill's assets are checked by `test_shipped_schema_identity.test_skill_assets_meet_the_contract`."""
from pathlib import Path

import pytest
import yaml

from artmind import schema_validate as sv

SCHEMAS = Path(__file__).resolve().parent.parent / "artmind" / "domains" / "schemas"
ALL = sorted(p.name.removesuffix("_schema.yaml") for p in SCHEMAS.glob("*_schema.yaml"))


def test_every_packaged_schema_is_checked():
    assert len(ALL) == 18  # + index (master, chunks-only)


@pytest.mark.parametrize("name", ALL)
def test_packaged_schemas_meet_the_contract(name):
    schema = yaml.safe_load((SCHEMAS / f"{name}_schema.yaml").read_text(encoding="utf-8"))
    assert sv.contract_issues(schema, name) == []
    assert sv.validate_schema(schema, sv.load_meta(), name) == []

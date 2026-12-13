"""P8b: packaged schemas meet the schema-led contract, family by family (plan 2026-12-13 P8b)."""
from pathlib import Path

import pytest
import yaml

from artmind import schema_validate as sv

SCHEMAS = Path(__file__).resolve().parent.parent / "artmind" / "domains" / "schemas"
ALL = sorted(p.name.removesuffix("_schema.yaml") for p in SCHEMAS.glob("*_schema.yaml"))
#: Grows with each family task; Task 10 asserts it is ALL.
DONE = {"research_papers", "banking", "banking.cases", "banking.risk_governance", "banking.policy",
        "banking.sop_guides", "banking.products", "personal_journal", "banking.communications", "banking.organization",
        "banking.reference", "fiction", "general", "contracts", "project_governance", "sales_collateral",
        "technical_paper"}


@pytest.mark.parametrize("name", sorted(DONE))
def test_done_schemas_meet_the_contract(name):
    schema = yaml.safe_load((SCHEMAS / f"{name}_schema.yaml").read_text(encoding="utf-8"))
    assert sv.contract_issues(schema, name) == []
    assert sv.validate_schema(schema, sv.load_meta(), name) == []


def test_done_names_exist():
    assert DONE <= set(ALL)

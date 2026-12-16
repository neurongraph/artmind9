"""`--type` on entity-listing and pattern1, `type` on brief entity rows. Synthetic data only."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from artmind import graph_query as gq
from artmind.cli import cli

SCHEMA = {"entity_types": {
    "PLACE": {"types": {"cafe": {"family": "food"}, "Night Club": {"family": "social"},
                        "bar": {"family": "social"}}},
    "PERSON": {"type_examples": ["friend", "colleague"]},
}}


@pytest.fixture(autouse=True)
def _schema(monkeypatch):
    monkeypatch.delenv("ARTMIND_OUTPUT_BUDGET", raising=False)
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, schemas_dir=None: SCHEMA)


def _capture(monkeypatch, rows):
    seen = []

    def fake(cypher, params):
        seen.append((cypher, params))
        return json.loads(json.dumps(rows))

    monkeypatch.setattr(gq, "_run_read_query", fake)
    return seen


def _run(args):
    r = CliRunner().invoke(cli, ["query", "graph", *args, "--domain", "d", "--compact"])
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)


def test_resolve_expands_family_and_folds_spelling():
    assert gq.resolve_type_filter(["d"], "social", "PLACE") == ["bar", "night_club", "social"]
    assert gq.resolve_type_filter(["d"], ["Night-Club", "cafe"]) == ["night_club", "cafe"]
    assert gq.resolve_type_filter(["d"], None) is None
    assert gq.resolve_type_filter(["d"], "") is None


def test_entity_listing_sends_class_and_folded_types(monkeypatch):
    seen = _capture(monkeypatch, [{"label": "PLACE", "typeGroups": [{"type": "bar", "names": ["x"]}]}])
    out = _run(["entity-listing", "--entityClass", "place", "--type", "social"])
    cypher, params = seen[0]
    assert params["class"] == "PLACE" and params["types"] == ["bar", "night_club", "social"]
    assert "IN $types" in cypher
    assert out["type_filter"] == ["bar", "night_club", "social"] and "warnings" in out and out["warnings"] == []


def test_entity_listing_without_type_sends_none(monkeypatch):
    seen = _capture(monkeypatch, [])
    out = _run(["entity-listing"])
    assert seen[0][1]["types"] is None and seen[0][1]["class"] is None
    assert "type_filter" not in out


def test_empty_type_result_warns(monkeypatch):
    _capture(monkeypatch, [])
    out = _run(["entity-listing", "--entityClass", "PLACE", "--type", "venue"])
    assert any("orient" in w for w in out["warnings"])


def test_pattern1_filters_and_brief_row_carries_type(monkeypatch):
    seen = _capture(monkeypatch, [{"entityData": {"_id": "p1", "name": "Pub", "entity_class": "PLACE",
                                                  "type": "bar"}, "_rowsTotal": 1}])
    out = _run(["pattern1", "--entityClass", "PLACE", "--type", "bar,cafe", "--shape", "brief"])
    assert seen[0][1]["types"] == ["bar", "cafe"]
    assert out["rows"][0]["type"] == "bar"


def test_type_not_offered_on_other_patterns():
    with pytest.raises(ValueError):
        gq.execute_pattern(["d"], "pattern9", entityClass="PLACE", type="bar")

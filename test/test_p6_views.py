"""P6 Task 7: advisory view warnings (spec 2026-12-10 §9.2)."""

from unittest.mock import patch

import pytest

from artmind.kg_views import lint

ROLES = {"entity_types": {
    "TRIP": {"kind": "occurrent", "relates_to": {"PLACE": [{"name": "VISITED", "role": "where"}]}},
    "PLACE": {"kind": "recurrent"},
}}
PLAIN = {"entity_types": {"TRIP": {"kind": "occurrent"}, "PLACE": {"kind": "recurrent"}}}


def warn(cypher, schema):
    with patch("artmind.schema_validate.family_schema", return_value=schema):
        return lint.view_warnings(cypher, ["d"])


@pytest.mark.parametrize("filt", [
    "r.rel_type = 'VISITED'", "r {rel_type: 'VISITED'}", "r.rel_type IN ['VISITED']",
])
def test_one_predicate_warns_with_roles(filt):
    cy = f"MATCH (a)-[r:RELATES_TO]->(b) WHERE {filt} AND coalesce(r._derivation,'stated') <> 'inferred' RETURN a"
    assert warn(cy, ROLES) == [lint.ONE_PREDICATE]


def test_one_predicate_silent_without_roles_or_in_comment():
    cy = "MATCH (a)-[r:RELATES_TO]->(b) WHERE r.rel_type = 'VISITED' RETURN a"
    assert warn(cy, PLAIN) == []
    cy = "MATCH (a)-[r:RELATES_TO]->(b) WHERE r.role = 'where' // rel_type = 'X'\n AND r._derivation IS NULL RETURN a"
    assert warn(cy, ROLES) == []


def test_two_predicates_not_flagged():
    cy = "MATCH (a)-[r:RELATES_TO]->(b) WHERE r.rel_type IN ['A','B'] AND r._derivation IS NULL RETURN a"
    assert warn(cy, ROLES) == []


def test_words_in_names_on_occasion_class():
    cy = "MATCH (e:Entity {entity_class: 'TRIP'}) WHERE toLower(e.name) CONTAINS 'paris' RETURN e"
    assert warn(cy, ROLES) == [lint.WORDS_IN_NAMES]
    cy = "MATCH (e:Entity {entity_class: 'PLACE'}) WHERE e.name =~ '.*x.*' RETURN e"
    assert warn(cy, ROLES) == []


def test_inferred_warns_and_derivation_silences():
    cy = "MATCH (a)-[r:RELATES_TO]->(b) WHERE r.role = 'where' RETURN a"
    assert warn(cy, ROLES) == [lint.INFERRED]
    cy2 = cy.replace("RETURN", "AND coalesce(r._derivation,'stated') <> 'inferred' RETURN")
    assert warn(cy2, ROLES) == []


def test_validate_command_carries_warnings(tmp_path):
    import json

    import yaml
    from click.testing import CliRunner

    from artmind.cli import cli

    folder = tmp_path / "v1"
    folder.mkdir()
    (folder / "view.yaml").write_text(yaml.safe_dump({
        "name": "v1", "version": 1, "domains": ["d"], "summary": "s", "examples": ["q"],
        "cypher": "MATCH (a:Entity)-[r:RELATES_TO]->(b) WHERE a._domain IN $domains AND r.rel_type = 'VISITED' "
                  "RETURN a._id AS _id, a.name AS name",
        "presentation": {"format": "list", "list": {"label": "name"}},
        "provenance": {"created": "2026-12-12", "origin": "authored"},
    }))
    (folder / "SKILL.md").write_text("---\nname: v1\ndescription: x\n---\n\nG.\n")
    with patch("artmind.schema_validate.family_schema", return_value=ROLES):
        res = CliRunner().invoke(cli, ["views", "validate", "--path", str(folder), "--compact"])
    assert res.exit_code == 0, res.output
    w = json.loads(res.stdout)["results"][0]["warnings"]
    assert lint.ONE_PREDICATE in w and lint.INFERRED in w

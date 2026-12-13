"""P6 Task 2: `query happenings` by role, stated by default. Assert on the Cypher and params sent."""
import json

from click.testing import CliRunner

from _neo4j_recorder import Recorder
from artmind import graph_query as gq
from artmind.cli import cli

LEGACY = {"entity_types": {"ACTIVITY": {"kind": "occurrent", "identity": "occasion"},
                           "PERSON": {"kind": "recurrent"}, "PLACE": {"kind": "recurrent"}}}
ROLES = {"entity_types": {
    "ACTIVITY": {"kind": "occurrent", "identity": "occasion",
                 "relates_to": {"PERSON": [{"name": "WITH", "role": "who"}],
                                "PLACE": [{"name": "AT", "role": "where"}]}},
    "PERSON": {"kind": "recurrent"}, "PLACE": {"kind": "recurrent"}}}
ROW = {"id": "a1", "name": "Tennis", "entity_class": "ACTIVITY", "type": "x", "date": "2024-03-30",
       "precision": "day", "time_of_day": None, "derivation": "inferred", "participants": [], "places": [],
       "chunk_ids": ["d1_000"], "doc_ids": ["d1"]}


def _patch(monkeypatch, schema):
    monkeypatch.setattr("artmind.temporal.load_schema", lambda d, **kw: schema)
    base = {"scanned": 1, "rows_total": 1, "undated": 0, "period_keys": ["2024"],
            "documents_in_rows": 1, "rows": [ROW]}

    def respond(cypher, params):
        if "entity_name_ft" in cypher:
            return [base]
        if "passage_text_ft" in cypher:
            return [{"scanned": 0, "docs": []}]
        return []

    rec = Recorder(respond)
    monkeypatch.setattr(gq, "neo4j_session", lambda *a, **k: rec)
    return rec


def _assert_roles_only(cypher, params):
    assert "r.role = 'who'" in cypher and "r.role = 'where'" in cypher
    assert "r.role IS NULL" not in cypher
    assert "$people" not in cypher and "$places" not in cypher
    assert "people" not in params and "places" not in params


def test_roles_schema_reads_role_edges_only(monkeypatch):
    rec = _patch(monkeypatch, ROLES)
    gq.happenings(["pj"], "tennis")
    (cypher, params), = rec.queries_containing("entity_name_ft")
    _assert_roles_only(cypher, params)


def test_legacy_schema_reads_roles_only_too(monkeypatch):
    rec = _patch(monkeypatch, LEGACY)
    gq.happenings(["pj"], "tennis")
    (cypher, params), = rec.queries_containing("entity_name_ft")
    _assert_roles_only(cypher, params)


def test_default_is_stated_and_inferred_lifts_the_filters(monkeypatch):
    rec = _patch(monkeypatch, ROLES)
    out = gq.happenings(["pj"], "tennis")
    (cypher, params), = rec.queries_containing("entity_name_ft")
    assert params["inferred"] is False and out["inferred"] is False
    assert "coalesce(e._derivation, 'stated') <> 'inferred'" in cypher
    assert "coalesce(r._derivation, 'stated') <> 'inferred'" in cypher
    assert "$inferred OR" in cypher
    assert out["rows"][0]["derivation"] == "inferred"
    rec = _patch(monkeypatch, ROLES)
    out = gq.happenings(["pj"], "tennis", inferred=True)
    (_, params), = rec.queries_containing("entity_name_ft")
    assert params["inferred"] is True and out["inferred"] is True


def test_cli_flag_reaches_the_query_and_brief_keeps_derivation(monkeypatch):
    rec = _patch(monkeypatch, ROLES)
    res = CliRunner().invoke(cli, ["query", "happenings", "--domain", "pj", "--match", "tennis",
                                   "--inferred", "--shape", "brief", "--compact"])
    assert res.exit_code == 0, res.output
    (_, params), = rec.queries_containing("entity_name_ft")
    assert params["inferred"] is True
    out = json.loads(res.output.strip().splitlines()[-1])
    assert out["inferred"] is True and out["rows"][0]["derivation"] == "inferred"


def test_mixed_domains_read_roles_only(monkeypatch):
    schemas = {"roled": ROLES, "old": LEGACY}
    monkeypatch.setattr("artmind.temporal.load_schema", lambda d, **kw: schemas[d])
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: schemas[d])
    rec = _patch(monkeypatch, ROLES)
    monkeypatch.setattr("artmind.schema_validate.family_schema", lambda d, **kw: schemas[d])
    monkeypatch.setattr("artmind.temporal.load_schema", lambda d, **kw: schemas[d])
    gq.happenings(["roled", "old"], "tennis")
    (cypher, params), = rec.queries_containing("entity_name_ft")
    _assert_roles_only(cypher, params)


def test_with_filter_applies_the_stated_predicate(monkeypatch):
    rec = _patch(monkeypatch, ROLES)
    gq.happenings(["pj"], "tennis", with_id="p1")
    (cypher, _), = rec.queries_containing("entity_name_ft")
    assert ("EXISTS { MATCH (e)-[r:RELATES_TO]-(:Entity {_id: $withId}) "
            "WHERE $inferred OR coalesce(r._derivation, 'stated') <> 'inferred' }") in cypher

"""`sameas twins --dryRun`: plans the sweep, writes nothing (tier 1)."""
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from _dry_run import WritableRecorder, assert_effect_shape, assert_no_write_cypher
from _neo4j_recorder import Recorder
from artmind.cli import cli

SCHEMA = {"entity_types": {
    "ASSESSMENT": {"kind": "occurrent", "identity": "occasion",
                   "properties": {"count": {"type": "integer"}},
                   "relates_to": {"TEAM": [{"name": "BY", "role": "who"}]}},
    "TEAM": {"kind": "recurrent"}}}
CKEY = "security count of 40~2026-03-02|ASSESSMENT|ops"
MKEY = "security count of 40#d-aaaaaaaaaa|ASSESSMENT|ops"
PKEY = "old removal of failed events#d-bbbbbbbbbb|ASSESSMENT|ops"
PCKEY = "two failed download events sent~2026-03-05|ASSESSMENT|ops"


def _g(_id, key, name, token, **kw):
    return {"_id": _id, "key": key, "name": name, "cls": "ASSESSMENT", "domain": "ops",
            "valid_from": token, "doc_dates": ["2026-03-06"], "who_where": kw.get("who", []),
            "about": [], "props": [["count", kw["count"]]] if "count" in kw else [], "linked": False}


GRAPH = [
    _g("c", CKEY, "security count of 40", "2026-03-02", who=["sec"], count=40),
    _g("m", MKEY, "security count of 40", None, who=["sec"], count=40),
    _g("pc", PCKEY, "two failed download events sent", "2026-03-05"),
    _g("p", PKEY, "removal of two failed download events", None),
]


@pytest.fixture()
def world(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "TOPICS_DIR", tmp_path / "_Topics")
    (tmp_path / "_Topics").mkdir()
    read = Recorder(lambda c, p: GRAPH)
    write = WritableRecorder()
    saved, rebuilt = [], []
    with patch("artmind.schema_validate.family_schema", return_value=SCHEMA), \
         patch("artmind.sameas._schema_for", return_value=SCHEMA), \
         patch("artmind.same_as.load_groups", return_value=[]), \
         patch("artmind.same_as.link_canonicals", return_value=set()), \
         patch("artmind.same_as.save_groups", side_effect=lambda g, path=None, link=None: saved.append((list(g), link))), \
         patch("artmind.projection.rebuild_in_batches", side_effect=lambda keys, **k: rebuilt.append(list(keys)) or {"keys": len(keys)}), \
         patch("artmind.backfill.refuse_while_worker_runs"), \
         patch("artmind.graph_query.read_session", return_value=read), \
         patch("artmind.graph_query.neo4j_session", return_value=write), \
         patch("artmind.twins.neo4j_session", return_value=write, create=True):
        yield read, write, saved, rebuilt


def _run(*args):
    result = CliRunner().invoke(cli, ["sameas", "twins", "--domain", "ops", *args, "--compact"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_dry_run_reads_only_and_reports_links_and_proposals(world):
    read, write, saved, rebuilt = world
    payload = _run("--dryRun")
    assert_no_write_cypher(read)
    assert_no_write_cypher(write)
    assert write.calls == [] and saved == [] and rebuilt == []
    assert payload["dry_run"] is True
    assert_effect_shape(payload["effect"])
    kinds = {c["kind"]: c for c in payload["effect"]["changes"]}
    assert kinds["same_as_link"]["count"] == 1
    assert kinds["same_as_link"]["sample"] == [{"member": MKEY, "canonical": CKEY}]
    assert kinds["same_as_proposal"]["count"] == 1
    assert kinds["same_as_proposal"]["sample"] == [{"member": PKEY, "canonical": PCKEY}]
    assert payload["effect"]["reversible"] is True and payload["effect"]["travels"] is True
    assert "sameas unlink --member" in payload["effect"]["undo"]


def test_real_run_saves_one_link_group_proposes_one_and_rebuilds_once(world):
    read, write, saved, rebuilt = world
    dry = _run("--dryRun")
    payload = _run()
    c, m = tuple(CKEY.split("|")), tuple(MKEY.split("|"))
    assert saved == [([[c, m]], {c})]
    merges = write.queries_containing("MERGE (p:SameAsProposal")
    assert len(merges) == 1
    params = merges[0][1]
    assert params["canonical"] == PCKEY and params["mode"] == "link" and params["source"] == "twins"
    assert params["members"] == sorted([PCKEY, PKEY])
    assert rebuilt == [[m, c]]
    assert payload["effect"] == dry["effect"] and "dry_run" not in payload
    assert payload["proposed"] == 1


def test_a_running_worker_refuses_a_real_run_only(world):
    with patch("artmind.backfill.refuse_while_worker_runs", side_effect=ValueError("the ingest worker is running")):
        assert CliRunner().invoke(cli, ["sameas", "twins", "--domain", "ops", "--dryRun", "--compact"]).exit_code == 0
        result = CliRunner().invoke(cli, ["sameas", "twins", "--domain", "ops", "--compact"])
    assert result.exit_code == 1 and "worker is running" in result.output


def test_a_real_sweep_rebuilds_the_mart_after_linking_and_a_dry_run_does_not(world):
    with patch("artmind.mart.hooks.build_after") as build:
        _run("--dryRun")
        build.assert_not_called()
        payload = _run()
        assert payload["links"]
        build.assert_called_once_with(["ops"])

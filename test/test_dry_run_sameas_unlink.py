"""`sameas unlink --dryRun`: plans the unlink, writes nothing (tier 1)."""
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from _dry_run import WritableRecorder, assert_effect_shape, assert_no_write_cypher
from artmind.cli import cli
from artmind.observations import key_string

C = ("security count of 40~2026-03-02", "ASSESSMENT", "ops")
M = ("security count of 40#d-aaaaaaaaaa", "ASSESSMENT", "ops")


@pytest.fixture()
def world(tmp_path, monkeypatch):
    import paths

    monkeypatch.setattr(paths, "TOPICS_DIR", tmp_path / "_Topics")
    (tmp_path / "_Topics").mkdir()
    recorder = WritableRecorder()
    saved, rebuilt = [], []
    with patch("artmind.same_as.load_groups", side_effect=lambda: [[C, M]]), \
         patch("artmind.same_as.link_canonicals", side_effect=lambda: {C}), \
         patch("artmind.same_as.save_groups", side_effect=lambda g, path=None, link=None: saved.append((list(g), link))), \
         patch("artmind.projection.rebuild_in_batches", side_effect=lambda keys, **k: rebuilt.append(list(keys)) or {"keys": 2}), \
         patch("artmind.sameas.neo4j_session", return_value=recorder):
        yield recorder, saved, rebuilt


def _run(*args):
    return CliRunner().invoke(cli, ["sameas", "unlink", *args, "--compact"])


def test_dry_run_sends_no_write_cypher_saves_no_file_and_rebuilds_nothing(world):
    recorder, saved, rebuilt = world
    result = _run("--member", key_string(M), "--dryRun")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert_no_write_cypher(recorder)
    assert saved == [] and rebuilt == []
    assert payload["dry_run"] is True
    assert_effect_shape(payload["effect"])
    change = payload["effect"]["changes"][0]
    assert change["kind"] == "same_as_unlink" and change["count"] == 1
    assert change["sample"] == [{"member": key_string(M), "canonical": key_string(C)}]
    assert payload["effect"]["reversible"] is True
    assert "sameas twins" in payload["effect"]["undo"]


def test_real_run_saves_without_the_member_and_rebuilds_member_then_canonical(world):
    _, saved, rebuilt = world
    dry = json.loads(_run("--member", key_string(M), "--dryRun").stdout)
    result = _run("--member", key_string(M))
    assert result.exit_code == 0, result.output
    real = json.loads(result.stdout)
    assert saved == [([], set())] and rebuilt == [[M, C]]
    assert real["effect"] == dry["effect"] and "dry_run" not in real


def test_a_member_in_no_link_group_exits_1(world):
    result = _run("--member", "nobody|ASSESSMENT|ops", "--dryRun")
    assert result.exit_code == 1 and "not a member of a link group" in result.output


def test_a_real_unlink_records_a_rejected_link_proposal_for_the_pair(world):
    recorder, _, _ = world
    _run("--member", key_string(M))
    writes = recorder.queries_containing("MERGE (p:SameAsProposal")
    assert len(writes) == 1
    params = writes[0][1]
    assert params["canonical"] == key_string(C) and params["members"] == sorted([key_string(C), key_string(M)])
    assert "p.status = 'rejected'" in writes[0][0] and "p.mode = 'link'" in writes[0][0]


def test_a_dry_run_unlink_records_nothing(world):
    recorder, _, _ = world
    _run("--member", key_string(M), "--dryRun")
    assert recorder.queries_containing("SameAsProposal") == []


def test_a_real_unlink_rebuilds_the_mart_best_effort_and_a_dry_run_does_not(world):
    with patch("artmind.mart.hooks.build_after") as build:
        assert _run("--member", key_string(M), "--dryRun").exit_code == 0
        build.assert_not_called()
        assert _run("--member", key_string(M)).exit_code == 0
        build.assert_called_once_with(["ops"])
    with patch("artmind.mart.hooks.build_after", side_effect=RuntimeError("down")):
        assert _run("--member", key_string(M)).exit_code == 0     # a mart failure never fails the command


def test_the_tombstone_merge_puts_on_create_right_after_merge(world):
    # Cypher: MERGE ... ON CREATE SET ... SET ...; an ON CREATE after a plain SET is a syntax error (pilot).
    recorder, _, _ = world
    _run("--member", key_string(M))
    text = " ".join(recorder.queries_containing("MERGE (p:SameAsProposal")[0][0].split())
    assert text.index("ON CREATE SET") < text.index(" SET p.status")
    assert text.startswith("MERGE (p:SameAsProposal {id: $id}) ON CREATE SET")


def test_the_tombstone_is_written_before_same_as_yaml_changes(world):
    # A graph failure must leave same_as.yaml as it was, so file and graph never disagree.
    recorder, saved, rebuilt = world
    order = []
    recorder_run = recorder.run

    def run(q, *a, **k):
        if "SameAsProposal" in q:
            order.append("tombstone")
            raise RuntimeError("graph down")
        return recorder_run(q, *a, **k)

    recorder.run = run
    result = _run("--member", key_string(M))
    assert result.exit_code != 0 and order == ["tombstone"] and saved == [] and rebuilt == []

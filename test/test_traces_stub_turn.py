"""A member vault records a stub turn for a federated sub-agent's spans (plan T1b)."""

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from artmind.traces import store
from artmind.webui.subagent_trace import NO_TRACE, SubagentTraceBinder


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    import artmind.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "reg.db")
    monkeypatch.setenv("ARTMIND_NO_STALENESS_CHECK", "1")


def _span(trace_id: str, span_id: str, origin: str | None = None) -> dict:
    return {"span_id": span_id, "trace_id": trace_id, "command": "query chunks", "args": "[]",
            "exit_code": 0, "duration_ms": 1, "rows": 0, "rows_total": None, "truncated": 0,
            "evidence": "{}", "started_at": 100.0, "origin_vault": origin}


def _turns() -> list[dict]:
    return store.list_turns()


def test_first_span_under_an_unknown_id_creates_one_federated_turn():
    store.insert_span(_span("t-fed", "s1", origin="/vaults/a"), [])

    [turn] = _turns()
    assert (turn["trace_id"], turn["source"], turn["status"], turn["question"]) == ("t-fed", "federated", "federated", "")
    assert turn["started_at"] == 100.0
    assert turn["origin_vault"] == "/vaults/a"


def test_a_second_span_adds_no_turn():
    store.insert_span(_span("t-fed", "s1"), [])
    store.insert_span(_span("t-fed", "s2"), [])

    assert len(_turns()) == 1
    assert [s["span_id"] for s in store.list_spans("t-fed")] == ["s1", "s2"]


def test_a_known_id_is_untouched():
    store.insert_turn("t-own", source="admin", question="what changed?", started_at=50.0)
    store.insert_span(_span("t-own", "s1", origin="/vaults/a"), [])

    [turn] = _turns()
    assert (turn["source"], turn["question"], turn["started_at"], turn["origin_vault"]) == ("admin", "what changed?", 50.0, None)


def test_traces_list_shows_the_federated_turn():
    from artmind.cli import cli

    store.insert_span(_span("t-fed", "s1"), [])
    result = CliRunner().invoke(cli, ["traces", "list", "--compact"])

    assert result.exit_code == 0, result.output
    assert '"source":"federated"' in result.output.replace(" ", "")


def test_serve_records_the_forwarded_origin(monkeypatch):
    from artmind import cli as cli_mod
    from artmind.server import create_app

    monkeypatch.setattr(cli_mod.graph_query, "domains_overview", lambda: {"rows": []})
    resp = TestClient(create_app()).post(
        "/query", json={"args": ["query", "domains-overview"], "trace_id": "t-fed", "trace_origin": "/vaults/a"})

    assert resp.status_code == 200
    [turn] = _turns()
    assert (turn["source"], turn["origin_vault"]) == ("federated", "/vaults/a")


def test_the_entry_point_forwards_the_origin(monkeypatch):
    import io
    import json

    from artmind import _entry

    sent = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        sent["body"] = json.loads(request.data)
        return _Resp(json.dumps({"exit_code": 0, "output": "", "stderr": ""}).encode())

    monkeypatch.setenv("ARTMIND_TRACE_ID", "t-fed")
    monkeypatch.setenv("ARTMIND_TRACE_ORIGIN", "/vaults/a")
    monkeypatch.setattr(_entry.urllib.request, "urlopen", fake_urlopen)
    _entry._proxy("http://127.0.0.1:1", ["query", "chunks"])

    assert sent["body"]["trace_origin"] == "/vaults/a"


# ── the stamp ────────────────────────────────────────────────────────────────


def _bound(tmp_path, origin):
    ctx = tmp_path / "ctx.id"
    ctx.write_text("t-1")
    binder = SubagentTraceBinder(ctx, origin=origin)
    binder.bind("agent-1")
    return binder


def test_a_sub_agents_call_carries_the_origin(tmp_path):
    binder = _bound(tmp_path, "/vaults/my vault")
    stamped = binder.stamp({"agent_id": "agent-1"}, "ARTMIND_VAULT=/vaults/b artmind query chunks x")

    assert stamped == "ARTMIND_VAULT=/vaults/b ARTMIND_TRACE_ORIGIN='/vaults/my vault' ARTMIND_TRACE_ID=t-1 artmind query chunks x"


def test_the_main_agent_and_an_unbound_sub_agent_carry_no_origin(tmp_path):
    binder = _bound(tmp_path, "/vaults/a")

    assert binder.stamp({}, "artmind query chunks x") == "artmind query chunks x"
    unbound = binder.stamp({"agent_id": "never-started"}, "artmind query chunks x")
    assert unbound == f"ARTMIND_TRACE_ID={NO_TRACE} artmind query chunks x"


def test_no_origin_outside_a_vault(tmp_path):
    binder = _bound(tmp_path, None)

    assert binder.stamp({"agent_id": "agent-1"}, "artmind query chunks x") == "ARTMIND_TRACE_ID=t-1 artmind query chunks x"

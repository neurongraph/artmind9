"""`artmind vault list | ports | register | deregister` (registry spec §8)."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from artmind import vault_registry as vr
from artmind.cli import cli
from test_vault_registry import make_vault, registry  # noqa: F401


def _flat(text: str) -> str:
    """Rich wraps the error box at the terminal width, splitting a phrase wherever a long tmp
    path ends; compare the words with the box borders and line breaks taken out."""
    return " ".join(text.replace("│", " ").split())


def run(*args, cwd=None, monkeypatch=None):
    if cwd is not None and monkeypatch is not None:
        monkeypatch.chdir(cwd)
    return CliRunner().invoke(cli, [*args, "--compact"])


def payload(result) -> dict:
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


@pytest.fixture
def two_vaults(registry, tmp_path):
    a = make_vault(tmp_path / "a", vault_id="id-a")
    b = make_vault(tmp_path / "b", vault_id="id-b")
    vr.register(a)
    vr.register(b)
    return a, b


# ── list ─────────────────────────────────────────────────────────────────────


def test_list_marks_only_the_callers_vault_local(two_vaults, monkeypatch):
    a, b = two_vaults

    out = payload(run("vault", "list", cwd=a, monkeypatch=monkeypatch))

    assert out["command"] == "vault list" and list(out)[:3] == ["command", "warnings", "next"]
    rows = {r["name"]: r for r in out["vaults"]}
    assert rows["a"]["local"] is True and rows["b"]["local"] is False
    assert rows["a"]["ports"] == {"serve": 8380, "admin_ui": 8381}
    assert rows["b"]["federation"] is True and rows["b"]["tags"] == []


def test_list_outside_any_vault_marks_none_local(two_vaults, tmp_path, monkeypatch):
    outside = tmp_path / "project"
    outside.mkdir()

    out = payload(run("vault", "list", cwd=outside, monkeypatch=monkeypatch))

    assert not any(r["local"] for r in out["vaults"])


def test_list_reports_health_per_row(two_vaults, monkeypatch):
    a, b = two_vaults
    monkeypatch.setattr(vr, "probe_health", lambda port: {"service": "artmind", "vault": str(a)} if port == 8380 else None)

    rows = {r["name"]: r for r in payload(run("vault", "list"))["vaults"]}

    assert rows["a"]["health"] == "up" and rows["b"]["health"] == "down"


def test_list_says_when_another_vaults_serve_holds_the_port(two_vaults, monkeypatch):
    a, b = two_vaults
    monkeypatch.setattr(vr, "probe_health", lambda port: {"service": "artmind", "vault": str(b)} if port == 8380 else None)

    out = payload(run("vault", "list"))

    rows = {r["name"]: r for r in out["vaults"]}
    assert rows["a"]["health"] == "other-vault"
    assert any("8380" in w and "another vault" in w for w in out["warnings"])


def test_a_missing_vault_dir_warns_and_stays(two_vaults):
    a, _ = two_vaults
    (a / ".artmind" / "vault.yaml").unlink()

    out = payload(run("vault", "list"))

    rows = {r["name"]: r for r in out["vaults"]}
    assert rows["a"]["health"] == "missing-dir"
    assert any("'a'" in w and "vault deregister" in w for w in out["warnings"])
    assert len(vr.load()) == 2, "never removed by a probe"


def test_list_with_no_registry_is_empty_and_says_how_to_register(registry):
    out = payload(run("vault", "list"))

    assert out["vaults"] == [] and "artmind init" in out["next"]


# ── ports ────────────────────────────────────────────────────────────────────


def test_ports_returns_both_numbers(two_vaults):
    _, b = two_vaults

    out = payload(run("vault", "ports", "--vault", str(b)))

    assert out["vault"] == str(b.resolve()) and out["name"] == "b"
    assert out["ports"] == {"serve": 8382, "admin_ui": 8383}


def test_ports_defaults_to_the_current_vault(two_vaults, monkeypatch):
    a, _ = two_vaults

    assert payload(run("vault", "ports", cwd=a, monkeypatch=monkeypatch))["ports"]["serve"] == 8380


def test_ports_for_an_unregistered_vault_exits_1_naming_the_fix(registry, tmp_path):
    vault = make_vault(tmp_path / "c")

    result = run("vault", "ports", "--vault", str(vault))

    assert result.exit_code == 1 and "artmind init" in result.output


# ── register / deregister (real runs; the dry runs are in test_dry_run_vault_*.py) ──


def test_register_round_trip(registry, tmp_path):
    vault = make_vault(tmp_path / "personal")

    out = payload(run("vault", "register", "--vault", str(vault)))

    assert out["action"] == "registered" and out["entry"]["ports"]["serve"] == 8380
    assert out["config_lines"] == ["ARTMIND_SERVE_PORT=8380", "ARTMIND_ADMIN_UI_PORT=8381"]
    assert "effect" in out and "dry_run" not in out
    assert vr.find(vault).serve == 8380


def test_register_with_name_and_port(registry, tmp_path):
    vault = make_vault(tmp_path / "x")

    out = payload(run("vault", "register", "--vault", str(vault), "--name", "work", "--port", "9100"))

    assert out["entry"]["name"] == "work" and out["entry"]["ports"]["serve"] == 9100


def test_register_refusal_is_exit_1(registry, tmp_path):
    result = run("vault", "register", "--vault", str(tmp_path))

    assert result.exit_code == 1 and "not an artmind vault" in result.output


def test_deregister_round_trip(two_vaults):
    a, _ = two_vaults

    out = payload(run("vault", "deregister", "--vault", str(a)))

    assert out["entry"]["name"] == "a"
    assert [e.name for e in vr.load()] == ["b"]


def test_deregister_unregistered_is_exit_1(registry, tmp_path):
    result = run("vault", "deregister", "--vault", str(make_vault(tmp_path / "c")))

    assert result.exit_code == 1 and "not in the machine registry" in _flat(result.output)

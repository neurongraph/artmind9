"""The registry's other writers and readers: setup, init, serve, admin-ui (plan T4).

conftest's `_no_live_port_probes` gives every test its own registry file and stubs the
listener and /health probes.
"""
from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from artmind import vault_registry as vr
from artmind.cli import cli


def _init(*args):
    return CliRunner().invoke(cli, ["init", *args, "--compact"])


def _json(result) -> dict:
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


# ── init ─────────────────────────────────────────────────────────────────────


def test_init_registers_the_vault_and_writes_both_ports(tmp_path):
    (tmp_path / "personal").mkdir()

    out = _json(_init(str(tmp_path / "personal")))

    assert out["registry"]["action"] == "registered"
    assert out["registry"]["ports"] == {"serve": 8380, "admin_ui": 8381}
    text = (tmp_path / "personal" / ".artmind" / "config.env").read_text()
    assert "ARTMIND_SERVE_PORT=8380\n" in text and "ARTMIND_ADMIN_UI_PORT=8381\n" in text
    assert "ARTMIND_KG_NEO4J_URI=" in text, "the scaffolded template is kept"
    assert vr.find(tmp_path / "personal").name == "personal"


def test_re_running_init_keeps_the_entry(tmp_path):
    (tmp_path / "a").mkdir()
    _init(str(tmp_path / "a"))

    out = _json(_init(str(tmp_path / "a")))

    assert out["registry"]["action"] == "unchanged" and len(vr.load()) == 1


def test_init_adopts_an_existing_vault_with_a_hand_set_port(tmp_path):
    (tmp_path / "old").mkdir()
    _init(str(tmp_path / "old"))
    vr.save([])  # a vault from before the registry: scaffolded, never registered
    config = tmp_path / "old" / ".artmind" / "config.env"
    config.write_text(config.read_text().replace("ARTMIND_SERVE_PORT=8380", "ARTMIND_SERVE_PORT=9100"))

    out = _json(_init(str(tmp_path / "old")))

    assert out["registry"]["ports"]["serve"] == 9100
    assert config.read_text().count("ARTMIND_SERVE_PORT") == 1


def test_a_registration_failure_does_not_fail_init(tmp_path):
    (tmp_path / "one" / "notes").mkdir(parents=True)
    (tmp_path / "two" / "notes").mkdir(parents=True)
    _init(str(tmp_path / "one" / "notes"))

    result = _init(str(tmp_path / "two" / "notes"))

    out = _json(result)
    assert out["registry"]["action"] == "failed"
    assert any("already registered" in w and "vault register --name" in w for w in out["warnings"])
    assert (tmp_path / "two" / "notes" / ".artmind" / "vault.yaml").is_file(), "the vault is still made"


def test_init_dry_run_writes_nothing_and_lists_the_registration(tmp_path):
    target = tmp_path / "fresh"
    target.mkdir()

    out = _json(_init(str(target), "--dryRun"))

    assert out["dry_run"] is True
    assert list(target.iterdir()) == [], "no git init, no .artmind/, nothing"
    assert not vr.registry_file().exists()
    planned = "\n".join(out["planned"])
    assert "git init" in planned and "create" in planned and "vault.yaml" in planned
    assert out["registry"] == {"action": "registered", "name": "fresh",
                               "ports": {"serve": 8380, "admin_ui": 8381},
                               "config_lines": ["ARTMIND_SERVE_PORT=8380", "ARTMIND_ADMIN_UI_PORT=8381"]}


def test_init_dry_run_on_a_current_vault_lists_nothing_to_write(tmp_path):
    (tmp_path / "a").mkdir()
    _init(str(tmp_path / "a"))

    out = _json(_init(str(tmp_path / "a"), "--dryRun"))

    assert out["planned"] == [] and out["registry"]["action"] == "unchanged"


def test_init_dry_run_with_force_is_refused(tmp_path):
    result = _init(str(tmp_path), "--dryRun", "--force")

    assert result.exit_code == 2 and "--force" in result.output


def test_init_dry_run_still_refuses_the_source_checkout():
    from pathlib import Path

    checkout = Path(__file__).resolve().parent.parent
    result = _init(str(checkout), "--dryRun")

    assert result.exit_code == 1


# ── setup ────────────────────────────────────────────────────────────────────


def test_setup_creates_the_registry_once(monkeypatch):
    from artmind import setup as setup_mod

    assert setup_mod.ensure_vault_registry() == {"action": "created", "path": str(vr.registry_file())}
    vr.save([vr.Entry(name="x", vault=vr.registry_file().parent, vault_id=None, serve=8380, admin_ui=8381)])

    assert setup_mod.ensure_vault_registry()["action"] == "ok"
    assert [e.name for e in vr.load()] == ["x"]


# ── serve ────────────────────────────────────────────────────────────────────


def _serve_preflight(**kw):
    from artmind.cli import _serve_registry_check

    return _serve_registry_check(**kw)


def test_serve_warns_once_for_an_unregistered_vault(tmp_path, capsys):
    vault = tmp_path / "v"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("ingest: {}\n")

    _serve_preflight(vault_dir=vault, port=8377)

    err = capsys.readouterr().err
    assert err.count("not in the machine registry") == 1 and "artmind init" in err


def test_serve_says_nothing_outside_a_vault_or_when_registered(tmp_path, capsys):
    (tmp_path / "v").mkdir()
    _init(str(tmp_path / "v"))
    capsys.readouterr()

    _serve_preflight(vault_dir=None, port=8377)
    _serve_preflight(vault_dir=tmp_path / "v", port=8380)

    assert "registry" not in capsys.readouterr().err


def test_serve_fails_loudly_when_its_port_is_taken(tmp_path, monkeypatch):
    (tmp_path / "v").mkdir()
    _init(str(tmp_path / "v"))
    monkeypatch.setattr(vr, "port_in_use", lambda port: port == 8380)
    monkeypatch.setattr(vr, "probe_health", lambda port: {"service": "artmind", "vault": "/elsewhere"})

    with pytest.raises(click.ClickException) as exc:
        _serve_preflight(vault_dir=tmp_path / "v", port=8380)

    message = exc.value.message
    assert "8380" in message and "'v'" in message and "/elsewhere" in message
    assert "artmind vault register --port N --vault" in message


def test_serve_names_an_unknown_process(tmp_path, monkeypatch):
    (tmp_path / "v").mkdir()
    _init(str(tmp_path / "v"))
    monkeypatch.setattr(vr, "port_in_use", lambda port: True)

    with pytest.raises(click.ClickException, match="an unknown process"):
        _serve_preflight(vault_dir=tmp_path / "v", port=8380)


# ── admin-ui ─────────────────────────────────────────────────────────────────


def test_admin_ui_port_defaults_to_the_env_var(monkeypatch):
    from artmind import cli as cli_mod

    seen = {}
    monkeypatch.setattr("artmind.webui.app.run_admin_ui", lambda host, port: seen.update(port=port))
    monkeypatch.setenv("ARTMIND_ADMIN_UI_PORT", "8391")

    result = CliRunner().invoke(cli_mod.cli, ["admin-ui"])

    assert result.exit_code == 0, result.output
    assert seen["port"] == 8391


def test_admin_ui_explicit_port_wins(monkeypatch):
    from artmind import cli as cli_mod

    seen = {}
    monkeypatch.setattr("artmind.webui.app.run_admin_ui", lambda host, port: seen.update(port=port))
    monkeypatch.setenv("ARTMIND_ADMIN_UI_PORT", "8391")

    CliRunner().invoke(cli_mod.cli, ["admin-ui", "--port", "8400"])

    assert seen["port"] == 8400


def test_admin_ui_help_names_the_env_var():
    result = CliRunner().invoke(cli, ["admin-ui", "--help"], terminal_width=200)

    # rich-click boxes the help; join its wrapped lines before looking for the name.
    flat = "".join(line.strip(" │") for line in result.output.splitlines())
    assert "ARTMIND_ADMIN_UI_PORT" in flat

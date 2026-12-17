"""`_entry` tries the vault's own serve port (federated spec §6, plan T1).

The environment's port first; whenever that is not this vault's serve, the port in
the vault's `.artmind/config.env` (written by the machine vault registry). Every test
records which URLs were asked for, so a proxy to the wrong port fails here.
"""

import io
import json
from unittest.mock import patch

import pytest

from artmind import _entry
from artmind.vault import serve_port_from_config


def _response(payload: dict):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    return _Resp(json.dumps(payload).encode())


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for key in ("ARTMIND_VAULT", "ARTMIND_NO_PROXY", "ARTMIND_SERVE_PORT", "ARTMIND_CONFIG_KEYS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


def _vault(root, port=None, config=None):
    (root / ".artmind").mkdir(parents=True)
    (root / ".artmind" / "vault.yaml").write_text("{}\n")
    if config is not None:
        (root / ".artmind" / "config.env").write_text(config)
    elif port is not None:
        (root / ".artmind" / "config.env").write_text(f"ARTMIND_SERVE_PORT={port}\n")
    return root


def _serves(monkeypatch, by_port: dict[int, str | None]):
    """A serve per port naming its vault; any other port is down. Returns the log of
    (kind, port) calls, where kind is `health` or `query`."""
    calls: list[tuple[str, int]] = []

    def _urlopen(request, *a, **k):
        url = request if isinstance(request, str) else request.full_url
        port = int(url.split(":")[2].split("/")[0])
        kind = "health" if url.endswith("/health") else "query"
        calls.append((kind, port))
        if port not in by_port:
            raise OSError("connection refused")
        if kind == "health":
            return _response({"service": "artmind", "status": "ok", "vault": by_port[port], "pid": 1})
        return _response({"exit_code": 0, "output": "{}\n", "stderr": ""})

    monkeypatch.setattr(_entry.urllib.request, "urlopen", _urlopen)
    return calls


def _run(monkeypatch, args=("query", "domains-overview")):
    """Run main(); returns 'proxied' or 'in-process'."""
    monkeypatch.setattr(_entry.sys, "argv", ["artmind", *args])
    with patch("artmind.cli.cli") as cli_mock:
        try:
            _entry.main()
        except SystemExit as exit_:
            assert exit_.code == 0
            assert not cli_mock.called
            return "proxied"
    cli_mock.assert_called_once()
    return "in-process"


def _queried(calls):
    return [port for kind, port in calls if kind == "query"]


# ── precedence ───────────────────────────────────────────────────────────────


def test_no_proxy_wins_over_everything(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    monkeypatch.chdir(vault)
    monkeypatch.setenv("ARTMIND_NO_PROXY", "1")
    calls = _serves(monkeypatch, {8377: str(vault), 8380: str(vault)})

    assert _run(monkeypatch) == "in-process"
    assert calls == []


def test_a_matching_environment_port_is_used_and_config_is_never_tried(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    monkeypatch.chdir(vault)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8390")
    calls = _serves(monkeypatch, {8390: str(vault), 8380: str(vault)})

    assert _run(monkeypatch) == "proxied"
    assert calls == [("health", 8390), ("query", 8390)]


def test_another_vaults_environment_port_falls_back_to_this_vaults_own(monkeypatch, tmp_path, capsys):
    """The federated case: an agent started for vault A queries vault B."""
    a = _vault(tmp_path / "a", port=8380)
    b = _vault(tmp_path / "b", port=8382)
    monkeypatch.chdir(b)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8380")
    calls = _serves(monkeypatch, {8380: str(a), 8382: str(b)})

    assert _run(monkeypatch) == "proxied"
    assert _queried(calls) == [8382]
    assert capsys.readouterr().err == ""  # normal operation: no note


def test_artmind_vault_picks_the_vault_whose_port_is_tried(monkeypatch, tmp_path):
    a = _vault(tmp_path / "a", port=8380)
    b = _vault(tmp_path / "b", port=8382)
    monkeypatch.chdir(a)
    monkeypatch.setenv("ARTMIND_VAULT", str(b))
    calls = _serves(monkeypatch, {8377: None, 8382: str(b)})

    assert _run(monkeypatch) == "proxied"
    assert _queried(calls) == [8382]


def test_another_vaults_port_and_no_own_port_runs_in_process_with_the_note(monkeypatch, tmp_path, capsys):
    a = _vault(tmp_path / "a")
    b = _vault(tmp_path / "b")
    monkeypatch.chdir(b)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8380")
    calls = _serves(monkeypatch, {8380: str(a)})

    assert _run(monkeypatch) == "in-process"
    assert _queried(calls) == []
    err = capsys.readouterr().err
    assert str(a) in err and "running in-process" in err


def test_no_environment_port_and_nothing_on_the_default_uses_the_vaults_own(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    monkeypatch.chdir(vault)
    calls = _serves(monkeypatch, {8380: str(vault)})

    assert _run(monkeypatch) == "proxied"
    assert calls == [("health", 8377), ("health", 8380), ("query", 8380)]


def test_a_vault_on_the_default_port_is_found_there_first(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v")
    monkeypatch.chdir(vault)
    calls = _serves(monkeypatch, {8377: str(vault)})

    assert _run(monkeypatch) == "proxied"
    assert calls == [("health", 8377), ("query", 8377)]


def test_an_inherited_port_is_dropped_and_never_tried(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8382)
    monkeypatch.chdir(vault)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8380")
    monkeypatch.setenv("ARTMIND_CONFIG_KEYS", "ARTMIND_SERVE_PORT")
    calls = _serves(monkeypatch, {8380: str(vault), 8382: str(vault)})

    assert _run(monkeypatch) == "proxied"
    assert 8380 not in [port for _, port in calls]
    assert _queried(calls) == [8382]


def test_the_own_port_held_by_another_vault_runs_in_process(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    other = _vault(tmp_path / "other")
    monkeypatch.chdir(vault)
    calls = _serves(monkeypatch, {8380: str(other)})

    assert _run(monkeypatch) == "in-process"
    assert _queried(calls) == []


def test_the_same_port_in_env_and_config_is_asked_once(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    other = _vault(tmp_path / "other")
    monkeypatch.chdir(vault)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8380")
    calls = _serves(monkeypatch, {8380: str(other)})

    assert _run(monkeypatch) == "in-process"
    assert calls == [("health", 8380)]


def test_outside_any_vault_no_config_is_read(monkeypatch, tmp_path):
    calls = _serves(monkeypatch, {})
    with patch.object(_entry, "serve_port_from_config", side_effect=AssertionError("read")):
        assert _run(monkeypatch) == "in-process"
    assert calls == [("health", 8377)]


def test_non_query_commands_never_probe(monkeypatch, tmp_path):
    vault = _vault(tmp_path / "v", port=8380)
    monkeypatch.chdir(vault)
    calls = _serves(monkeypatch, {8380: str(vault)})

    assert _run(monkeypatch, ("vault", "list")) == "in-process"
    assert calls == []


# ── the reader ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "config, expected",
    [
        ("ARTMIND_SERVE_PORT=8380\n", 8380),
        ('ARTMIND_SERVE_PORT="8380"\n', 8380),
        ("ARTMIND_SERVE_PORT='8380'  # allocated\n", 8380),
        ("  export ARTMIND_SERVE_PORT = 8380 # c\n", 8380),
        ("# ARTMIND_SERVE_PORT=8380\n\nOTHER=1\n", None),
        ("ARTMIND_SERVE_PORT=\n", None),
        ("ARTMIND_SERVE_PORT=eighty\n", None),
        ("ARTMIND_SERVE_PORT=70000\n", None),
    ],
)
def test_reader(tmp_path, config, expected):
    assert serve_port_from_config(_vault(tmp_path / "v", config=config)) == expected


def test_reader_without_a_config_file(tmp_path):
    assert serve_port_from_config(_vault(tmp_path / "v")) is None
    assert serve_port_from_config(tmp_path / "missing") is None


def test_the_note_names_the_own_port_when_its_serve_is_down(monkeypatch, tmp_path, capsys):
    a = _vault(tmp_path / "a", port=8380)
    b = _vault(tmp_path / "b", port=8382)
    monkeypatch.chdir(b)
    monkeypatch.setenv("ARTMIND_SERVE_PORT", "8380")
    _serves(monkeypatch, {8380: str(a)})

    assert _run(monkeypatch) == "in-process"
    err = capsys.readouterr().err
    assert "its own port 8382" in err and "artmind init" not in err

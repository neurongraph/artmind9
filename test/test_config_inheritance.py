"""Config-file values do not cross into a child artmind process.

paths.py loads config files into os.environ, and a real environment variable
beats every config file. Without the marker (paths.config_keys_marker), an
artmind process started by another one -- an agent's Bash after `cd` into a
second vault -- would take the first vault's values for the user's own and
query the first vault's graph.

Subprocesses throughout: paths.py loads config at import.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# The parent: load config, then hand back the env a child would get.
_PARENT = (
    "import json, os, sys, paths;"
    "change = sys.argv[1:] and sys.argv[1];"
    "change and os.environ.__setitem__(change, 'changed-by-parent');"
    "print(json.dumps({'child_env': paths.child_env(),"
    " 'marker': paths.config_keys_marker(exclude=sys.argv[2:])}))"
)

# The child: what it ends up with after its own paths.py load.
_CHILD = (
    "import json, os, paths;"
    "print(json.dumps({"
    "'db': os.environ.get('ARTMIND_KG_NEO4J_DATABASE'),"
    "'model': os.environ.get('ARTMIND_KG_LLM_MODEL'),"
    "'marker': os.environ.get('ARTMIND_CONFIG_KEYS'),"
    "'vault': str(paths.ARTMIND_VAULT_DIR)}))"
)

_KEYS = ("ARTMIND_HOME", "ARTMIND_DATA_DIR", "ARTMIND_VAULT", "ARTMIND_KG_NEO4J_DATABASE",
         "ARTMIND_KG_LLM_MODEL", "ARTMIND_ALLOW_REPO_ENV", "ARTMIND_CONFIG_KEYS")


def _base_env(home: Path, **extra) -> dict[str, str]:
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "HOME": str(home)}
    for key in _KEYS:
        env.pop(key, None)
    env.update(extra)
    return env


def _run(code: str, cwd: Path, env: dict[str, str], *args: str) -> dict:
    result = subprocess.run([sys.executable, "-c", code, *args],
                            capture_output=True, text=True, env=env, cwd=cwd)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _vault(root: Path, db: str) -> Path:
    (root / ".artmind").mkdir(parents=True)
    (root / ".artmind" / "vault.yaml").write_text("ingest: {}\n")
    (root / ".artmind" / "config.env").write_text(f"ARTMIND_KG_NEO4J_DATABASE={db}\n")
    return root


def _setup(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    (home / ".artmind").mkdir(parents=True)
    (home / ".artmind" / "config.env").write_text("ARTMIND_KG_LLM_MODEL=machine-model\n")
    return home, _vault(tmp_path / "A", "graph_a"), _vault(tmp_path / "W", "graph_w")


def test_a_child_in_another_vault_uses_that_vaults_config(tmp_path):
    home, vault_a, vault_w = _setup(tmp_path)
    child_env = _run(_PARENT, vault_a, _base_env(home))["child_env"]
    assert child_env["ARTMIND_KG_NEO4J_DATABASE"] == "graph_a", "the parent loaded A's config"

    child = _run(_CHILD, vault_w, child_env)

    assert child["vault"] == str(vault_w.resolve())
    assert child["db"] == "graph_w", "W's own config must win over A's inherited value"
    assert child["model"] == "machine-model", "machine config is reloaded, not lost"
    assert child["marker"] is None, "the marker is consumed, never passed further"


def test_without_the_marker_the_parent_value_leaks(tmp_path):
    """The failure the marker exists for: plain os.environ inheritance."""
    home, vault_a, vault_w = _setup(tmp_path)
    child_env = _run(_PARENT, vault_a, _base_env(home))["child_env"]
    child_env.pop("ARTMIND_CONFIG_KEYS")

    assert _run(_CHILD, vault_w, child_env)["db"] == "graph_a"


def test_a_real_environment_variable_still_wins_in_the_child(tmp_path):
    home, vault_a, vault_w = _setup(tmp_path)
    env = _base_env(home, ARTMIND_KG_NEO4J_DATABASE="exported")
    child_env = _run(_PARENT, vault_a, env)["child_env"]

    assert "ARTMIND_KG_NEO4J_DATABASE" not in child_env.get("ARTMIND_CONFIG_KEYS", "")
    assert _run(_CHILD, vault_w, child_env)["db"] == "exported"


def test_a_child_outside_any_vault_loses_the_vaults_graph(tmp_path):
    home, vault_a, _ = _setup(tmp_path)
    outside = tmp_path / "project"
    outside.mkdir()
    child_env = _run(_PARENT, vault_a, _base_env(home))["child_env"]

    child = _run(_CHILD, outside, child_env)

    assert child["db"] is None
    assert child["model"] == "machine-model"


def test_a_key_the_parent_changed_is_passed_as_set(tmp_path):
    home, vault_a, vault_w = _setup(tmp_path)
    child_env = _run(_PARENT, vault_a, _base_env(home), "ARTMIND_KG_NEO4J_DATABASE")["child_env"]

    assert _run(_CHILD, vault_w, child_env)["db"] == "changed-by-parent"


def test_excluded_keys_are_not_named(tmp_path):
    home, vault_a, _ = _setup(tmp_path)
    out = _run(_PARENT, vault_a, _base_env(home), "", "ARTMIND_KG_NEO4J_DATABASE")

    named = out["marker"]["ARTMIND_CONFIG_KEYS"].split(",")
    assert "ARTMIND_KG_NEO4J_DATABASE" not in named
    assert "ARTMIND_KG_LLM_MODEL" in named


def test_no_config_files_means_no_marker(tmp_path):
    home = tmp_path / "home"
    (home / ".artmind").mkdir(parents=True)
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    out = _run(_PARENT, outside, _base_env(home))

    assert "ARTMIND_CONFIG_KEYS" not in out["child_env"]
    assert out["marker"] == {}


def test_entry_drops_an_inherited_serve_port(monkeypatch):
    """`_entry` picks the serve before paths loads: the parent's configured
    port must not choose the child's serve."""
    from artmind import _entry

    monkeypatch.setenv("ARTMIND_SERVE_PORT", "9999")
    monkeypatch.setenv("ARTMIND_CONFIG_KEYS", "ARTMIND_SERVE_PORT")
    monkeypatch.setattr(sys, "argv", ["artmind", "query", "--help"])
    seen = {}
    monkeypatch.setattr(_entry, "_served_vault", lambda url: (seen.setdefault("url", url) and False, None))

    import artmind.cli

    monkeypatch.setattr(artmind.cli, "cli", lambda: None)
    _entry.main()

    assert seen["url"] == f"http://127.0.0.1:{_entry.DEFAULT_PORT}"
    assert "ARTMIND_CONFIG_KEYS" not in os.environ


def test_agent_env_carries_the_marker_but_not_for_explicit_keys(monkeypatch):
    import paths
    from artmind.webui import agent

    monkeypatch.setattr(paths, "CONFIG_ENV_VALUES", {"ARTMIND_X": "1", "ANTHROPIC_BASE_URL": "u"})
    monkeypatch.setenv("ARTMIND_X", "1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "u")

    env = agent._budget_env({"ANTHROPIC_BASE_URL": "explicit"})

    assert env["ARTMIND_CONFIG_KEYS"] == "ARTMIND_X"
    assert env["ANTHROPIC_BASE_URL"] == "explicit"

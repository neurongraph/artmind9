"""`artmind index-lite run|status` (plan T7). Invented folders; stubbed LLM."""

import json

import pytest
from click.testing import CliRunner

from artmind.cli import cli
from artmind.index_lite import describe


@pytest.fixture
def vault(tmp_path, monkeypatch):
    import paths

    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    monkeypatch.setattr(paths, "ARTMIND_HOME", vault / ".artmind")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(describe, "_describe_llm", lambda m, p: "an invented file")
    monkeypatch.setattr(describe, "text_model", lambda: "m")
    return vault


def _config(vault, text):
    (vault / ".artmind" / "index_lite.yaml").write_text(text)


def _cli(*args):
    return CliRunner().invoke(cli, ["index-lite", *args, "--compact"])


def _docs(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("invented")
    return docs


def test_run_writes_the_index_and_the_envelope(vault, tmp_path):
    _config(vault, f"roots:\n  - {{name: docs, path: '{_docs(tmp_path)}', mode: files}}\n")

    result = _cli("run")

    assert result.exit_code == 0, result.output
    out = json.loads(result.stdout)
    assert list(out)[:3] == ["command", "warnings", "next"] and out["command"] == "index-lite run"
    [root] = out["roots"]
    assert (root["root"], root["files"], root["llm_calls"], root["written"]) == ("docs", 1, 1, True)
    assert (vault / "Index" / "docs" / "index.md").is_file()
    assert out["effect"]["changes"][0] == {"kind": "index_write", "count": 1, "sample": ["Index/docs/index.md"]}


def test_a_root_missing_on_this_machine_is_skipped_with_a_warning(vault, tmp_path):
    _config(vault, f"roots:\n  - {{name: gone, path: '{tmp_path / 'nowhere'}', mode: files}}\n")

    out = json.loads(_cli("run").stdout)

    assert out["roots"] == [] and out["skipped"][0]["root"] == "gone"
    assert any("not on this machine" in w for w in out["warnings"])


def test_an_unknown_root_and_a_bad_config_exit_1(vault, tmp_path):
    _config(vault, f"roots:\n  - {{name: docs, path: '{_docs(tmp_path)}', mode: files}}\n")
    unknown = _cli("run", "--root", "nope")
    assert unknown.exit_code == 1 and "no root named nope" in unknown.output

    _config(vault, "roots:\n  - {name: docs, path: /x, mode: everything}\n")
    bad = _cli("status")
    assert bad.exit_code == 1 and "mode" in bad.output


def test_no_harvest_and_the_cap_flag(vault, tmp_path):
    docs = _docs(tmp_path)
    (docs / "b.txt").write_text("more")
    _config(vault, f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n")

    out = json.loads(_cli("run", "--maxFiles", "1", "--noHarvest").stdout)

    assert out["roots"][0]["deferred"] == 1
    assert out["next"].startswith("artmind index-lite run") and "1 in docs" in out["next"]


def test_status_reports_and_validates(vault, tmp_path):
    docs = _docs(tmp_path)
    _config(vault, f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n")
    _cli("run")
    (docs / "new.txt").write_text("new")

    result = _cli("status")

    assert result.exit_code == 0, result.output
    out = json.loads(result.stdout)
    [row] = out["roots"]
    assert (row["root"], row["indexed"], row["new"], row["changed"]) == ("docs", 1, 1, 0)
    assert row["generated_at"] and out["problems"] == []


def test_status_refuses_a_root_inside_a_vault(vault, tmp_path):
    (vault / "Notes").mkdir()
    _config(vault, f"roots:\n  - {{name: notes, path: '{vault / 'Notes'}', mode: files}}\n")

    result = _cli("status")

    assert result.exit_code == 1
    assert "inside the vault" in json.loads(result.stdout)["problems"][0]


def test_run_refuses_a_root_inside_a_vault_and_writes_nothing(vault, tmp_path):
    (vault / "Notes").mkdir()
    _config(vault, f"roots:\n  - {{name: notes, path: '{vault / 'Notes'}', mode: files}}\n")

    for args in (("run",), ("run", "--dryRun")):
        result = _cli(*args)
        assert result.exit_code == 1 and "inside the vault" in result.output
    assert not (vault / "Index").exists()


def test_status_refuses_a_root_another_registered_vault_indexes(vault, tmp_path):
    from artmind import vault_registry as vr

    docs = _docs(tmp_path)
    other = tmp_path / "other"
    (other / ".artmind").mkdir(parents=True)
    (other / ".artmind" / "vault.yaml").write_text("vault_id: other-id\n")
    (other / ".artmind" / "index_lite.yaml").write_text(f"roots:\n  - {{name: theirs, path: '{docs}', mode: files}}\n")
    vr.register(other, name="work")
    _config(vault, f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n")

    result = _cli("status")

    assert result.exit_code == 1
    assert "'work'" in json.loads(result.stdout)["problems"][0]


def test_outside_a_vault_it_says_so(monkeypatch):
    import paths

    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", None)
    result = _cli("run")

    assert result.exit_code == 1 and "inside one" in result.output


def test_a_core_only_install_fails_with_the_friendly_message(vault, tmp_path, monkeypatch):
    import importlib.util

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "deck.pptx").write_bytes(b"x")
    _config(vault, f"roots:\n  - {{name: docs, path: '{docs}', mode: files}}\n")
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "langchain_text_splitters" else real(name, *a))

    result = _cli("run")

    assert result.exit_code == 1 and "artmind9[ingest]" in result.output
    assert _cli("run", "--dryRun").exit_code == 0


def test_the_index_schema_is_chunks_only_and_packaged():
    from pathlib import Path

    import yaml

    from artmind.setup import PACKAGE_SCHEMAS_DIR

    schema = yaml.safe_load((Path(PACKAGE_SCHEMAS_DIR) / "index_schema.yaml").read_text())
    assert schema["name"] == "index" and schema["graph_extraction"] is False

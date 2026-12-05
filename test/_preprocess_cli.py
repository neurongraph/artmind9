"""Shared set-up for the `artmind preprocess` CLI tests. Invented names only."""
import json

import pytest
from click.testing import CliRunner

import paths
from artmind.cli import cli

RECIPE = """\
name: voice-note
version: 1
applies_to: [audio]
steps:
  - id: names
    kind: names
  - id: clean
    kind: llm
    mode: per_paragraph
    prompt: clean.md
"""


@pytest.fixture
def pp_home(tmp_path, monkeypatch):
    recipes, plan = tmp_path / "preprocess", tmp_path / "plan"
    plan.mkdir()
    monkeypatch.setattr(paths, "DOMAIN_PREPROCESS_DIR", recipes)
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", plan)
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return tmp_path


def draft(root, text=RECIPE, prompt="Clean.\nTEXT:\n{text}"):
    d = root / "drafts" / "voice-note"
    d.mkdir(parents=True, exist_ok=True)
    (d / "preprocess.yaml").write_text(text)
    (d / "clean.md").write_text(prompt)
    return d


def run(*args, code=0):
    r = CliRunner().invoke(cli, ["preprocess", *args, "--compact"])
    assert r.exit_code == code, r.output
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    return json.loads(lines[-1]) if lines else r

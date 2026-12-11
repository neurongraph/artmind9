"""Shared set-up for the `artmind vocabulary` CLI tests. Invented names only."""
import json

import pytest
import yaml
from click.testing import CliRunner

import paths
from artmind.cli import cli

SCHEMA = """\
domain: journal
entity_types:
  PERSON: {identity: name, description: A person.}
  ORGANIZATION: {identity: name, admit: always, description: An organisation.}
  EMOTION: {identity: category, description: A feeling.}
"""


@pytest.fixture
def voc_home(tmp_path, monkeypatch):
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "journal_schema.yaml").write_text(SCHEMA)
    for name, value in {"DOMAIN_VOCABULARY_DIR": tmp_path / "vocabulary", "DOMAIN_SCHEMAS_DIR": schemas,
                        "DOMAIN_PLAN_DIR": tmp_path / "plan", "LOGS_DIR": tmp_path / "logs",
                        "KG_DIR": tmp_path / "kg"}.items():
        monkeypatch.setattr(paths, name, value)
    return tmp_path


def seed(root, *entries):
    d = root / "vocabulary"
    d.mkdir(exist_ok=True)
    (d / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal", "entries": list(entries)}))
    return d / "journal.yaml"


def stage(root, folder, *texts):
    d = root / "kg" / "journal" / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": f"{folder}_{i}", "text": t} for i, t in enumerate(texts)]))


def run(*args, code=0):
    r = CliRunner().invoke(cli, ["vocabulary", *args, "--compact"])
    assert r.exit_code == code, r.output
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    return json.loads(lines[-1]) if lines else r

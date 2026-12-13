"""Two fake vaults for the `vault carry-over` tests. Invented names only."""
import json

import pytest
import yaml
from click.testing import CliRunner

import paths
from artmind.cli import cli

V1_SCHEMA = """\
domain: {d}
entity_types:
  PERSON: {{identity: name, description: A person.}}
  MEETING: {{identity: occasion, description: A meeting.}}
"""
PACKAGED = "personal_journal"  # a name the package ships


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_vault(root, vault_id, version=None):
    write(root / ".artmind" / "vault.yaml",
          f'vault_id: "{vault_id}"\ningest:\n  trigger: manual\n  mappings: []\n')
    if version is not None:
        write(root / ".artmind" / "data_model.yaml", f"version: {version}\n")
    return root


@pytest.fixture
def vaults(tmp_path, monkeypatch):
    v1 = make_vault(tmp_path / "v1", "old-id", version=1)
    v2 = make_vault(tmp_path / "v2", "new-id")
    write(v1 / ".artmind" / "vault.yaml",
          'vault_id: "old-id"\ningest:\n  trigger: manual\n  mappings:\n  - {path: Notes, domain: journal}\n')
    # documents
    write(v1 / "Notes" / "a.md", "note a")
    write(v1 / "Notes" / "sub" / "b.md", "note b")
    write(v1 / "benchmarking" / "plan_labels.yaml", "x: 1")
    write(v1 / "_Topics" / "t.md", "topic")
    write(v1 / ".obsidian" / "app.json", "{}")
    write(v1 / ".git" / "HEAD", "ref")
    write(v1 / ".claude" / "skills" / "s", "skill")
    # config
    write(v1 / ".artmind" / "domains" / "views" / "v" / "view.yaml", "name: v")
    write(v1 / ".artmind" / "domains" / "plan" / "journal.yaml", "name_corrections: {}")
    write(v1 / ".artmind" / "reviews" / "r.md", "review")
    # never copied
    write(v1 / ".artmind" / "logs" / "l.log", "log")
    write(v1 / ".artmind" / "data" / "kg" / "journal" / "doc" / "document.json", "{}")
    # schemas: one packaged, one vault-only valid-ish, one failing
    write(v1 / ".artmind" / "domains" / "schemas" / "journal_schema.yaml", V1_SCHEMA.format(d="journal"))
    write(v1 / ".artmind" / "domains" / "schemas" / "personal_journal_schema.yaml", "name: stale\n")
    write(v1 / ".artmind" / "domains" / "schemas" / "broken_schema.yaml", "domain: broken\nentity_types: [not, a, map]\n")
    # structured
    write(v1 / ".artmind" / "data" / "structured" / "journal" / "t.parquet", "pq")
    write(v1 / ".artmind" / "data" / "structured_text" / "journal" / "t.csv", "a,b")
    # same-as
    groups = {"groups": [
        {"canonical": "asha bose|PERSON|journal", "members": ["asha bose|PERSON|journal", "ab|PERSON|journal"]},
        {"canonical": "dev rao|PERSON|journal", "mode": "link",
         "members": ["dev rao|PERSON|journal", "d rao|PERSON|journal", "DEV RAO|PERSON|journal"]},
        {"canonical": "standup|MEETING|journal", "members": ["standup|MEETING|journal", "daily|MEETING|journal"]},
        {"canonical": "mix|PERSON|journal", "members": ["mix|PERSON|journal", "mixed|ORG|journal"]},
        {"canonical": "zed|WIDGET|journal", "members": ["zed|WIDGET|journal", "zz|WIDGET|journal"]},
        {"canonical": "ana|PERSON|nodomain", "members": ["ana|PERSON|nodomain", "an|PERSON|nodomain"]},
    ]}
    write(v1 / ".artmind" / "same_as.yaml", yaml.safe_dump(groups))
    # v1 staging holds the display form (read-only for carry-over)
    import json
    obs = [
        {"key": "asha bose|PERSON|journal", "canonical_name": "Asha Bose", "name": "asha", "entity_class": "PERSON", "_domain": "journal"},
        {"key": "asha bose|PERSON|journal", "canonical_name": "Asha Bose", "name": "Asha", "entity_class": "PERSON", "_domain": "journal"},
        {"key": "asha bose|PERSON|journal", "canonical_name": "ASHA BOSE", "name": "x", "entity_class": "PERSON", "_domain": "journal"},
        {"key": "ab|PERSON|journal", "canonical_name": "AB", "name": "ab", "entity_class": "PERSON", "_domain": "journal"},
        {"key": "dev rao|PERSON|journal", "canonical_name": "Dev Rao", "name": "Dev", "entity_class": "PERSON", "_domain": "journal"},
    ]
    write(v1 / ".artmind" / "data" / "kg" / "journal" / "doc" / "observations.json", json.dumps(obs))
    # the target's seeded schema
    write(v2 / ".artmind" / "domains" / "schemas" / "journal_schema.yaml", V1_SCHEMA.format(d="journal"))
    write(v2 / ".artmind" / "domains" / "meta.yaml", "{}\n")
    for name, value in {"DOMAIN_VOCABULARY_DIR": v2 / ".artmind" / "domains" / "vocabulary"}.items():
        monkeypatch.setattr(paths, name, value)
    monkeypatch.chdir(v2)
    monkeypatch.delenv("ARTMIND_VAULT", raising=False)
    return v1, v2


def run(*args, expect=0):
    result = CliRunner().invoke(cli, ["vault", "carry-over", *args, "--compact"])
    assert result.exit_code == expect, result.output
    return json.loads(result.stdout) if expect == 0 else result


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}

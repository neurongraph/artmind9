"""The narrator: `set_narrator`, the schema key, `vocabulary narrator`, the ingest refusal and
auto-set, the candidates fallback, the doctor row, carry-over and `vault new --narrator`."""
import json

import pytest
import yaml
from click.testing import CliRunner

import paths
from _linking import SCHEMA as LINK_SCHEMA
from _vocabulary_cli import SCHEMA as CLI_SCHEMA, run, seed, voc_home  # noqa: F401
from artmind import schema_validate as sv
from artmind.cli import cli
from artmind.linking import candidates, prompts
from artmind.vocabulary import review, status
from artmind.vocabulary.model import Entry, Vocabulary, VocabularyError

NARRATOR_SCHEMA = CLI_SCHEMA + "narrator:\n  entity_class: PERSON\n  guidance: First person; I is one person.\n"


def write_schema(root, text=NARRATOR_SCHEMA):
    (root / "schemas" / "journal_schema.yaml").write_text(text)


# ── schema key ───────────────────────────────────────────────────────────────

def _errors(extra: dict) -> list[str]:
    schema = {"entity_types": {"PERSON": {"identity": "name"}, "EVENT": {"identity": "occasion"}}, **extra}
    return sv._narrator_errors(schema, schema["entity_types"], "s")


def test_schema_narrator_good_and_reader():
    good = {"narrator": {"entity_class": "PERSON", "guidance": "I is the diarist."}}
    assert _errors(good) == []
    assert sv.schema_narrator(good) == {"entity_class": "PERSON", "guidance": "I is the diarist."}
    assert sv.schema_narrator({}) is None


@pytest.mark.parametrize("setting, text", [
    ("PERSON", "must be a map"),
    ({"guidance": "x"}, "entity_class: required"),
    ({"entity_class": "NOPE"}, "not a class"),
    ({"entity_class": "EVENT"}, "identity `name`"),
    ({"entity_class": "PERSON", "extra": 1}, "unknown key"),
    ({"entity_class": "PERSON", "guidance": 3}, "guidance: must be a string"),
])
def test_schema_narrator_errors(setting, text):
    assert any(text in e for e in _errors({"narrator": setting}))


def test_packaged_journal_schema_declares_a_narrator():
    import yaml as y
    from pathlib import Path
    import artmind

    schema = y.safe_load((Path(artmind.__file__).parent / "domains/schemas/personal_journal_schema.yaml").read_text())
    assert sv.schema_narrator(schema)["entity_class"] == "PERSON"


# ── prompt gate ──────────────────────────────────────────────────────────────

def test_prompt_narrator_text_only_with_a_narrator_candidate():
    with_n, _ = candidates.build("Ash Ren went out.", _vocab(narrator=True), LINK_SCHEMA)
    without, _ = candidates.build("Mara went out.", _vocab(narrator=False), LINK_SCHEMA)
    p1, p2 = prompts.call1("t", LINK_SCHEMA, with_n), prompts.call1("t", LINK_SCHEMA, without)
    assert 'for the narrator' in p1 and "includes the narrator" in p1
    assert "narrator" not in p2.lower()


def _vocab(narrator: bool):
    return Vocabulary("journal", [Entry("v-1", "Ash Ren", "PERSON", "accepted", narrator=narrator),
                                  Entry("v-2", "Mara Quill", "PERSON", "accepted")])


# ── set_narrator ─────────────────────────────────────────────────────────────

def test_set_narrator_links_an_existing_entry_and_clears_the_other():
    v = Vocabulary("j", [Entry("v-1", "Alex Doe", "PERSON", "pending", aliases=["Alex"]),
                         Entry("v-2", "Old One", "PERSON", "accepted", narrator=True)])
    new, line = review.set_narrator(v, "alex", "PERSON", aliases=["Lex"])
    e = new.get("v-1")
    assert e.narrator and e.status == "accepted" and "Lex" in e.aliases
    assert not new.get("v-2").narrator and "was v-2" in line


def test_set_narrator_creates_an_entry():
    new, _ = review.set_narrator(Vocabulary("j", []), "Sam Roe", "PERSON", aliases=["Sam"])
    (e,) = new.entries
    assert (e.name, e.status, e.source, e.narrator, e.aliases) == ("Sam Roe", "accepted", "user", True, ["Sam"])
    assert e.id.startswith("v-")


def test_set_narrator_refuses_an_ambiguous_name():
    v = Vocabulary("j", [Entry("v-1", "Alex Doe", "PERSON", "accepted", aliases=["Alex"]),
                         Entry("v-2", "Alex Poe", "PERSON", "accepted", aliases=["Alex"])])
    with pytest.raises(VocabularyError, match="v-1.*v-2"):
        review.set_narrator(v, "Alex", "PERSON")


# ── the command ──────────────────────────────────────────────────────────────

def test_command_defaults_the_class_from_the_schema(voc_home):
    write_schema(voc_home)
    out = run("narrator", "--domain", "journal", "--name", "Alex Doe")
    (e,) = yaml.safe_load((voc_home / "vocabulary" / "journal.yaml").read_text())["entries"]
    assert e["class"] == "PERSON" and e["narrator"] is True
    assert out["decision"].endswith("(narrator)")


def test_command_refuses_without_a_class_or_with_a_non_name_class(voc_home):
    r = CliRunner().invoke(cli, ["vocabulary", "narrator", "--domain", "journal", "--name", "Alex"])
    assert r.exit_code == 1 and "--entityClass" in r.output
    r = CliRunner().invoke(cli, ["vocabulary", "narrator", "--domain", "journal", "--name", "Joy",
                                 "--entityClass", "EMOTION"])
    assert r.exit_code == 1 and "name-identity" in r.output


# ── refusal, auto-set, status ────────────────────────────────────────────────

def test_narrator_missing_and_status(voc_home):
    write_schema(voc_home)
    m = status.narrator_missing("journal")
    assert m["entity_class"] == "PERSON" and "vocabulary narrator --domain journal" in m["command"]
    assert status.domain_status("journal")["narrator"] == "missing"
    seed(voc_home, {"id": "v-a", "name": "Alex Doe", "class": "PERSON", "status": "accepted", "narrator": True})
    assert status.narrator_missing("journal") is None
    assert status.domain_status("journal")["narrator"] == "set"


def test_status_narrator_is_none_without_a_declaration(voc_home):
    assert status.narrator_missing("journal") is None
    assert status.domain_status("journal")["narrator"] is None


def test_plan_config_narrator_counts_as_set(voc_home):
    write_schema(voc_home)
    (voc_home / "plan").mkdir()
    (voc_home / "plan" / "journal.yaml").write_text(yaml.safe_dump({"narrator": {"entity_class": "PERSON", "name": "Alex"}}))
    assert status.narrator_missing("journal") is None


def test_ensure_narrator_sets_it_from_the_manifest(voc_home, monkeypatch):
    write_schema(voc_home)
    monkeypatch.setattr(status, "manifest_narrator", lambda: "Alex Doe")
    assert status.ensure_narrator("journal") is None
    (e,) = yaml.safe_load((voc_home / "vocabulary" / "journal.yaml").read_text())["entries"]
    assert e["name"] == "Alex Doe" and e["narrator"] is True


def test_ensure_narrator_reports_when_the_manifest_is_silent(voc_home, monkeypatch):
    write_schema(voc_home)
    monkeypatch.setattr(status, "manifest_narrator", lambda: None)
    assert status.ensure_narrator("journal")["domain"] == "journal"
    assert not (voc_home / "vocabulary" / "journal.yaml").exists()


def test_sync_dry_run_warns_and_real_run_refuses(voc_home, monkeypatch, ingest_env):
    import artmind.cli as cli_module

    monkeypatch.setattr(cli_module, "_get_available_domains", lambda: ["journal"])
    write_schema(voc_home)
    monkeypatch.setattr(status, "manifest_narrator", lambda: None)
    note = voc_home / "a.md"
    note.write_text("# Day\nI walked.\n")
    dry = CliRunner().invoke(cli, ["ingest", "sync", str(note), "--domain", "journal", "--dryRun", "--compact"])
    assert dry.exit_code == 0, dry.output
    payload = json.loads([ln for ln in dry.stdout.splitlines() if ln.startswith("{")][-1])
    assert any("narrator" in w for w in payload["warnings"])
    assert payload["next"].startswith("artmind vocabulary narrator --domain journal")
    real = CliRunner().invoke(cli, ["ingest", "sync", str(note), "--domain", "journal"])
    assert real.exit_code == 1 and "vocabulary narrator" in real.output


# ── candidates fallback ──────────────────────────────────────────────────────

def test_candidates_use_the_plan_config_narrator_when_an_entry_matches(voc_home):
    (voc_home / "plan").mkdir()
    (voc_home / "plan" / "journal.yaml").write_text(
        yaml.safe_dump({"narrator": {"entity_class": "PERSON", "name": "Mara Quill"}}))
    v = Vocabulary("journal", [Entry("v-00000001", "Mara Quill", "PERSON", "pending")])
    cands, _ = candidates.build("Nothing named here.", v, LINK_SCHEMA)
    assert [(c.entry_id, c.narrator) for c in cands] == [("v-00000001", True)]


def test_candidates_skip_a_config_narrator_with_no_entry(voc_home):
    (voc_home / "plan").mkdir()
    (voc_home / "plan" / "journal.yaml").write_text(
        yaml.safe_dump({"narrator": {"entity_class": "PERSON", "name": "Nobody Known"}}))
    cands, _ = candidates.build("Mara Quill left.", Vocabulary("journal", [Entry("v-1", "Mara Quill", "PERSON", "accepted")]), LINK_SCHEMA)
    assert [c.narrator for c in cands] == [False]


def test_the_vocabulary_narrator_wins_over_the_config(voc_home):
    (voc_home / "plan").mkdir()
    (voc_home / "plan" / "journal.yaml").write_text(
        yaml.safe_dump({"narrator": {"entity_class": "PERSON", "name": "Mara Quill"}}))
    v = Vocabulary("journal", [Entry("v-1", "Mara Quill", "PERSON", "accepted"),
                               Entry("v-2", "Ash Ren", "PERSON", "accepted", narrator=True)])
    cands, _ = candidates.build("x", v, LINK_SCHEMA)
    assert cands[0].entry_id == "v-2" and cands[0].narrator


# ── doctor ───────────────────────────────────────────────────────────────────

def test_doctor_row(voc_home, tmp_path):
    from artmind import vault_doctor

    write_schema(voc_home)
    (voc_home / "kg" / "journal").mkdir(parents=True)
    row = vault_doctor.check_narrator()
    assert row.name == "narrator" and row.status == vault_doctor.WARN
    assert "vocabulary narrator --domain journal" in row.fix
    seed(voc_home, {"id": "v-a", "name": "Alex Doe", "class": "PERSON", "status": "accepted", "narrator": True})
    assert vault_doctor.check_narrator().status == vault_doctor.OK


# ── vault new --narrator ─────────────────────────────────────────────────────

def test_vault_new_narrator_is_recorded_in_the_manifest(tmp_path):
    from artmind import manifest, vault_new as vn

    plan = vn.build_plan("v1", directory=str(tmp_path / "v"), local_only=True, narrator="  Alex   Doe ")
    assert plan.narrator == "Alex Doe" and "narrator Alex Doe" in vn.describe(plan, False)
    vault = tmp_path / "v"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("# my manifest\ningest:\n  trigger: manual\n")
    assert manifest.write_narrator(vault, "Alex Doe") is True
    text = (vault / ".artmind" / "vault.yaml").read_text()
    assert text.startswith("# my manifest") and manifest.read_narrator(vault) == "Alex Doe"
    assert manifest.write_narrator(vault, "Other") is False


def test_vault_new_join_refuses_narrator():
    from artmind import vault_new as vn

    with pytest.raises(vn.VaultNewError, match="--narrator"):
        vn.build_plan("v1", join=True, github_owner="me", narrator="Alex")

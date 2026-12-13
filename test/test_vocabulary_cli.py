import yaml
from click.testing import CliRunner

from artmind.cli import cli

from _vocabulary_cli import run, seed, voc_home  # noqa: F401

MARA = {"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "pending", "aliases": ["Mara"],
        "documents": 3, "source": "proposal"}
TOBIN = {"id": "v-b", "name": "Tobin Vale", "class": "PERSON", "status": "accepted", "documents": 2,
         "source": "proposal"}


def test_list_filters_and_carries_the_listing_keys(voc_home):
    seed(voc_home, MARA, TOBIN)
    out = run("list", "--domain", "journal", "--status", "pending")
    assert out["command"] == "vocabulary list" and out["rows_total"] == 1 and out["truncated"] is False
    assert [r["id"] for r in out["rows"]] == ["v-a"]
    assert run("list", "--domain", "journal", "--limit", "1")["truncated"] is True


def test_show_returns_one_entry_or_names_the_missing_id(voc_home):
    seed(voc_home, MARA)
    assert run("show", "v-a", "--domain", "journal")["entry"]["name"] == "Mara Quill"
    r = run("show", "v-zz", "--domain", "journal", code=1)
    assert "no entry v-zz" in r.output


def test_review_commands_write_the_file(voc_home):
    f = seed(voc_home, MARA, TOBIN)
    run("accept", "v-a", "--domain", "journal", "--alias", "MQ", "--narrator")
    run("rename", "v-b", "--domain", "journal", "--name", "Tobin R. Vale")
    run("merge", "v-a", "v-b", "--domain", "journal")
    entries = yaml.safe_load(f.read_text())["entries"]
    assert len(entries) == 1 and entries[0]["narrator"] is True and entries[0]["merged_ids"] == ["v-b"]
    run("split", "v-a", "--domain", "journal", "--alias", "MQ", "--name", "Max Quill")
    run("reject", yaml.safe_load(f.read_text())["entries"][1]["id"], "--domain", "journal")
    assert yaml.safe_load(f.read_text())["entries"][1]["status"] == "rejected"


def test_a_bad_file_is_a_clean_error(voc_home):
    (voc_home / "vocabulary").mkdir()
    (voc_home / "vocabulary" / "journal.yaml").write_text("format: 9\n")
    r = run("list", "--domain", "journal", code=1)
    assert "format 1" in r.output


def test_narrator_handover_is_named_and_counted(voc_home):
    f = seed(voc_home, dict(MARA, narrator=True, status="accepted"), TOBIN)
    args = ("accept", "v-b", "--domain", "journal", "--narrator")
    dry = run(*args, "--dryRun")
    assert dry["decision"].endswith("(narrator; was v-a Mara Quill)")
    assert [c["count"] for c in dry["effect"]["changes"]] == [1, 1]
    assert dry["effect"]["changes"][1]["sample"] == ["v-a Mara Quill no longer the narrator"]
    real = run(*args)
    assert real["effect"] == dry["effect"]
    assert [bool(e.get("narrator")) for e in yaml.safe_load(f.read_text())["entries"]] == [False, True]


def test_an_unknown_domain_is_warned(voc_home):
    out = run("list", "--domain", "nosuch")
    assert any("nosuch" in w for w in out["warnings"])
    r = CliRunner().invoke(cli, ["vocabulary", "list", "--domain", "nosuch", "--compact"])
    assert "artmind: unknown domain 'nosuch'" in r.stderr
    assert run("list", "--domain", "journal")["warnings"] == []


def test_propose_refuses_a_schema_with_no_name_classes(voc_home):
    (voc_home / "schemas" / "journal_schema.yaml").write_text(
        "domain: journal\nentity_types:\n  EMOTION: {identity: category}\n")
    r = run("propose", "--domain", "journal", code=1)
    assert "no class with identity name" in r.output


def test_propose_with_no_documents_says_so(voc_home):
    out = run("propose", "--domain", "journal", "--dryRun")
    assert out["documents"] == 0 and out["effect"]["llm"]["calls"] == 0
    assert any("no documents" in w for w in out["warnings"])


def test_propose_without_a_schema_is_refused(voc_home):
    r = run("propose", "--domain", "nowhere", "--dryRun", code=1)
    assert "no schema" in r.output


def test_list_carries_the_domain_summary_whatever_the_filter(voc_home):
    seed(voc_home, MARA, TOBIN)
    out = run("list", "--domain", "journal", "--status", "pending", "--limit", "1")
    s = out["summary"]
    assert (s["domain"], s["accepted"], s["pending"], s["empty"]) == ("journal", 1, 1, False)
    assert s["documents"] == 0

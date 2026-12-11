import yaml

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

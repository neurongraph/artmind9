"""`artmind vault carry-over --from V1` (plan 2026-12-13 P9 rollout, Task 2). Invented names only."""
import pytest
import yaml

from artmind.vocabulary import model
from _carry_over_fixture import run, snapshot, vaults, write  # noqa: F401


def test_documents_are_copied_with_paths_and_the_excluded_roots_are_not(vaults):
    v1, v2 = vaults
    out = run("--from", str(v1))
    assert (v2 / "Notes" / "a.md").read_text() == "note a"
    assert (v2 / "Notes" / "sub" / "b.md").read_text() == "note b"
    assert (v2 / "benchmarking" / "plan_labels.yaml").is_file() and (v2 / "_Topics" / "t.md").is_file()
    assert not (v2 / ".obsidian").exists() and not (v2 / ".git").exists() and not (v2 / ".claude").exists()
    assert out["documents"]["to_copy"] == 4


def test_an_existing_target_file_is_kept_and_a_difference_is_reported(vaults):
    v1, v2 = vaults
    write(v2 / "Notes" / "a.md", "different")
    write(v2 / "Notes" / "sub" / "b.md", "note b")  # identical: no conflict
    out = run("--from", str(v1))
    assert (v2 / "Notes" / "a.md").read_text() == "different"
    assert out["documents"]["conflicts"] == ["Notes/a.md"] and out["documents"]["identical"] == 1
    assert any("left alone" in w for w in out["warnings"])


def test_config_is_copied_and_the_manifest_merges_mappings_but_keeps_the_vault_id(vaults):
    v1, v2 = vaults
    run("--from", str(v1))
    assert (v2 / ".artmind/domains/views/v/view.yaml").is_file()
    assert (v2 / ".artmind/domains/plan/journal.yaml").is_file()
    assert (v2 / ".artmind/reviews/r.md").read_text() == "review"
    merged = yaml.safe_load((v2 / ".artmind/vault.yaml").read_text())
    assert merged["vault_id"] == "new-id"
    assert merged["ingest"]["mappings"] == [{"path": "Notes", "domain": "journal"}]


def test_only_artefacts_a_person_made_cross(vaults):
    v1, v2 = vaults
    run("--from", str(v1))
    assert not (v2 / ".artmind/logs").exists()
    assert not (v2 / ".artmind/data/kg").exists()
    assert not (v2 / ".artmind/same_as.yaml").exists()
    assert (v2 / ".artmind/data/structured/journal/t.parquet").read_text() == "pq"
    assert (v2 / ".artmind/data/structured_text/journal/t.csv").read_text() == "a,b"


def test_schemas_packaged_replaces_and_vault_only_is_copied_and_validated(vaults):
    import paths
    v1, v2 = vaults
    out = run("--from", str(v1))
    schemas = v2 / ".artmind/domains/schemas"
    assert out["schemas"]["packaged"] == ["personal_journal_schema.yaml"]
    assert (schemas / "personal_journal_schema.yaml").read_bytes() == (paths.PACKAGE_SCHEMAS_DIR / "personal_journal_schema.yaml").read_bytes()
    assert (schemas / "broken_schema.yaml").is_file()          # copied, then reported
    failing = {f["schema"]: f for f in out["schemas"]["failing"]}
    assert "broken_schema.yaml" in failing and failing["broken_schema.yaml"]["issues"] >= 1
    assert failing["broken_schema.yaml"]["first"]
    assert out["schemas"]["failed"] is True
    assert any("schema-port-guide.md" in w for w in out["warnings"])
    # the other steps still ran
    assert (v2 / "Notes" / "a.md").is_file() and out["successor"]["written"] is True
    assert out["schemas"]["meta"].startswith("kept")


def test_meta_is_copied_only_when_the_target_has_none(vaults):
    v1, v2 = vaults
    write(v1 / ".artmind/domains/meta.yaml", "from: v1\n")
    run("--from", str(v1))
    assert (v2 / ".artmind/domains/meta.yaml").read_text() == "{}\n"


def test_vocabulary_entries_are_accepted_carry_over_with_aliases_and_dropped_groups_are_counted(vaults):
    v1, v2 = vaults
    out = run("--from", str(v1))
    voc = out["vocabulary"]
    assert voc["groups_read"] == 6 and voc["groups_carried"] == 2
    assert voc["entries_created"] == 2 and voc["entries_merged"] == 0
    assert voc["dropped"] == {"identity_occasion": 1, "mixed_class_or_domain": 1,
                              "class_not_declared": 2}
    # WIDGET is not declared in the schema; the `nodomain` group has no schema at all
    assert voc["carried_modes"] == {"merge": 1, "link": 1}
    assert "rejected same-as pairs" in voc["rejections"]
    vocab = model.load("journal")
    by_name = {e.name: e for e in vocab.entries}
    asha = by_name["Asha Bose"]
    assert asha.status == "accepted" and asha.source == "carry-over" and asha.entity_class == "PERSON"
    assert asha.aliases == ["AB"] and asha.documents == 0
    assert by_name["Dev Rao"].aliases == ["d rao"]  # "d rao" is not staged: the key's lower case is used
    assert voc["names_from_key"] == 1  # only "d rao" is not staged; DEV RAO folds onto the staged key


def test_a_group_joins_an_existing_entry_and_keeps_its_status(vaults):
    v1, v2 = vaults
    vocab = model.Vocabulary("journal", [])
    vocab.entries.append(model.Entry(id=vocab.new_id("PERSON", "AB"), name="AB", entity_class="PERSON",
                                     status="pending", aliases=["Asha B"]))
    model.save(vocab)
    out = run("--from", str(v1))
    assert out["vocabulary"]["entries_merged"] == 1 and out["vocabulary"]["entries_created"] == 1
    entries = {e.name: e for e in model.load("journal").entries}
    assert "Asha Bose" not in entries
    assert entries["AB"].status == "pending" and entries["AB"].aliases == ["Asha B", "Asha Bose"]


def test_an_alias_conflict_is_a_warning_not_a_failure(vaults):
    v1, v2 = vaults
    vocab = model.Vocabulary("journal", [])
    vocab.entries.append(model.Entry(id="v-other", name="AB", entity_class="PERSON", status="accepted"))
    vocab.entries.append(model.Entry(id="v-asha", name="Asha Bose", entity_class="PERSON", status="accepted"))
    model.save(vocab)
    out = run("--from", str(v1))
    assert any(w.startswith("vocabulary: journal:") and "alias" in w for w in out["warnings"])


def test_the_successor_is_written_into_v1_and_v1_stays_version_1(vaults):
    v1, v2 = vaults
    out = run("--from", str(v1))
    record = yaml.safe_load((v1 / ".artmind/data_model.yaml").read_text())
    assert record == {"version": 1, "successor": str(v2.resolve())}
    assert out["successor"]["written"] is True


def test_a_different_successor_is_not_overwritten(vaults):
    v1, v2 = vaults
    write(v1 / ".artmind/data_model.yaml", "version: 1\nsuccessor: /somewhere/else\n")
    out = run("--from", str(v1))
    assert yaml.safe_load((v1 / ".artmind/data_model.yaml").read_text())["successor"] == "/somewhere/else"
    assert out["successor"]["written"] is False and "different successor" in out["successor"]["refused"]
    assert any(w.startswith("successor:") for w in out["warnings"])
    assert (v2 / "Notes" / "a.md").is_file()  # other steps ran


def test_a_v1_vault_not_at_version_1_gets_no_successor(vaults):
    v1, v2 = vaults
    write(v1 / ".artmind/data_model.yaml", "version: 2\n")
    out = run("--from", str(v1))
    assert out["successor"]["written"] is False and "not 1" in out["successor"]["refused"]
    assert yaml.safe_load((v1 / ".artmind/data_model.yaml").read_text()) == {"version": 2}


def test_the_same_successor_again_is_not_a_second_write(vaults):
    v1, v2 = vaults
    write(v1 / ".artmind/data_model.yaml", f"version: 1\nsuccessor: {v2.resolve()}\n")
    out = run("--from", str(v1))
    assert out["successor"].get("already") is True and out["successor"]["written"] is False
    assert not any(w.startswith("successor:") for w in out["warnings"])


def test_refuses_the_same_vault(vaults):
    v1, v2 = vaults
    r = run("--from", str(v2), expect=1)
    assert "this vault" in r.output


def test_refuses_a_source_that_is_not_a_vault(vaults, tmp_path):
    (tmp_path / "plain").mkdir()
    r = run("--from", str(tmp_path / "plain"), expect=1)
    assert "not an artmind vault" in r.output


def test_an_empty_registry_is_still_fresh(vaults):
    """`vault new` runs setup and a sync bookmark, which create an empty registry."""
    import sqlite3

    v1, v2 = vaults
    db = v2 / ".artmind/data/document_registry.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE documents (id INTEGER)")
    con.execute("CREATE TABLE ingestion_jobs (id INTEGER)")
    con.commit()
    con.close()
    run("--from", str(v1), "--dryRun", expect=0)

    con = sqlite3.connect(db)
    con.execute("INSERT INTO documents VALUES (1)")
    con.commit()
    con.close()
    r = run("--from", str(v1), "--dryRun", expect=1)
    assert "not a fresh vault" in r.output


@pytest.mark.parametrize("marker", [".artmind/data/document_registry.db", ".artmind/data/kg/journal/d/document.json",
                                    ".artmind/same_as.yaml", ".artmind/data/curation/x/1.json"])
def test_refuses_a_target_that_is_not_fresh(vaults, marker):
    v1, v2 = vaults
    if marker.endswith(".db"):
        import sqlite3

        (v2 / marker).parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(v2 / marker)
        con.execute("CREATE TABLE ingestion_jobs (id INTEGER)")
        con.execute("INSERT INTO ingestion_jobs VALUES (1)")
        con.commit()
        con.close()
    else:
        write(v2 / marker, "x")
    r = run("--from", str(v1), expect=1)
    assert "not a fresh vault" in r.output
    assert not (v2 / "Notes").exists()


# ── the narrator of a first-person domain ────────────────────────────────────

NARRATING = "domain: journal\nnarrator: {entity_class: PERSON}\nentity_types:\n  PERSON: {identity: name, description: A person.}\n"


def _narrating(v1, v2, name="Asha Bose"):
    write(v1 / ".artmind" / "domains" / "schemas" / "journal_schema.yaml", NARRATING)
    write(v1 / ".artmind" / "domains" / "plan" / "journal.yaml",
          yaml.safe_dump({"narrator": {"entity_class": "PERSON", "name": name}}))


def test_the_narrator_is_marked_from_the_v1_plan_config(vaults):
    v1, v2 = vaults
    _narrating(v1, v2, "AB")  # an alias of the carried entry
    out = run("--from", str(v1))
    assert out["vocabulary"]["narrator"]["journal"] == f"set: {model.load('journal').narrator().id} Asha Bose"
    assert model.load("journal").narrator().name == "Asha Bose"
    assert not any(w.startswith("vocabulary: journal:") and "narrator" in w for w in out["warnings"])


def test_a_missing_or_ambiguous_narrator_warns_with_the_command(vaults):
    v1, v2 = vaults
    _narrating(v1, v2, "Nobody Known")
    out = run("--from", str(v1))
    assert out["vocabulary"]["narrator"]["journal"] == "missing"
    assert any("artmind vocabulary narrator --domain journal" in w for w in out["warnings"])
    assert model.load("journal").narrator() is None


def test_the_narrator_dry_run_writes_nothing(vaults):
    v1, v2 = vaults
    _narrating(v1, v2, "AB")
    before = snapshot(v2)
    out = run("--from", str(v1), "--dryRun")
    assert out["vocabulary"]["narrator"]["journal"].startswith("set:")
    assert snapshot(v2) == before

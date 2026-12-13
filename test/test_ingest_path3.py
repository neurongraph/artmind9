"""Path 3: a binary whose prepared text is written into the vault as a note (spec 2026-12-05
§13). Converter, graph, provider and extraction stubbed; invented files and text only."""
import json

import pytest
import yaml
from click.testing import CliRunner

import artmind.ingest as ing
import paths
from artmind.cli import cli
from artmind.preprocess import note_output as no
from conftest import _fake_docling, stage_as_extracted
from test_ingest_preprocess import SCHEMA, TRANSCRIPT, _setup, graph, llm  # noqa: F401

FOLDER = "Journal/Voice"
SRC = f"{FOLDER}/2026-12-03.m4a"
NOTE = f"{FOLDER}/2026-12-03.md"
CAND = "_Inbox/2026-12-03 (regenerated).md"
PREPARED = TRANSCRIPT.replace("Marlo", "Marlowe").replace("went", "walked")


def _bind(binding):
    (paths.DOMAIN_SCHEMAS_DIR / "journal_schema.yaml").write_text(
        yaml.safe_dump(dict(SCHEMA, preprocess={"audio": binding})), encoding="utf-8")


@pytest.fixture
def vault3(tmp_path, monkeypatch, graph, llm):  # noqa: F811
    vault, _ = _setup(tmp_path, monkeypatch, bound=True)
    _bind({"recipe": "voice-note", "output": "note"})
    source = vault / SRC
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fake audio v1")
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT] * 5))
    return vault, source


def _ingest(source, **kw):
    return ing.ingest_file(source, "img", "journal", chunk_size=6000, **kw)


def _note(vault):
    meta, _, body = no.split_note((vault / NOTE).read_text())
    return meta, body


def test_first_ingest_writes_and_ingests_the_note(vault3, llm):  # noqa: F811
    vault, source = vault3
    r = _ingest(source)
    assert r["status"] == "ok" and r["output"] == "note" and r["note"] == NOTE and r["note_action"] == "written"
    assert r["registered_path"] == str(vault / NOTE) and r["filename"] == "2026-12-03.m4a"
    assert r["binary"] == SRC and r["preprocess"]["recipe"] == "voice-note"
    meta, body = _note(vault)
    assert body == f"![[2026-12-03.m4a]]\n\n{PREPARED.strip()}\n"
    assert meta[no.SOURCE_KEY] == SRC and meta[no.RECIPE_KEY] == "voice-note@1"
    assert meta["_artmind_id"] == r["artmind_id"] and meta["_domain"] == "journal"
    key = ing.plan_binary(source, "journal").registered_path.stem
    chunks = ing._chunks_dir(key)
    assert (chunks / "raw.md").read_text() == TRANSCRIPT
    sidecar = json.loads((chunks / "conversion.json").read_text())
    assert sidecar["output"] == "note" and sidecar["note"] == NOTE and sidecar["note_action"] == "written"
    assert sidecar["domain"] == "journal" and sidecar["preprocess"]["recipe"] == "voice-note"
    assert not ing._markdown_path(key).exists()  # no document for the binary itself


def test_unchanged_binary_is_a_no_op_and_not_pending(vault3, llm, monkeypatch):  # noqa: F811
    vault, source = vault3
    _ingest(source)
    assert ing.plan_binary(source, "journal").unchanged is True
    calls = len(llm)
    monkeypatch.setattr(ing, "_convert_binary_via_docling", lambda *a, **k: pytest.fail("converted again"))
    r = _ingest(source)
    assert r["tier"] == "no_op" and r["note_action"] == "unchanged" and len(llm) == calls


def test_changed_binary_regenerates_an_unedited_note(vault3, monkeypatch):
    vault, source = vault3
    r1 = _ingest(source)
    source.write_bytes(b"fake audio v2")
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT + "\n[00:02:00] Teodor left.\n"]))
    r2 = _ingest(source)
    assert r2["note_action"] == "regenerated" and r2["artmind_id"] == r1["artmind_id"]
    meta, body = _note(vault)
    assert body.rstrip().endswith("Teodor left.") and meta["_artmind_id"] == r1["artmind_id"]


def test_changed_binary_and_edited_note_writes_a_candidate(vault3, monkeypatch):
    vault, source = vault3
    _ingest(source)
    note = vault / NOTE
    note.write_text(note.read_text() + "\nMy own afterthought.\n")
    edited = note.read_text()
    source.write_bytes(b"fake audio v2")
    monkeypatch.setattr(ing, "_convert_binary_via_docling", _fake_docling([TRANSCRIPT + "\n[00:02:00] Teodor left.\n"]))
    r = _ingest(source)
    assert r["note_action"] == "candidate" and r["candidate"] == CAND and r["tier"] == "no_op"
    assert no.split_note(note.read_text())[2] == no.split_note(edited)[2]  # body untouched
    assert _note(vault)[0][no.REGENERATED_KEY] == "[[_Inbox/2026-12-03 (regenerated)]]"
    cmeta, _, cbody = no.split_note((vault / CAND).read_text())
    assert cmeta[no.REGENERATED_FOR_KEY] == f"[[{NOTE[:-3]}]]" and "Teodor left." in cbody

    # the candidate is never ingested, even when named
    refused = _ingest(vault / CAND)
    assert refused["status"] == "skipped" and "never ingested" in refused["error"]
    # once the user merged and deleted it, the next ingest of the note drops the pointer
    (vault / CAND).unlink()
    _ingest(note)
    assert no.REGENERATED_KEY not in _note(vault)[0]


def test_a_foreign_file_at_the_target_gets_a_numbered_note(vault3, llm):  # noqa: F811
    vault, source = vault3
    (vault / NOTE).write_text("My own entry for the day.\n")
    r = _ingest(source)
    numbered = f"{FOLDER}/2026-12-03~1.md"
    assert r["note"] == numbered and r["note_action"] == "written" and r["numbered_from"] == NOTE
    assert (vault / NOTE).read_text() == "My own entry for the day.\n"
    assert (vault / numbered).exists()
    again = _ingest(source)  # the same recording again finds its note, no ~2
    assert again["note"] == numbered and not (vault / f"{FOLDER}/2026-12-03~2.md").exists()


def test_to_template_names_the_note(vault3):
    vault, source = vault3
    (vault / NOTE).write_text("My own entry for the day.\n")
    _bind({"recipe": "voice-note", "output": "note", "to": "{dir}/{stem} voice.md"})
    r = _ingest(source)
    assert r["note"] == f"{FOLDER}/2026-12-03 voice.md" and r["note_action"] == "written"
    assert (vault / NOTE).read_text() == "My own entry for the day.\n"


def test_a_source_outside_the_vault_is_refused(tmp_path, monkeypatch, graph, llm):  # noqa: F811
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    _bind({"recipe": "voice-note", "output": "note"})
    monkeypatch.setattr(ing, "_convert_binary_via_docling", lambda *a, **k: pytest.fail("converted"))
    r = _ingest(source)
    assert r["status"] == "skipped" and "mapped folder of the vault" in r["error"]


def test_a_broken_recipe_writes_no_note(vault3):
    vault, source = vault3
    import shutil

    shutil.rmtree(paths.DOMAIN_PREPROCESS_DIR / "voice-note")
    r = _ingest(source)
    assert r["status"] == "failed" and "not written as a note" in r["error"]
    assert not (vault / NOTE).exists()


def test_path2_binding_is_planned_as_before(tmp_path, monkeypatch, graph, llm):  # noqa: F811
    _, source = _setup(tmp_path, monkeypatch, bound=True)
    assert ing.plan_binary(source, "journal").note_record is None


def test_ingest_preprocess_regenerates_after_an_approved_correction(vault3, monkeypatch):
    vault, source = vault3
    _ingest(source)
    extracted = []
    monkeypatch.setattr(ing, "ingest_to_kg", lambda result, domain, *a, **k: extracted.append(result) or True)
    monkeypatch.setattr(ing, "rebuild_projection", lambda domain=None, keys=None: {})
    from artmind import domain_config

    domain_config.write_name_correction("journal", "Jonn", "John", "PERSON")
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", "--compact"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert [p["note"] for p in out["prepared"]] == [NOTE]
    assert "John and Marlowe" in _note(vault)[1] and len(extracted) == 1

    # edited after that: a further correction lands as a candidate
    note = vault / NOTE
    note.write_text(note.read_text() + "\nedit\n")
    domain_config.write_name_correction("journal", "Teodor", "Theodore", "PERSON")
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", "--compact"])
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["candidates"] == [{"path": SRC, "note": NOTE, "candidate": CAND}]
    assert "Theodore" in (vault / CAND).read_text() and "Theodore" not in note.read_text()


def test_switching_a_document_binding_to_note_retires_the_document(vault3, monkeypatch):
    vault, source = vault3
    _bind("voice-note")  # path 2 first
    r1 = _ingest(source)
    assert r1.get("output") is None and r1["status"] == "ok"
    stage_as_extracted(ing.KG_DIR, r1, domain="journal")
    retired = []
    import artmind.lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "retire_document", lambda doc_id, domain=None, **k: retired.append((doc_id, domain)))
    monkeypatch.setattr(ing, "ingest_to_kg", lambda *a, **k: True)
    monkeypatch.setattr(ing, "rebuild_projection", lambda domain=None, keys=None: {})
    _bind({"recipe": "voice-note", "output": "note"})
    dry = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", "--dryRun", "--compact"])
    row = json.loads(dry.stdout.strip().splitlines()[-1])["documents"][0]
    assert row["switch"] == "document -> note" and row["reason"] is None
    r = CliRunner().invoke(cli, ["ingest", "preprocess", "--domain", "journal", "--compact"])
    assert r.exit_code == 0, r.output
    assert retired == [(r1["artmind_id"], "journal")]
    assert (vault / NOTE).is_file() and not ing.plan_binary(source, "journal").registered_path.exists()


def test_plan_marks_note_output(vault3):
    vault, source = vault3
    from artmind import ingest_plan

    p = ingest_plan.plan_file(source, domain="journal", set_domain=None, fork=False, adopt=False,
                              reextract=False, chunk_size=6000, root=None)
    assert p["output"] == "note" and p["preprocess_calls"] == 1
    _ingest(source)
    p = ingest_plan.plan_file(source, domain="journal", set_domain=None, fork=False, adopt=False,
                              reextract=False, chunk_size=6000, root=None)
    assert p["tier"] == "unchanged"


@pytest.mark.parametrize("value, needle", [
    ({"recipe": "r", "output": "elsewhere"}, "must be document or note"),
    ({"recipe": "r", "to": "x.md"}, "only with `output: note`"),
    ({"recipe": "r", "output": "note", "to": "x.txt"}, "ending in .md"),
    ({"recipe": "r", "output": "note", "to": "../x.md"}, "no `..`"),
    ({"output": "note"}, "`recipe` must be"),
    ({"recipe": "r", "where": 1}, "unknown key"),
])
def test_malformed_note_bindings_are_schema_errors(value, needle):
    from artmind import schema_validate as sv

    errors = sv.validate_schema({"name": "j", "preprocess": {"audio": value}}, {}, "j")
    assert any(needle in e for e in errors), errors


def test_note_target_in_inbox_warns(vault3):
    from artmind import schema_validate as sv

    _bind({"recipe": "voice-note", "output": "note", "to": "_Inbox/{stem}.md"})
    rep = sv.preprocess_binding_report("journal")
    assert any("never ingested" in w for w in rep["warnings"])


def test_note_target_in_unmapped_folder_warns(vault3, monkeypatch):
    from artmind import schema_validate as sv

    vault, _ = vault3
    (vault / ".artmind").mkdir(exist_ok=True)
    (vault / ".artmind" / "vault.yaml").write_text(
        yaml.safe_dump({"ingest": {"mappings": [{"path": "Journal/**", "domain": "journal"}]}}))
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    _bind({"recipe": "voice-note", "output": "note", "to": "Elsewhere/{stem}.md"})
    assert any("no vault.yaml mapping" in w for w in sv.preprocess_binding_report("journal")["warnings"])
    _bind({"recipe": "voice-note", "output": "note", "to": "Journal/Notes/{stem}.md"})
    assert not sv.preprocess_binding_report("journal")["warnings"]

import json

import pytest

import paths
from artmind.document_identity import document_key
from artmind.llm_providers import TruncatedText
from artmind.vocabulary import sources
from artmind.vocabulary.model import VocabularyError
from artmind.vocabulary.propose import Document


@pytest.fixture
def kg(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "KG_DIR", tmp_path / "kg")
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return tmp_path / "kg"


def stage(kg, domain, folder, *texts):
    d = kg / domain / folder
    d.mkdir(parents=True)
    (d / "chunks.json").write_text(json.dumps([{"id": f"{folder}_{i}", "text": t} for i, t in enumerate(texts)]))


def make_vault(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("ingest:\n  mappings:\n    - {path: 'Journal/**', domain: journal}\n")
    (vault / "Journal").mkdir()
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    return vault


def test_documents_come_from_staging(kg):
    stage(kg, "journal", "note-a~0123456789ab", "Mara Quill.", "Tobin Vale.")
    stage(kg, "journal", "note-b", "Ines Ward.")
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem) for d in docs] == [("note-a~0123456789ab", "note-a"), ("note-b", "note-b")]
    assert docs[0].text == "Mara Quill.\n\nTobin Vale."
    assert info == {"staged": 2, "vault": 0, "unconverted": 0, "unreadable": 0}
    docs, _ = sources.documents("journal", match="note-b*")
    assert [d.id for d in docs] == ["note-b"]


def test_documents_fall_back_to_mapped_vault_notes(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "a.md").write_text("---\ntitle: x\n---\nMara Quill came.\n")
    (vault / "Journal" / "scan.pdf").write_bytes(b"%PDF")
    (vault / "Journal" / "notes.bak").write_bytes(b"x")
    (vault / "Journal" / "_Topics").mkdir()
    (vault / "Journal" / "_Topics" / "page.md").write_text("Generated.")
    (vault / "Other.md").write_text("Not mapped.")
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem, d.text.strip()) for d in docs] == [("Journal/a.md", "a", "Mara Quill came.")]
    assert info == {"staged": 0, "vault": 1, "unconverted": 1, "unreadable": 0}


def test_vault_walk_matches_ingest(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "a.md").write_text("Mara Quill.")
    (vault / "Journal" / ".hidden").mkdir()
    (vault / "Journal" / ".hidden" / "b.md").write_text("Tobin Vale.")
    (vault / "Journal" / "_Inbox").mkdir()
    (vault / "Journal" / "_Inbox" / "c.md").write_text("Ines Ward.")
    (vault / "Journal" / "d.zip").write_bytes(b"x")
    docs, info = sources.documents("journal")
    assert [d.id for d in docs] == ["Journal/a.md"] and info["unconverted"] == 0


def test_mixed_staged_and_unstaged_notes(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "a.md").write_text("Raw a.")
    (vault / "Journal" / "b.md").write_text("Raw b.")
    stage(kg, "journal", document_key("Journal/a.md"), "Staged a.")
    stage(kg, "journal", "orphan~0123456789ab", "Staged orphan.")
    docs, info = sources.documents("journal")
    assert sorted(d.text for d in docs) == ["Raw b.", "Staged a.", "Staged orphan."]
    assert info == {"staged": 2, "vault": 1, "unconverted": 0, "unreadable": 0}


def test_staged_folder_found_by_document_json_source_path(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "a.md").write_text("Raw a.")
    stage(kg, "journal", "a", "Staged a.")
    (kg / "journal" / "a" / "document.json").write_text(json.dumps({"source_path": "Journal/a.md"}))
    docs, info = sources.documents("journal")
    assert [d.text for d in docs] == ["Staged a."] and info["vault"] == 0


def test_table_folders_corrupt_chunks_and_empty_documents_are_skipped(kg):
    stage(kg, "journal", "tbl", "Row text.")
    (kg / "journal" / "tbl" / "document.json").write_text(json.dumps({"source_kind": "table"}))
    stage(kg, "journal", "bad")
    (kg / "journal" / "bad" / "chunks.json").write_text("{not json")
    stage(kg, "journal", "empty", "  ", "")
    stage(kg, "journal", "ok", "Mara Quill.")
    docs, info = sources.documents("journal")
    assert [d.id for d in docs] == ["ok"] and info["unreadable"] == 1


def test_stem_strips_only_a_trailing_key(kg):
    stage(kg, "journal", "a~b~0123456789ab", "x y.")
    stage(kg, "journal", "c~notakey", "x y.")
    docs, _ = sources.documents("journal")
    assert {d.id: d.stem for d in docs} == {"a~b~0123456789ab": "a~b", "c~notakey": "c~notakey"}


def test_windows_pack_small_documents_and_split_long_ones():
    docs = [Document("a", "a", "x" * 100), Document("b", "b", "y" * 100),
            Document("c", "c", ("z" * 300 + "\n\n") * 2)]
    ws = sources.windows(docs, size=400)
    assert [w.doc_ids for w in ws] == [["a", "b"], ["c"], ["c"]]
    assert all(len(w.body) <= 400 for w in ws)


def test_windows_normalise_line_ends_and_cut_at_spaces():
    ws = sources.windows([Document("a", "a", "one\r\ntwo")], size=100)
    assert ws[0].body == "one\ntwo"
    ws = sources.windows([Document("a", "a", "aaaa bbbb Mara Quill cccc")], size=17)
    assert all(len(w.body) <= 17 for w in ws)
    assert any("Mara Quill" in w.body for w in ws)
    assert "".join(w.body.replace(" ", "").replace("\n", "") for w in ws) == "aaaabbbbMaraQuillcccc"


def test_windows_skip_empty_documents():
    assert sources.windows([Document("a", "a", "  \n")], size=100) == []


def test_window_chars_reads_and_checks_the_variable(monkeypatch):
    monkeypatch.delenv("ARTMIND_VOCAB_WINDOW_CHARS", raising=False)
    assert sources.window_chars() == sources.WINDOW_CHARS
    monkeypatch.setenv("ARTMIND_VOCAB_WINDOW_CHARS", "nope")
    with pytest.raises(VocabularyError, match="ARTMIND_VOCAB_WINDOW_CHARS"):
        sources.window_chars()


def test_prompt_lists_classes_and_never_the_file_names():
    w = sources.windows([Document("Journal/secret-file.md", "secret-file", "Mara Quill.")], size=8000)[0]
    schema = {"entity_types": {"PERSON": {"identity": "name", "description": "A person."}}}
    p = sources.prompt("journal", schema, ["PERSON"], w)
    assert "PERSON: A person." in p and "Mara Quill." in p and "secret-file" not in p
    assert "Journal/" not in p and '"things"' in p


def test_ask_caches_by_model_and_prompt(kg, monkeypatch):
    calls = []
    monkeypatch.setattr(sources, "_call", lambda model, text: calls.append(text) or '{"things": []}')
    assert sources.ask("m", "prompt one") == {"things": []}
    assert sources.ask("m", "prompt one") == {"things": []}
    assert sources.ask("m2", "prompt one") == {"things": []}
    assert len(calls) == 2
    assert sources.is_cached("m", "prompt one") and not sources.is_cached("m", "other")


def test_ask_does_not_cache_failures(kg, monkeypatch):
    answers = iter([TruncatedText('{"things": []}'), "not json", '["x"]', '{"other": 1}', '{"things": []}'])
    monkeypatch.setattr(sources, "_call", lambda model, text: next(answers))
    for _ in range(4):
        assert sources.ask("m", "p") == {}
        assert not sources.is_cached("m", "p")
    assert sources.ask("m", "p") == {"things": []} and sources.is_cached("m", "p")


def test_ask_treats_a_bad_cache_file_as_a_miss(kg, monkeypatch):
    monkeypatch.setattr(sources, "_call", lambda model, text: '{"things": []}')
    f = sources._cache_file("m", "p")
    f.parent.mkdir(parents=True)
    f.write_text("{broken")
    assert not sources.is_cached("m", "p")
    assert sources.ask("m", "p") == {"things": []}
    assert json.loads(f.read_text()) == {"things": []}
    assert [p.name for p in f.parent.iterdir()] == [f.name]


def test_bare_stem_folder_and_absolute_source_path_claim_their_note(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "old.md").write_text("Raw old.")
    (vault / "Journal" / "abs.md").write_text("Raw abs.")
    (vault / "Journal" / "other.md").write_text("Raw other.")
    stage(kg, "journal", "old", "Staged old.")
    stage(kg, "journal", "abs~0123456789ab", "Staged abs.")
    (kg / "journal" / "abs~0123456789ab" / "document.json").write_text(
        json.dumps({"source_path": str((vault / "Journal" / "abs.md").resolve())}))
    stage(kg, "journal", "other", "Staged elsewhere.")
    (kg / "journal" / "other" / "document.json").write_text(json.dumps({"source_path": "Elsewhere/other.md"}))
    docs, info = sources.documents("journal")
    assert sorted(d.text for d in docs) == ["Raw other.", "Staged abs.", "Staged elsewhere.", "Staged old."]
    assert info["staged"] == 3 and info["vault"] == 1


def test_match_uses_the_vault_path_for_claimed_folders(kg, tmp_path, monkeypatch):
    vault = make_vault(tmp_path, monkeypatch)
    (vault / "Journal" / "new.md").write_text("Raw new.")
    stage(kg, "journal", document_key("Journal/new.md"), "Staged new.")
    stage(kg, "journal", "orphan", "Staged orphan.")
    docs, info = sources.documents("journal", match="Journal/*")
    assert [(d.id, d.text) for d in docs] == [("Journal/new.md", "Staged new.")]
    assert info["staged"] == 1
    docs, _ = sources.documents("journal", match="orphan")
    assert [d.id for d in docs] == ["orphan"]

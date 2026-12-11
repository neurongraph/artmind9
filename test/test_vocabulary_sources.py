import json

import pytest

import paths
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


def test_documents_come_from_staging(kg):
    stage(kg, "journal", "note-a~0123456789ab", "Mara Quill.", "Tobin Vale.")
    stage(kg, "journal", "note-b", "Ines Ward.")
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem) for d in docs] == [("note-a~0123456789ab", "note-a"), ("note-b", "note-b")]
    assert docs[0].text == "Mara Quill.\n\nTobin Vale." and info == {"source": "staging", "unconverted": 0}
    docs, _ = sources.documents("journal", match="note-b*")
    assert [d.id for d in docs] == ["note-b"]


def test_documents_fall_back_to_mapped_vault_notes(kg, tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("ingest:\n  mappings:\n    - {path: 'Journal/**', domain: journal}\n")
    (vault / "Journal").mkdir()
    (vault / "Journal" / "a.md").write_text("---\ntitle: x\n---\nMara Quill came.\n")
    (vault / "Journal" / "scan.pdf").write_bytes(b"%PDF")
    (vault / "Journal" / "notes.bak").write_bytes(b"x")
    (vault / "Journal" / "_Topics").mkdir()
    (vault / "Journal" / "_Topics" / "page.md").write_text("Generated.")
    (vault / "Other.md").write_text("Not mapped.")
    monkeypatch.setattr(paths, "ARTMIND_VAULT_DIR", vault)
    docs, info = sources.documents("journal")
    assert [(d.id, d.stem, d.text.strip()) for d in docs] == [("Journal/a.md", "a", "Mara Quill came.")]
    assert info == {"source": "vault", "unconverted": 1}


def test_windows_pack_small_documents_and_split_long_ones():
    docs = [Document("a", "a", "x" * 100), Document("b", "b", "y" * 100),
            Document("c", "c", ("z" * 300 + "\n\n") * 2)]
    ws = sources.windows(docs, size=400)
    assert [w.doc_ids for w in ws] == [["a", "b"], ["c"], ["c"]]
    assert all(len(w.body) <= 400 for w in ws)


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

"""`vocabulary.status`: the "documents but no vocabulary" fact. Invented names only."""
import json

import yaml

from artmind.vocabulary import status

from _vocabulary_cli import seed, voc_home  # noqa: F401


def _doc(root, folder, domain="journal", **document):
    d = root / "kg" / domain / folder
    d.mkdir(parents=True)
    (d / "document.json").write_text(json.dumps({"id": folder, **document}))


def _entry(i, name, st):
    return {"id": i, "name": name, "class": "PERSON", "status": st, "documents": 2, "source": "user"}


def test_empty_when_documents_and_no_file(voc_home):
    for n in range(3):
        _doc(voc_home, f"d{n}")
    s = status.domain_status("journal")
    assert s == {"domain": "journal", "documents": 3, "entries": 0, "accepted": 0, "pending": 0,
                 "file": False, "empty": True, "narrator": None}
    assert status.empty_domains(["journal"]) == [s]


def test_few_documents_is_not_empty(voc_home):
    for n in range(status.EMPTY_MIN_DOCUMENTS - 1):
        _doc(voc_home, f"d{n}")
    assert status.domain_status("journal")["empty"] is False


def test_pending_or_accepted_entries_are_not_empty(voc_home):
    """Linking reads pending entries too, so a pending-only vocabulary is built (kgx P9 finding)."""
    for n in range(3):
        _doc(voc_home, f"d{n}")
    seed(voc_home, _entry("e1", "Ann Ex", "pending"))
    s = status.domain_status("journal")
    assert (s["entries"], s["pending"], s["accepted"], s["file"], s["empty"]) == (1, 1, 0, True, False)
    seed(voc_home, _entry("e1", "Ann Ex", "rejected"))
    assert status.domain_status("journal")["empty"] is True
    seed(voc_home, _entry("e1", "Ann Ex", "accepted"))
    s = status.domain_status("journal")
    assert s["accepted"] == 1 and s["empty"] is False
    assert status.empty_domains(["journal"]) == []


def test_table_folders_not_counted(voc_home):
    for n in range(3):
        _doc(voc_home, f"d{n}")
    _doc(voc_home, "t1", source_kind="table")
    assert status.domain_status("journal")["documents"] == 3


def test_chunks_only_domain_is_never_empty(voc_home, monkeypatch):
    import artmind.schema_validate as sv
    monkeypatch.setattr(sv, "DOMAIN_SCHEMAS_DIR", voc_home / "schemas")
    schema = voc_home / "schemas" / "journal_schema.yaml"
    schema.write_text("graph_extraction: false\n" + schema.read_text())
    for n in range(5):
        _doc(voc_home, f"d{n}")
    assert status.domain_status("journal")["empty"] is False


def test_unreadable_vocabulary_is_left_out(voc_home):
    for n in range(3):
        _doc(voc_home, f"d{n}")
    (voc_home / "vocabulary").mkdir()
    (voc_home / "vocabulary" / "journal.yaml").write_text("{not: [valid")
    assert status.empty_domains(["journal"]) == []

import yaml

import paths
from artmind import domain_config


def test_the_vocabulary_narrator_wins_over_the_plan_config(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", tmp_path / "plan")
    monkeypatch.setattr(paths, "DOMAIN_VOCABULARY_DIR", tmp_path / "vocabulary")
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan" / "journal.yaml").write_text(yaml.safe_dump(
        {"narrator": {"entity_class": "PERSON", "name": "Old Name"}}))
    assert domain_config.narrator("journal")["name"] == "Old Name"
    (tmp_path / "vocabulary").mkdir()
    (tmp_path / "vocabulary" / "journal.yaml").write_text(yaml.safe_dump({"format": 1, "domain": "journal",
        "entries": [{"id": "v-a", "name": "Mara Quill", "class": "PERSON", "status": "accepted",
                     "aliases": ["Mara", "mara"], "narrator": True}]}))
    assert domain_config.narrator("journal") == {"entity_class": "PERSON", "name": "Mara Quill", "aliases": ["Mara"]}

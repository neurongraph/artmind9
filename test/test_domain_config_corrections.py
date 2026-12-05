"""Learned name corrections in the per-domain config (spec 2026-12-05 §5.4). Invented names."""
import os

import pytest
import yaml

from artmind import domain_config
from artmind.domain_config import DomainConfigError


@pytest.fixture
def plan_dir(tmp_path, monkeypatch):
    import paths

    d = tmp_path / "plan"
    d.mkdir()
    monkeypatch.setattr(paths, "DOMAIN_PLAN_DIR", d)
    return d


def test_read_corrections_and_rejections(plan_dir):
    (plan_dir / "journal.yaml").write_text(
        "name_corrections:\n  person:\n    Marlo: Marlowe\n    Jonn: John\nname_rejections: [Teodor]\n")
    assert domain_config.name_corrections("journal") == {"PERSON": {"Marlo": "Marlowe", "Jonn": "John"}}
    assert domain_config.name_rejections("journal") == ["Teodor"]
    assert domain_config.corrections_index("journal") == {
        "marlo": ("Marlowe", "PERSON"), "jonn": ("John", "PERSON")}


def test_no_file_means_nothing(plan_dir):
    assert domain_config.name_corrections("journal") == {}
    assert domain_config.name_rejections("journal") == []


def test_child_uses_parent_file_and_own_file_wins(plan_dir):
    (plan_dir / "journal.yaml").write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    assert domain_config.name_corrections("journal.work") == {"PERSON": {"Marlo": "Marlowe"}}
    (plan_dir / "journal.work.yaml").write_text("name_corrections: {PERSON: {Jonn: John}}\n")
    assert domain_config.name_corrections("journal.work") == {"PERSON": {"Jonn": "John"}}


@pytest.mark.parametrize("body, needle", [
    ("name_corrections: {PERSON: {Marlo: Marlowe, Marlowe: Marlo}}", "both a heard spelling"),
    ("name_corrections: {PERSON: {Marlo: Marlowe}, PET: {marlo: Marla}}", "one heard spelling maps to one name"),
    ("name_corrections: {PERSON: {Marlo: Marlowe}}\nname_rejections: [marlo]", "both name_rejections"),
    ("name_corrections: [Marlo]", "must be a map"),
    ("name_corrections: {PERSON: {Marlo: ''}}", "non-empty strings"),
    ("name_corrections: {'--': {Marlo: Marlowe}}", "usable class name"),
    ("name_rejections: Marlo", "list of non-empty strings"),
    ("name_corrections: [x", "cannot be read"),
])
def test_bad_files_raise_naming_the_problem(plan_dir, body, needle):
    (plan_dir / "journal.yaml").write_text(body + "\n")
    with pytest.raises(DomainConfigError, match=needle):
        domain_config.name_corrections("journal")


def test_narrator_message_unchanged(plan_dir):
    (plan_dir / "j.yaml").write_text("narrator: {entity_class: '--', name: Ada}\n")
    with pytest.raises(DomainConfigError, match="narrator entity_class"):
        domain_config.narrator("j")


def test_write_keeps_other_keys(plan_dir):
    f = plan_dir / "journal.yaml"
    f.write_text("narrator: {entity_class: PERSON, name: Ada}\ncalendar: [x]\n")
    r = domain_config.write_name_correction("journal", "Marlo", "Marlowe", "person")
    assert r["changed"] and r["class"] == "PERSON" and r["path"] == str(f)
    data = yaml.safe_load(f.read_text())
    assert data["narrator"] == {"entity_class": "PERSON", "name": "Ada"}
    assert data["calendar"] == ["x"]
    assert data["name_corrections"] == {"PERSON": {"Marlo": "Marlowe"}}
    assert domain_config.narrator("journal")["name"] == "Ada"


def test_write_creates_own_file_or_uses_parent(plan_dir):
    domain_config.write_name_correction("journal", "Marlo", "Marlowe", "PERSON")
    assert (plan_dir / "journal.yaml").is_file()
    r = domain_config.write_name_correction("journal.work", "Jonn", "John", "PERSON")
    assert r["path"] == str(plan_dir / "journal.yaml")
    assert not (plan_dir / "journal.work.yaml").exists()


def test_dry_run_writes_nothing(plan_dir):
    r = domain_config.write_name_correction("journal", "Marlo", "Marlowe", "PERSON", dry_run=True)
    assert r["changed"]
    assert not (plan_dir / "journal.yaml").exists()
    domain_config.write_name_rejection("journal", "Marlo", dry_run=True)
    assert not (plan_dir / "journal.yaml").exists()


def test_write_refuses_a_conflict_and_leaves_file(plan_dir):
    f = plan_dir / "journal.yaml"
    f.write_text("name_corrections: {PERSON: {Marlo: Marlowe}}\n")
    before = f.read_text()
    with pytest.raises(DomainConfigError, match="both a heard spelling"):
        domain_config.write_name_correction("journal", "Marlowe", "Marlo", "PERSON")
    assert f.read_text() == before


def test_write_is_atomic(plan_dir, monkeypatch):
    f = plan_dir / "journal.yaml"
    f.write_text("calendar: [x]\n")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        domain_config.write_name_correction("journal", "Marlo", "Marlowe", "PERSON")
    assert f.read_text() == "calendar: [x]\n"
    assert [p.name for p in plan_dir.iterdir()] == ["journal.yaml"]


def test_reject_then_approve_withdraws_the_rejection(plan_dir):
    domain_config.write_name_rejection("journal", "Jonn")
    assert domain_config.name_rejections("journal") == ["Jonn"]
    r = domain_config.write_name_correction("journal", "jonn", "John", "PERSON")
    assert r["unrejected"]
    assert domain_config.name_rejections("journal") == []
    assert "name_rejections" not in yaml.safe_load((plan_dir / "journal.yaml").read_text())


def test_reject_an_approved_spelling_is_refused(plan_dir):
    domain_config.write_name_correction("journal", "Jonn", "John", "PERSON")
    with pytest.raises(DomainConfigError, match="both name_rejections"):
        domain_config.write_name_rejection("journal", "JONN")


def test_repeat_writes_are_no_ops(plan_dir):
    domain_config.write_name_correction("journal", "Marlo", "Marlowe", "PERSON")
    assert not domain_config.write_name_correction("journal", "Marlo", "Marlowe", "PERSON")["changed"]
    domain_config.write_name_rejection("journal", "Teodor")
    assert not domain_config.write_name_rejection("journal", "teodor")["changed"]


def test_approve_replaces_within_a_class(plan_dir):
    domain_config.write_name_correction("journal", "Marlo", "Marla", "PERSON")
    r = domain_config.write_name_correction("journal", "marlo", "Marlowe", "PERSON")
    assert r["replaced"] == "Marla"
    assert domain_config.name_corrections("journal") == {"PERSON": {"marlo": "Marlowe"}}

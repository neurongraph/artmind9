"""The machine vault registry module (spec 2026-12-12-machine-vault-registry-design.md).

Every test runs against a tmp registry file through the `registry_file` seam, and the
live-listener and /health probes are stubbed: no test binds or probes a real port.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
import yaml

from artmind import vault_registry as vr


@pytest.fixture
def registry(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "machine" / "vaults.yaml"
    monkeypatch.setattr(vr, "registry_file", lambda: path)
    monkeypatch.setattr(vr, "port_in_use", lambda port: False)
    monkeypatch.setattr(vr, "probe_health", lambda port: None)
    return path


def make_vault(root: Path, *, vault_id: str | None = "id-" + "a" * 8, config: str | None = None) -> Path:
    (root / ".artmind").mkdir(parents=True)
    manifest = "ingest: {}\n" + (f"vault_id: {vault_id}\n" if vault_id else "")
    (root / ".artmind" / "vault.yaml").write_text(manifest)
    if config is not None:
        (root / ".artmind" / "config.env").write_text(config)
    return root


# ── load / save ──────────────────────────────────────────────────────────────


def test_a_missing_file_is_an_empty_registry(registry):
    assert vr.load() == []


@pytest.mark.parametrize("body", ["{not: [valid", "- just\n- a list\n", "vaults: 7\n", "vaults:\n  - name: x\n"])
def test_a_corrupt_file_is_an_empty_registry(registry, body):
    registry.parent.mkdir(parents=True)
    registry.write_text(body)

    assert vr.load() == []


def test_save_is_atomic_and_private(registry, tmp_path):
    vr.save([vr.Entry(name="a", vault=tmp_path / "a", vault_id=None, serve=8380, admin_ui=8381)])

    assert stat.S_IMODE(os.stat(registry).st_mode) == 0o600
    assert [p.name for p in registry.parent.iterdir()] == ["vaults.yaml"], "no temp file survives"
    assert vr.load()[0].serve == 8380


def test_ensure_file_creates_once_and_never_touches_entries(registry, tmp_path):
    assert vr.ensure_file() is True
    vr.save([vr.Entry(name="a", vault=tmp_path / "a", vault_id=None, serve=8380, admin_ui=8381)])

    assert vr.ensure_file() is False
    assert [e.name for e in vr.load()] == ["a"]


# ── allocation ───────────────────────────────────────────────────────────────


def test_allocation_skips_reserved_defaults_registry_and_listeners():
    taken = {8380, 8382}
    port = vr.allocate_port(base=8377, used=taken, in_use=lambda p: p == 8381)

    assert port == 8383


def test_the_first_allocation_lands_above_the_three_defaults():
    assert vr.allocate_port(base=8377, used=set(), in_use=lambda p: False) == 8380


# ── register ─────────────────────────────────────────────────────────────────


def test_register_allocates_and_writes_both_config_lines(registry, tmp_path):
    vault = make_vault(tmp_path / "personal", config="# mine\nARTMIND_KG_NEO4J_URI=x\n")

    plan = vr.register(vault)

    assert (plan.entry.name, plan.entry.serve, plan.entry.admin_ui) == ("personal", 8380, 8381)
    text = (vault / ".artmind" / "config.env").read_text()
    assert text.startswith("# mine\nARTMIND_KG_NEO4J_URI=x\n"), "existing lines untouched"
    assert "ARTMIND_SERVE_PORT=8380\n" in text and "ARTMIND_ADMIN_UI_PORT=8381\n" in text
    [stored] = vr.load()
    assert stored.vault == vault.resolve() and stored.vault_id == "id-aaaaaaaa"
    assert stored.federation is True and stored.tags == []


def test_a_hand_set_port_is_adopted_and_never_rewritten(registry, tmp_path):
    vault = make_vault(tmp_path / "work", config='ARTMIND_SERVE_PORT="9100"  # chosen by hand\n')

    plan = vr.register(vault)

    assert plan.entry.serve == 9100 and plan.adopted == {"serve"}
    text = (vault / ".artmind" / "config.env").read_text()
    assert text.startswith('ARTMIND_SERVE_PORT="9100"  # chosen by hand\n')
    assert text.count("ARTMIND_SERVE_PORT") == 1
    assert "ARTMIND_ADMIN_UI_PORT=8380\n" in text


def test_an_adopted_port_held_by_another_entry_is_refused(registry, tmp_path):
    vr.register(make_vault(tmp_path / "a"))
    clash = make_vault(tmp_path / "b", vault_id="id-b", config="ARTMIND_SERVE_PORT=8380\n")

    with pytest.raises(vr.RegistryError, match="8380.*already allocated to 'a'.*--port"):
        vr.register(clash)


def test_an_explicit_port_wins_and_replaces_the_config_line(registry, tmp_path):
    vault = make_vault(tmp_path / "a", config="ARTMIND_SERVE_PORT=9100\n")

    plan = vr.register(vault, port=9200)

    assert plan.entry.serve == 9200
    text = (vault / ".artmind" / "config.env").read_text()
    assert "ARTMIND_SERVE_PORT=9200\n" in text and "9100" not in text


def test_an_explicit_port_in_use_by_a_listener_is_refused(registry, tmp_path, monkeypatch):
    monkeypatch.setattr(vr, "port_in_use", lambda port: port == 9200)

    with pytest.raises(vr.RegistryError, match="9200.*in use"):
        vr.register(make_vault(tmp_path / "a"), port=9200)


def test_a_reserved_default_cannot_be_chosen(registry, tmp_path):
    with pytest.raises(vr.RegistryError, match="8378.*reserved"):
        vr.register(make_vault(tmp_path / "a"), port=8378)


def test_a_duplicate_name_is_refused_with_a_suggestion(registry, tmp_path):
    vr.register(make_vault(tmp_path / "one" / "notes", vault_id="id-1"))

    with pytest.raises(vr.RegistryError, match="'notes' is already registered.*--name notes-2"):
        vr.register(make_vault(tmp_path / "two" / "notes", vault_id="id-2"))


def test_re_registering_the_same_vault_keeps_its_entry(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    first = vr.register(vault)

    again = vr.register(vault)

    assert again.entry.serve == first.entry.serve and again.action == "unchanged"
    assert len(vr.load()) == 1


def test_a_renamed_directory_is_recognised_by_its_vault_id(registry, tmp_path):
    vault = make_vault(tmp_path / "old")
    vr.register(vault)
    moved = tmp_path / "new"
    vault.rename(moved)

    plan = vr.register(moved)

    assert plan.action == "moved"
    [stored] = vr.load()
    assert stored.vault == moved.resolve() and stored.name == "old" and stored.serve == 8380


def test_user_edits_to_tags_and_federation_survive_a_re_register(registry, tmp_path):
    vault = make_vault(tmp_path / "scratch")
    vr.register(vault)
    data = yaml.safe_load(registry.read_text())
    data["vaults"][0].update(tags=["scratch"], federation=False)
    registry.write_text(yaml.safe_dump(data))

    vr.register(vault)

    [stored] = vr.load()
    assert stored.tags == ["scratch"] and stored.federation is False


def test_a_dry_run_writes_nothing(registry, tmp_path):
    vault = make_vault(tmp_path / "a", config="X=1\n")

    plan = vr.register(vault, dry_run=True)

    assert plan.entry.serve == 8380
    assert plan.config_lines == ["ARTMIND_SERVE_PORT=8380", "ARTMIND_ADMIN_UI_PORT=8381"]
    assert not registry.exists()
    assert (vault / ".artmind" / "config.env").read_text() == "X=1\n"


def test_register_refuses_a_directory_that_is_not_a_vault(registry, tmp_path):
    with pytest.raises(vr.RegistryError, match="not an artmind vault.*artmind init"):
        vr.register(tmp_path)


def test_a_vault_without_an_id_registers_by_path(registry, tmp_path):
    plan = vr.register(make_vault(tmp_path / "a", vault_id=None))

    assert plan.entry.vault_id is None
    assert vr.register(tmp_path / "a").action == "unchanged"


def test_a_missing_config_env_is_created_private(registry, tmp_path):
    vault = make_vault(tmp_path / "a")

    vr.register(vault)

    config = vault / ".artmind" / "config.env"
    assert config.read_text() == "ARTMIND_SERVE_PORT=8380\nARTMIND_ADMIN_UI_PORT=8381\n"
    assert stat.S_IMODE(os.stat(config).st_mode) == 0o600


# ── deregister ───────────────────────────────────────────────────────────────


def test_deregister_removes_only_the_entry(registry, tmp_path):
    a, b = make_vault(tmp_path / "a", vault_id="id-a"), make_vault(tmp_path / "b", vault_id="id-b")
    vr.register(a)
    vr.register(b)

    plan = vr.deregister(a)

    assert plan.entry.name == "a" and plan.warnings == []
    assert [e.name for e in vr.load()] == ["b"]
    assert (a / ".artmind" / "vault.yaml").is_file(), "forgetting, not deleting"


def test_deregister_warns_when_a_serve_still_answers(registry, tmp_path, monkeypatch):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)
    monkeypatch.setattr(vr, "probe_health", lambda port: {"service": "artmind", "vault": str(vault)})

    plan = vr.deregister(vault)

    assert any("still answers on 8380" in w for w in plan.warnings)
    assert vr.load() == []


def test_deregister_dry_run_keeps_the_entry(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)

    vr.deregister(vault, dry_run=True)

    assert len(vr.load()) == 1


def test_deregister_of_an_unregistered_vault_is_refused(registry, tmp_path):
    with pytest.raises(vr.RegistryError, match="not in the machine registry"):
        vr.deregister(make_vault(tmp_path / "a"))


def test_deregister_works_for_a_vault_dir_that_is_gone(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)
    (vault / ".artmind" / "vault.yaml").unlink()

    vr.deregister(vault)

    assert vr.load() == []


# ── lookups ──────────────────────────────────────────────────────────────────


def test_find_matches_by_path(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)

    assert vr.find(vault).name == "a"
    assert vr.find(tmp_path / "elsewhere") is None


def test_config_port_reads_quotes_and_comments(tmp_path):
    vault = make_vault(tmp_path / "a", config='# x\nARTMIND_SERVE_PORT = "9100" # hand\nOTHER=1\n')

    assert vr.config_port(vault, "ARTMIND_SERVE_PORT") == 9100
    assert vr.config_port(vault, "ARTMIND_ADMIN_UI_PORT") is None


@pytest.mark.parametrize("value", ["abc", "0", "70000", ""])
def test_config_port_ignores_a_bad_value(tmp_path, value):
    vault = make_vault(tmp_path / "a", config=f"ARTMIND_SERVE_PORT={value}\n")

    assert vr.config_port(vault, "ARTMIND_SERVE_PORT") is None

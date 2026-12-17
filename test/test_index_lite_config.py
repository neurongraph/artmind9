"""index_lite roots and validation (plan T1). Invented folders under tmp_path only."""

from pathlib import Path

import pytest

from artmind.index_lite import config as cfg


def _vault(root: Path) -> Path:
    (root / ".artmind").mkdir(parents=True)
    (root / ".artmind" / "vault.yaml").write_text("{}\n")
    return root


def test_a_missing_file_is_no_roots(tmp_path):
    assert cfg.load_roots(tmp_path / "index_lite.yaml") == []


def test_an_empty_file_is_no_roots(tmp_path):
    path = tmp_path / "index_lite.yaml"
    path.write_text("")
    assert cfg.load_roots(path) == []


def test_defaults_and_home_expansion(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    [root] = cfg.parse("roots:\n  - {name: docs, path: ~/Documents, mode: files}\n")

    assert root == cfg.RootConfig(name="docs", path=tmp_path / "Documents", mode="files")
    assert (root.depth, root.llm, root.images, root.ignore, root.max_files) == (3, True, False, (), 100)


def test_every_key_round_trips_from_a_written_file(tmp_path):
    path = tmp_path / "index_lite.yaml"
    path.write_text(
        "roots:\n"
        "  - name: work\n    path: /w\n    mode: project\n    depth: 2\n    llm: on\n    images: on\n"
        "    ignore: ['~$*', '*.bak']\n    max_files: 7\n"
        "  - name: code\n    path: /c\n    mode: readme\n    llm: off\n"
    )
    work, code = cfg.load_roots(path)

    assert work == cfg.RootConfig("work", Path("/w"), "project", 2, True, True, ("~$*", "*.bak"), 7)
    assert (code.mode, code.llm, code.images) == ("readme", False, False)


@pytest.mark.parametrize(
    "text, words",
    [
        ("roots:\n  - {name: Docs, path: /d, mode: files}\n", ["name"]),
        ("roots:\n  - {name: docs, path: /d, mode: everything}\n", ["'docs'", "mode"]),
        ("roots:\n  - {name: docs, mode: files}\n", ["'docs'", "path"]),
        ("roots:\n  - {name: docs, path: /d, mode: files, colour: red}\n", ["'docs'", "colour"]),
        ("roots:\n  - {name: docs, path: /d, mode: files, ignore: '*.tmp'}\n", ["'docs'", "ignore"]),
        ("roots:\n  - {name: docs, path: /d, mode: files, llm: off, images: on}\n", ["'docs'", "images"]),
        ("roots:\n  - {name: docs, path: /d, mode: files, depth: 0}\n", ["'docs'", "depth"]),
        ("roots:\n  - {name: docs, path: /d, mode: files, max_files: many}\n", ["'docs'", "max_files"]),
        ("roots:\n  - {name: docs, path: /d, mode: files}\n  - {name: docs, path: /e, mode: files}\n", ["'docs'", "twice"]),
        ("roots: {name: docs}\n", ["list"]),
        ("folders: []\n", ["roots"]),
        ("roots:\n  - [unclosed\n", ["YAML", "line"]),
    ],
)
def test_every_refusal_names_what_is_wrong(text, words):
    with pytest.raises(cfg.ConfigError) as exc:
        cfg.parse(text)
    for word in words:
        assert word in str(exc.value)


def test_a_root_inside_a_vault_is_refused(tmp_path):
    vault = _vault(tmp_path / "vault")
    (vault / "Notes").mkdir()
    [root] = cfg.parse(f"roots:\n  - {{name: notes, path: '{vault / 'Notes'}', mode: files}}\n")

    [problem] = cfg.validate([root], own_vault=None, other_configs={})

    assert "'notes'" in problem and str(vault) in problem and "vault.yaml" in problem


def test_a_vault_inside_a_root_is_not_a_config_problem(tmp_path):
    _vault(tmp_path / "docs" / "a-vault")
    [root] = cfg.parse(f"roots:\n  - {{name: docs, path: '{tmp_path / 'docs'}', mode: files}}\n")

    assert cfg.validate([root], own_vault=None, other_configs={}) == []


def test_a_root_another_vault_indexes_is_refused_naming_that_vault(tmp_path):
    (tmp_path / "shared").mkdir()
    [mine] = cfg.parse(f"roots:\n  - {{name: docs, path: '{tmp_path / 'shared'}', mode: files}}\n")
    [theirs] = cfg.parse(f"roots:\n  - {{name: their-docs, path: '{tmp_path / 'shared'}/', mode: files}}\n")

    [problem] = cfg.validate([mine], own_vault=None, other_configs={"work": [theirs]})

    assert "'work'" in problem and "'their-docs'" in problem


def test_config_path_follows_the_run_folder(monkeypatch, tmp_path):
    import paths

    monkeypatch.setattr(paths, "ARTMIND_HOME", tmp_path)
    assert cfg.config_path() == tmp_path / "index_lite.yaml"

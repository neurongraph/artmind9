"""`artmind skills install` (work-baseline plan T2): the `audience: project` skills into a
project folder's `.claude/skills/`. Invented folders only."""

import filecmp
import json

from click.testing import CliRunner

from artmind.cli import cli
from artmind.setup import PACKAGE_SKILLS_DIR, PROJECT_AUDIENCE, skill_audience

PROJECT_SKILLS = sorted(s.name for s in PACKAGE_SKILLS_DIR.iterdir() if s.is_dir() and skill_audience(s) == PROJECT_AUDIENCE)


def _install(*args):
    return CliRunner().invoke(cli, ["skills", "install", *args, "--compact"])


def _same_tree(a, b) -> bool:
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__", ".DS_Store"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(_same_tree(a / d, b / d) for d in cmp.common_dirs)


def test_the_project_set_is_what_the_frontmatter_marks():
    assert PROJECT_SKILLS == ["artmind-baseline", "artmind-search"]


def test_install_copies_each_project_skill_byte_identical(tmp_path):
    project = tmp_path / "clienta-q1"
    project.mkdir()

    result = _install("--dir", str(project))

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["command"] == "skills install" and payload["installed"] == PROJECT_SKILLS
    for name in PROJECT_SKILLS:
        assert _same_tree(PACKAGE_SKILLS_DIR / name, project / ".claude" / "skills" / name), name
    assert not (project / ".claude" / "skills" / "artmind-query").exists()   # vault skills stay out


def test_it_refuses_inside_a_vault(tmp_path):
    vault = tmp_path / "vault"
    (vault / ".artmind").mkdir(parents=True)
    (vault / ".artmind" / "vault.yaml").write_text("{}\n")
    (vault / "Notes").mkdir()

    for target in (vault, vault / "Notes"):
        result = _install("--dir", str(target))
        assert result.exit_code == 1 and "inside the vault" in result.output
    assert not (vault / ".claude").exists() and not (vault / "Notes" / ".claude").exists()


def test_it_refuses_to_overwrite_an_existing_skill_and_writes_nothing(tmp_path):
    project = tmp_path / "p"
    mine = project / ".claude" / "skills" / "artmind-search"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("my own edits")

    result = _install("--dir", str(project))

    assert result.exit_code == 1 and "artmind-search" in result.output and "already" in result.output
    assert (mine / "SKILL.md").read_text() == "my own edits"
    assert not (project / ".claude" / "skills" / "artmind-baseline").exists()


def test_a_missing_dir_is_a_usage_error(tmp_path):
    assert _install("--dir", str(tmp_path / "nope")).exit_code == 2


def test_default_is_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert _install().exit_code == 0
    assert (tmp_path / ".claude" / "skills" / "artmind-baseline" / "SKILL.md").is_file()

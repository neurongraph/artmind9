"""artmind-create-preprocess ships with consistent frontmatter, its reference, and real commands."""
import re
from pathlib import Path

from click.testing import CliRunner

from artmind.cli import cli

SKILL_DIR = Path(__file__).resolve().parent.parent / "artmind" / "skills" / "artmind-create-preprocess"


def test_frontmatter_and_reference():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert re.match(r"---\nname: artmind-create-preprocess\ndescription: .+\n---\n", text)
    assert (SKILL_DIR / "references" / "recipe_format.md").is_file()


def test_admin_console_only():
    from artmind.webui.profiles import ADMIN_PROFILE, BENCHMARK_PROFILE, QA_PROFILE

    assert "artmind-create-preprocess" in ADMIN_PROFILE.skills
    assert "artmind-create-preprocess" in ADMIN_PROFILE.system_append
    assert "artmind-create-preprocess" not in QA_PROFILE.skills + BENCHMARK_PROFILE.skills
    admin_md = SKILL_DIR.parent.parent / "opencode" / "agent" / "artmind-admin.md"
    assert "artmind-create-preprocess" in admin_md.read_text(encoding="utf-8")


def test_every_command_the_skill_names_exists():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    commands = set(re.findall(r"artmind ((?:preprocess|ingest|domains)(?: [a-z-]+)+)", text))
    assert commands
    for command in commands:
        words = command.split()
        while words:
            r = CliRunner().invoke(cli, [*words, "--help"])
            if r.exit_code == 0:
                break
            words = words[:-1]
        assert len(words) >= 2, f"`artmind {command}` is not a command"

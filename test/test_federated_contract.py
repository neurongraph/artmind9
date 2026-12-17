"""The federated sub-agent contract (federated plan T2): one text, three places.

Prompt text is not testable for behaviour; these pin the lines whose loss would change it
(the vault prefix, read-only, the exact bail answers, citation by vault) in every copy.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "artmind/skills/artmind-query/references/federated-subagent.md"
READER = ROOT / "artmind/opencode/agent/artmind-vault-reader.md"
QUERY_SKILL = ROOT / "artmind/skills/artmind-query/SKILL.md"

MUST_SAY = (
    "Start **every** artmind command with `ARTMIND_VAULT=<path>`",
    "Do not `cd`",
    "read-only",
    "`nothing relevant`",
    "`nothing relevant (vault down)`",
    "(vault: `<name>`, document id, title)",
    "Skip its step 0",
)


def test_both_copies_of_the_contract_carry_every_rule():
    for path in (CONTRACT, READER):
        text = path.read_text()
        for line in MUST_SAY:
            assert line in text, f"{path.name} lost: {line}"


def test_the_vault_reader_is_a_subagent_that_cannot_edit():
    text = READER.read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert front["mode"] == "subagent"
    assert front["permission"]["edit"] == "deny"
    assert isinstance(front["steps"], int) and front["steps"] > 0


def test_step_zero_runs_only_on_federated_surfaces_and_points_at_the_contract():
    text = QUERY_SKILL.read_text()
    step0 = text[text.index("## Step 0"):text.index("## Orient")]
    assert "artmind vault list --compact" in step0
    assert "references/federated-subagent.md" in step0
    assert "artmind-vault-reader" in step0
    assert "federated" in step0 and "skip it" in step0


def test_only_the_admin_surfaces_are_federated():
    from artmind.webui.profiles import ADMIN_SYSTEM_APPEND, BENCHMARK_SYSTEM_APPEND, QA_SYSTEM_APPEND

    persona = ROOT / "artmind/opencode/agent"
    assert "This surface is federated" in ADMIN_SYSTEM_APPEND
    assert "This surface is federated" in (persona / "artmind-admin.md").read_text()
    for text in (QA_SYSTEM_APPEND, BENCHMARK_SYSTEM_APPEND, (persona / "artmind.md").read_text()):
        assert "federated" not in text


# ── artmind-search (plan T3) ──────────────────────────────────────────────────

SEARCH = ROOT / "artmind/skills/artmind-search"


def test_artmind_search_is_a_project_skill_that_uses_the_contract():
    from artmind.setup import PROJECT_AUDIENCE, skill_audience

    assert skill_audience(SEARCH) == PROJECT_AUDIENCE
    text = (SEARCH / "SKILL.md").read_text()
    assert "artmind vault list --compact" in text
    assert "references/federated-subagent.md" in text
    assert "You write nothing." in text
    assert "--shape brief" in text and "ARTMIND_VAULT=<path>" in text


def test_every_vault_skill_has_no_audience():
    from artmind.setup import PACKAGE_SKILLS_DIR, skill_audience

    audiences = {s.name: skill_audience(s) for s in PACKAGE_SKILLS_DIR.iterdir() if s.is_dir()}
    assert {n for n, a in audiences.items() if a is not None} == {"artmind-search", "artmind-baseline"}


def test_init_links_no_project_skill_into_a_vault(tmp_path):
    from artmind.setup import _symlink_skills

    linked = _symlink_skills(tmp_path)

    assert "artmind-search" not in linked and not (tmp_path / "artmind-search").exists()
    assert "artmind-query" in linked


def test_setup_copies_no_project_skill_into_a_run_folder(tmp_path):
    from artmind.setup import PACKAGE_SKILLS_DIR, PROJECT_AUDIENCE, _seed_tree, skill_audience

    skip = frozenset(s.name for s in PACKAGE_SKILLS_DIR.iterdir() if s.is_dir() and skill_audience(s) == PROJECT_AUDIENCE)
    _seed_tree(PACKAGE_SKILLS_DIR, tmp_path, overwrite=True, skip=skip)

    assert not (tmp_path / "artmind-search").exists()
    assert (tmp_path / "artmind-query" / "SKILL.md").is_file()


def test_skill_audience_tolerates_odd_frontmatter(tmp_path):
    from artmind.setup import skill_audience

    for name, text in {"none": "# no frontmatter\n", "open": "---\nname: x\n", "bad": "---\n: [\n---\n",
                       "list": "---\naudience: [project]\n---\n"}.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(text)
        assert skill_audience(tmp_path / name) is None
    assert skill_audience(tmp_path / "missing") is None

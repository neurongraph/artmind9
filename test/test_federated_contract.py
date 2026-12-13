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

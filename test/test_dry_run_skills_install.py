"""`skills install --dryRun`: nothing written; the effect matches the real run."""

import json

from _dry_run import assert_effect_shape
from test_skills_install import PROJECT_SKILLS, _install


def test_dry_run_writes_nothing_and_its_effect_matches_the_real_run(tmp_path):
    project = tmp_path / "p"
    project.mkdir()

    dry = json.loads(_install("--dir", str(project), "--dryRun").stdout)

    assert not (project / ".claude").exists()
    assert dry["dry_run"] is True and dry["installed"] == PROJECT_SKILLS
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"][0]["kind"] == "skill_install"
    assert dry["effect"]["changes"][0]["count"] == len(PROJECT_SKILLS)
    assert dry["effect"]["llm"]["calls"] == 0
    real = json.loads(_install("--dir", str(project)).stdout)
    assert real["effect"] == dry["effect"]

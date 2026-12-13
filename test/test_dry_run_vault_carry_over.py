"""`vault carry-over --dryRun`: reads both vaults, writes nothing, and the real run's effect is the same."""
import yaml

from _dry_run import assert_effect_shape
from _carry_over_fixture import run, snapshot, vaults  # noqa: F401


def test_dry_run_writes_nothing_and_matches_the_real_effect(vaults):
    v1, v2 = vaults
    before1, before2 = snapshot(v1), snapshot(v2)

    dry = run("--from", str(v1), "--dryRun")

    assert snapshot(v1) == before1 and snapshot(v2) == before2
    assert not (v2 / ".artmind/domains/vocabulary").exists()
    assert dry["dry_run"] is True
    assert_effect_shape(dry["effect"])
    kinds = {c["kind"]: c for c in dry["effect"]["changes"]}
    assert kinds["carry_over_documents"]["count"] == 4
    assert kinds["vocabulary_entry"]["count"] == 2 and kinds["vocabulary_entry"]["sample"]
    assert kinds["carry_over_successor"]["count"] == 1
    assert dry["successor"]["would_write"] is True and dry["successor"]["written"] is False
    assert "Notes/a.md" in kinds["carry_over_documents"]["sample"]

    real = run("--from", str(v1))

    assert "dry_run" not in real
    assert real["effect"] == dry["effect"]
    assert snapshot(v2) != before2
    assert yaml.safe_load((v1 / ".artmind/data_model.yaml").read_text())["successor"] == str(v2.resolve())

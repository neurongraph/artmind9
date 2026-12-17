"""`vault register --dryRun`: nothing written; the effect matches the real run."""
import json

from click.testing import CliRunner

from _dry_run import assert_effect_shape
from artmind import vault_registry as vr
from artmind.cli import cli
from test_vault_registry import make_vault, registry  # noqa: F401


def _register(*args):
    return CliRunner().invoke(cli, ["vault", "register", *args, "--compact"])


def test_dry_run_writes_nothing_and_matches_the_real_run(registry, tmp_path):
    vault = make_vault(tmp_path / "personal", config="X=1\n")

    dry = _register("--vault", str(vault), "--dryRun")
    assert dry.exit_code == 0, dry.output
    assert not registry.exists()
    assert (vault / ".artmind" / "config.env").read_text() == "X=1\n"
    dry = json.loads(dry.stdout)
    real = json.loads(_register("--vault", str(vault)).stdout)

    assert dry["dry_run"] is True and "dry_run" not in real
    assert dry["effect"] == real["effect"]
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vault_registry", "count": 1, "sample": ["personal: serve 8380, admin-ui 8381"]}]
    assert dry["effect"]["reversible"] is True and "vault deregister" in dry["effect"]["undo"]
    assert dry["effect"]["travels"] is False
    assert vr.find(vault).serve == 8380


def test_dry_run_of_an_unchanged_entry_reports_no_change(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)

    dry = json.loads(_register("--vault", str(vault), "--dryRun").stdout)

    assert dry["action"] == "unchanged" and dry["effect"]["changes"] == []


def test_dry_run_refuses_like_the_real_run(registry, tmp_path):
    result = _register("--vault", str(tmp_path), "--dryRun")

    assert result.exit_code == 1 and "not an artmind vault" in result.output

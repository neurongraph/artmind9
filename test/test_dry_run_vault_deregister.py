"""`vault deregister --dryRun`: the entry stays; the effect matches the real run."""
import json

from click.testing import CliRunner

from _dry_run import assert_effect_shape
from artmind import vault_registry as vr
from artmind.cli import cli
from test_vault_registry import make_vault, registry  # noqa: F401


def _flat(text: str) -> str:
    """Rich wraps the error box at the terminal width, splitting a phrase wherever a long tmp
    path ends; compare the words with the box borders and line breaks taken out."""
    return " ".join(text.replace("│", " ").split())


def _deregister(*args):
    return CliRunner().invoke(cli, ["vault", "deregister", *args, "--compact"])


def test_dry_run_keeps_the_entry_and_matches_the_real_run(registry, tmp_path):
    vault = make_vault(tmp_path / "a")
    vr.register(vault)

    dry = _deregister("--vault", str(vault), "--dryRun")
    assert dry.exit_code == 0, dry.output
    assert vr.find(vault) is not None
    dry = json.loads(dry.stdout)
    real = json.loads(_deregister("--vault", str(vault)).stdout)

    assert dry["dry_run"] is True and "dry_run" not in real
    assert dry["effect"] == real["effect"]
    assert_effect_shape(dry["effect"])
    assert dry["effect"]["changes"] == [{"kind": "vault_registry", "count": 1, "sample": ["a: removed"]}]
    assert dry["effect"]["reversible"] is True and "vault register" in dry["effect"]["undo"]
    assert vr.find(vault) is None
    assert (vault / ".artmind" / "vault.yaml").is_file()


def test_dry_run_refuses_like_the_real_run(registry, tmp_path):
    result = _deregister("--vault", str(make_vault(tmp_path / "c")), "--dryRun")

    assert result.exit_code == 1 and "not in the machine registry" in _flat(result.output)

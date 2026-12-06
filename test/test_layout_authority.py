"""`.artmind/` paths are built by the layout, nowhere else.

`VaultLayout` (artmind/vault.py) and `paths.py` are the only places that know
where things sit inside a vault. A module that writes `vault / ".artmind" /
"data" / ...` itself keeps working until the layout moves, then disagrees with
everything else without failing. This walks the source and fails on a path
join or `Path(...)` whose literal starts at `.artmind`.

Not flagged: f-strings and plain strings (the `effect.records` display paths,
git arguments, messages). Existing offenders are listed in `KNOWN` with the
reason; the list may only shrink -- a stale entry fails too.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWNERS = {"artmind/vault.py", "paths.py"}

# file -> why it is tolerated for now
KNOWN = {
    "artmind/cli.py": "`init` output: prints manifest/config.env paths for the user",
}


def _is_marker(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.split("/")[0] == ".artmind"
    )


def _offences(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            if _is_marker(node.left) or _is_marker(node.right):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and node.args:
            f = node.func
            name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
            if name in {"Path", "PurePath", "PurePosixPath", "joinpath"} and any(
                _is_marker(a) for a in node.args
            ):
                lines.append(node.lineno)
    return lines


def _scan() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    files = [*ROOT.glob("artmind/**/*.py"), ROOT / "paths.py", *ROOT.glob("utils/**/*.py")]
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        if rel in OWNERS:
            continue
        hits = _offences(ast.parse(path.read_text(encoding="utf-8")))
        if hits:
            found[rel] = hits
    return found


def test_no_module_hand_builds_a_dot_artmind_path():
    found = _scan()
    new = {f: l for f, l in found.items() if f not in KNOWN}
    assert not new, (
        "build vault paths from artmind.vault.VaultLayout (or a paths.py constant), "
        f"not a '.artmind' literal: {new}"
    )


def test_known_offenders_are_still_offending():
    found = _scan()
    stale = sorted(set(KNOWN) - set(found))
    assert not stale, f"remove from KNOWN, they are clean now: {stale}"


def test_curation_and_model_files_come_from_the_layout(tmp_path):
    from artmind.vault import VaultLayout

    layout = VaultLayout(tmp_path)
    assert layout.same_as == tmp_path / ".artmind" / "same_as.yaml"
    assert layout.data_model == tmp_path / ".artmind" / "data_model.yaml"
    # outside a vault the run folder holds the same two files under the same names
    import paths

    assert paths.SAME_AS_FILE.name == "same_as.yaml"
    assert paths.DATA_MODEL_FILE.name == "data_model.yaml"


def _paths_in(tmp_path, cwd_name, env_extra):
    """`paths` constants as a fresh process sees them from `cwd_name` (a vault
    when it holds `.artmind/vault.yaml`), with the given env overrides."""
    import json
    import os
    import subprocess
    import sys

    cwd = tmp_path / cwd_name
    (cwd / ".artmind").mkdir(parents=True, exist_ok=True)
    if cwd_name == "vault":
        (cwd / ".artmind" / "vault.yaml").write_text("ingest: {}\n")
    else:
        (cwd / ".artmind" / "vault.yaml").unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ARTMIND_")}
    env.update(HOME=str(tmp_path / "home"), PYTHONPATH=str(ROOT), **env_extra)
    code = (
        "import json, paths; "
        "print(json.dumps({k: str(getattr(paths, k)) for k in "
        "['ARTMIND_HOME','DATA_DIR','DOMAIN_VIEWS_DIR','SAME_AS_FILE','DATA_MODEL_FILE',"
        "'KG_DIR','DB_PATH','MARKDOWNS_DIR','ORIGINALS_DIR','JOBS_DIR','GRAPH_SNAPSHOT_DIR',"
        "'CURATION_DIR','REVIEWS_DIR','WORKER_PID_FILE','LOGS_DIR']}))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return {k: Path(v) for k, v in json.loads(out.stdout).items()}


def test_paths_follow_the_layout_in_a_vault(tmp_path):
    p = _paths_in(tmp_path, "vault", {})
    a = (tmp_path / "vault").resolve() / ".artmind"
    assert p["ARTMIND_HOME"] == a and p["DATA_DIR"] == a / "data"
    assert p["SAME_AS_FILE"] == a / "same_as.yaml" and p["DATA_MODEL_FILE"] == a / "data_model.yaml"
    assert p["DOMAIN_VIEWS_DIR"] == a / "domains" / "views"
    assert p["MARKDOWNS_DIR"] == a / "data" / "documents" / "markdowns"
    assert p["ORIGINALS_DIR"] == a / "data" / "documents" / "originals"
    assert p["JOBS_DIR"] == a / "data" / "ingestion_jobs"
    assert p["GRAPH_SNAPSHOT_DIR"] == a / "data" / "graph_snapshot"
    assert p["WORKER_PID_FILE"] == a / "worker.pid" and p["LOGS_DIR"] == a / "logs"


def test_env_overrides_move_the_curation_files_too(tmp_path):
    # ARTMIND_HOME / ARTMIND_DATA_DIR win over the vault, for every constant
    # (the test suite relies on it to keep a developer's real folders untouched).
    home, data = tmp_path / "h", tmp_path / "d"
    p = _paths_in(tmp_path, "vault", {"ARTMIND_HOME": str(home), "ARTMIND_DATA_DIR": str(data)})
    assert p["SAME_AS_FILE"] == home.resolve() / "same_as.yaml"
    assert p["DATA_MODEL_FILE"] == home.resolve() / "data_model.yaml"
    assert p["KG_DIR"] == data.resolve() / "kg" and p["DB_PATH"] == data.resolve() / "document_registry.db"


def test_outside_a_vault_everything_hangs_off_the_machine_folders(tmp_path):
    p = _paths_in(tmp_path, "plain", {})
    home = (tmp_path / "home").resolve() / ".artmind"
    assert p["ARTMIND_HOME"] == home and p["SAME_AS_FILE"] == home / "same_as.yaml"
    assert p["DATA_DIR"] == (tmp_path / "home").resolve() / "artmind_data"


def test_relative_layout_gives_the_strings_effects_display():
    from artmind.vault import RELATIVE, vault_ref

    assert vault_ref(RELATIVE.kg_dir / "journal") == ".artmind/data/kg/journal"
    assert vault_ref(RELATIVE.markdowns_dir) == ".artmind/data/documents/markdowns"
    assert vault_ref(RELATIVE.same_as) == ".artmind/same_as.yaml"
    assert vault_ref(RELATIVE.state_json) == ".artmind/state.json"
    assert vault_ref(RELATIVE.curation_dir / "syntheses", folder=True) == ".artmind/data/curation/syntheses/"
    assert vault_ref(RELATIVE.curation_record("conflicts", "c1")) == ".artmind/data/curation/conflicts/c1.json"


def test_init_on_a_fresh_vault_does_not_warn_about_its_own_unstamped_record(tmp_path):
    """`init` stamps the data model itself, so it must not warn that the record is behind first."""
    import json, os, subprocess, sys
    vault = tmp_path / "v"
    vault.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=vault, check=True)
    # Before init writes vault.yaml the vault is not found, so the check reads the machine
    # folder: give it a used one, as a developer's real ~/.artmind is.
    home = tmp_path / "home"
    (home / "artmind_data").mkdir(parents=True)
    (home / "artmind_data" / "document_registry.db").write_bytes(b"x")
    out = subprocess.run(
        [sys.executable, "-c", "from artmind.cli import cli; cli()", "init", str(vault), "--compact"],
        cwd=vault, capture_output=True, text=True, timeout=170,
        env={**{k: v for k, v in os.environ.items() if not k.startswith(("ARTMIND_HOME", "ARTMIND_VAULT", "ARTMIND_DATA"))}, "HOME": str(home)},
    )
    assert out.returncode == 0, out.stderr
    assert "data is at model" not in out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1])["warnings"] == []


def test_vault_new_and_init_are_exempt_from_the_pre_check_warning(monkeypatch):
    """Both run before the vault exists, so the pre-check would report the machine folder."""
    import click
    from click.testing import CliRunner
    from artmind import data_model

    calls = []
    monkeypatch.setattr(data_model, "warn_if_behind", lambda: calls.append("warn"))

    @click.group()
    def root():
        pass

    @root.group()
    def vault():
        pass

    @vault.command("new")
    def new():
        click.echo("new")

    @vault.command("list")
    def lst():
        click.echo("list")

    @root.command("init")
    def init():
        click.echo("init")

    data_model.gate_commands(root, set())
    runner = CliRunner()
    for args in (["init"], ["vault", "new"]):
        assert runner.invoke(root, args).exit_code == 0
    assert calls == []
    runner.invoke(root, ["vault", "list"])
    assert calls == ["warn"]  # other commands still warn

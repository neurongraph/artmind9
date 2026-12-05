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
    "artmind/webui/source_links.py": "relative generated-chunk root; move to layout.markdowns_dir",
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

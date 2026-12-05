"""Where preprocess recipes live and how they are read, saved and deleted (spec 2026-12-05 §4.1).

The saved-view rules (`kg_views/store.py`): one folder per recipe under
`<ARTMIND_HOME>/domains/preprocess/<name>/`, read from disk on every call (a warm `serve` or
worker never runs a stale recipe), never seeded, saved atomically (`atomic_dir.write_dir_atomic`).
Version guard: see `model`.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import yaml

from artmind.atomic_dir import is_scratch, recover, write_dir_atomic
from artmind.cli_conventions import Change, Effect, with_effect
from artmind.preprocess.model import NAME_RE, RecipeError, RecipeSpec, check_version, fingerprint, parse_recipe

RECIPE_FILE = "preprocess.yaml"


@dataclass(frozen=True)
class LoadedRecipe:
    spec: RecipeSpec
    prompts: dict[str, str]
    path: Path

    def prompt_bytes(self) -> dict[str, bytes]:
        return {k: v.encode("utf-8") for k, v in self.prompts.items()}


def recipes_dir() -> Path:
    """`<vault>/.artmind/domains/preprocess` inside a vault, else `~/.artmind/domains/preprocess`.
    Read at call time so tests can repoint it."""
    import paths

    return Path(paths.DOMAIN_PREPROCESS_DIR)


def check_name(name: str) -> None:
    if not isinstance(name, str) or NAME_RE.fullmatch(name) is None:
        raise RecipeError(f"{name!r} is not a valid recipe name (lowercase letters, digits, hyphens)")


def _read_yaml(path: Path):
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RecipeError(f"{RECIPE_FILE} is not valid YAML: {exc}") from exc
    except (UnicodeDecodeError, OSError) as exc:
        raise RecipeError(f"{path} could not be read as UTF-8 text: {exc}") from exc


def load_recipe_dir(path: Path, *, guard: bool = True) -> LoadedRecipe:
    """Load and validate one recipe folder (the folder name is the recipe's name)."""
    path = Path(path)
    yaml_path = path / RECIPE_FILE
    if not yaml_path.is_file():
        raise RecipeError(f"{path} has no {RECIPE_FILE}")
    spec = parse_recipe(_read_yaml(yaml_path), path.name)
    prompts: dict[str, str] = {}
    for name in spec.prompt_files():
        p = path / name
        if not p.is_file():
            raise RecipeError(f"recipe {spec.name!r}: prompt file {name} is missing")
        try:
            prompts[name] = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as exc:
            raise RecipeError(f"recipe {spec.name!r}: {name} could not be read as UTF-8 text: {exc}") from exc
        if not prompts[name].strip():
            raise RecipeError(f"recipe {spec.name!r}: prompt file {name} is empty")
    loaded = LoadedRecipe(spec=spec, prompts=prompts, path=path)
    if guard:
        check_version(spec, loaded.prompt_bytes())
    return loaded


def load_recipe(name: str) -> LoadedRecipe:
    check_name(name)
    folder = recipes_dir() / name
    if not folder.is_dir():
        raise RecipeError(f"no preprocess recipe named {name!r} (see `artmind preprocess validate`)")
    return load_recipe_dir(folder)


def recipe_folders() -> list[Path]:
    """Every non-hidden folder under recipes_dir(), by name (valid or not)."""
    root = recipes_dir()
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and not is_scratch(p))


def _travels(root: Path) -> bool:
    import paths

    vault = getattr(paths, "ARTMIND_VAULT_DIR", None)
    return bool(vault) and Path(vault).resolve() in root.resolve().parents


def _stored_yaml(draft: LoadedRecipe, fp: str) -> str:
    """The draft's own text with the `saved` stamp appended, so its comments survive; a draft
    that already carries a stamp is re-dumped without it."""
    text = (draft.path / RECIPE_FILE).read_text(encoding="utf-8")
    if draft.spec.saved is not None:
        text = yaml.safe_dump(draft.spec.definition(), sort_keys=False, allow_unicode=True)
    stamp = yaml.safe_dump({"saved": {"version": draft.spec.version, "fingerprint": fp}}, sort_keys=False)
    return text.rstrip("\n") + "\n\n# Written by `artmind preprocess save`; do not edit.\n" + stamp


def save_recipe(draft_dir: Path, dry_run: bool = False) -> dict:
    """Validate a draft folder, apply the version guard, copy it into recipes_dir().

    If a recipe of that name exists and the fingerprint (definition + prompt files) differs, the
    draft's `version` must be greater; a lower version is refused. No force flag: bump the
    version. A dry run runs every check and reports the `effect`, but writes nothing."""
    draft = load_recipe_dir(Path(draft_dir), guard=False)
    name = draft.spec.name
    root = recipes_dir()
    target = root / name
    recover(target)  # heal a save a crash interrupted, so the guard sees the real saved recipe
    replaced = False
    draft_fp = fingerprint(draft.spec, draft.prompt_bytes())
    if target.is_dir():
        replaced = True
        try:
            existing = load_recipe_dir(target, guard=False)
        except (RecipeError, OSError):
            existing = None  # a broken saved recipe cannot be compared; allow the fix
        if existing is not None and draft.spec.version < existing.spec.version:
            raise RecipeError(f"recipe {name!r}: saving would downgrade version "
                              f"{existing.spec.version} -> {draft.spec.version}")
        if (existing is not None
                and fingerprint(existing.spec, existing.prompt_bytes()) != draft_fp
                and draft.spec.version <= existing.spec.version):
            raise RecipeError(
                f"recipe {name!r} changed (preprocess.yaml or a prompt file) but version "
                f"{draft.spec.version} is not greater than the saved version {existing.spec.version}; "
                f"bump `version` in {RECIPE_FILE}")
    effect = Effect(
        summary=f"{'replace' if replaced else 'save'} preprocess recipe {name!r} at version {draft.spec.version}",
        changes=[Change("preprocess_save", 1, [name])],
        reversible=not replaced,
        undo=None if replaced else f"artmind preprocess delete {name}",
        travels=_travels(root),
        records=[str(target)],
    )
    result = {"saved": name, "version": draft.spec.version, "path": str(target), "replaced": replaced}
    if dry_run:
        return with_effect(result, effect, dry_run=True)
    files: dict[str, str | bytes] = {RECIPE_FILE: _stored_yaml(draft, draft_fp).encode("utf-8")}
    files.update(draft.prompt_bytes())
    try:
        write_dir_atomic(target, files, carry_over=False)
    except OSError as exc:
        raise RecipeError(f"could not save recipe {name!r}: {exc}") from exc
    return with_effect(result, effect)


def delete_recipe(name: str, dry_run: bool = False) -> dict:
    check_name(name)
    target = recipes_dir() / name
    if not target.is_dir():
        raise RecipeError(f"no preprocess recipe named {name!r}")
    effect = Effect(
        summary=f"delete preprocess recipe {name!r} (a domain still bound to it falls back to the raw text)",
        changes=[Change("preprocess_delete", 1, [name])],
        travels=_travels(target.parent),
        records=[str(target)],
    )
    result = {"deleted": name, "path": str(target)}
    if dry_run:
        return with_effect(result, effect, dry_run=True)
    try:
        shutil.rmtree(target)
    except OSError as exc:
        raise RecipeError(f"could not delete recipe {name!r}: {exc}") from exc
    return with_effect(result, effect)

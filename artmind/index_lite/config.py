"""Roots and their validation (spec §3).

`<ARTMIND_HOME>/index_lite.yaml`:

    roots:
      - name: documents
        path: ~/Documents/official
        mode: files            # files | readme | project
        depth: 3               # readme mode: how deep project folders sit
        llm: on                # off = name-only descriptions
        images: off            # on = image content described too
        ignore: ["~$*"]        # added to the mode's default ignores
        max_files: 100         # changed files described per run
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from artmind.vault import MANIFEST, MARKER, find_vault

MODES = ("files", "readme", "project")
CONFIG_NAME = "index_lite.yaml"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_KEYS = {"name", "path", "mode", "depth", "llm", "images", "ignore", "max_files"}
DEFAULT_DEPTH = 3
DEFAULT_MAX_FILES = 100


class ConfigError(ValueError):
    """The config cannot be used as written; the message names the root and the fix."""


@dataclass(frozen=True)
class RootConfig:
    name: str
    path: Path
    mode: str
    depth: int = DEFAULT_DEPTH
    llm: bool = True
    images: bool = False
    ignore: tuple[str, ...] = field(default_factory=tuple)
    max_files: int = DEFAULT_MAX_FILES


def config_path() -> Path:
    """`<ARTMIND_HOME>/index_lite.yaml`; read at call time so tests can repoint it."""
    import paths

    return Path(paths.ARTMIND_HOME) / CONFIG_NAME


def _bool(raw: object, key: str, name: str) -> bool:
    # YAML reads `on`/`off` as booleans already; accept the strings too.
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.lower() in ("on", "off", "true", "false", "yes", "no"):
        return raw.lower() in ("on", "true", "yes")
    raise ConfigError(f"root {name!r}: `{key}` must be on or off, not {raw!r}")


def _int(raw: object, key: str, name: str, low: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < low:
        raise ConfigError(f"root {name!r}: `{key}` must be a whole number of at least {low}, not {raw!r}")
    return raw


def _root(raw: object, index: int) -> RootConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"roots[{index}] must be a mapping with name, path and mode")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.match(name):
        raise ConfigError(
            f"roots[{index}]: `name` must be lowercase letters, digits, '-' or '_' (it becomes Index/<name>/), "
            f"not {name!r}")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise ConfigError(f"root {name!r}: unknown key(s) {', '.join(unknown)}; known: {', '.join(sorted(_KEYS))}")
    mode = raw.get("mode")
    if mode not in MODES:
        raise ConfigError(f"root {name!r}: `mode` must be one of {', '.join(MODES)}, not {mode!r}")
    path = raw.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ConfigError(f"root {name!r}: `path` is required")
    ignore = raw.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(g, str) and g for g in ignore):
        raise ConfigError(f"root {name!r}: `ignore` must be a list of glob strings")
    llm = _bool(raw.get("llm", True), "llm", name)
    images = _bool(raw.get("images", False), "images", name)
    if images and not llm:
        raise ConfigError(f"root {name!r}: `images: on` needs `llm: on` (images are described by a model)")
    return RootConfig(
        name=name,
        path=Path(path).expanduser(),
        mode=mode,
        depth=_int(raw.get("depth", DEFAULT_DEPTH), "depth", name, 1),
        llm=llm,
        images=images,
        ignore=tuple(ignore),
        max_files=_int(raw.get("max_files", DEFAULT_MAX_FILES), "max_files", name, 1),
    )


def parse(text: str) -> list[RootConfig]:
    """Roots from config text; every problem is a `ConfigError` naming the root."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        raise ConfigError(f"{CONFIG_NAME} is not valid YAML{where}: {exc}") from exc
    if data is None:
        return []
    if not isinstance(data, dict) or set(data) - {"roots"}:
        raise ConfigError(f"{CONFIG_NAME} holds one key, `roots`, a list of roots")
    raw_roots = data.get("roots") or []
    if not isinstance(raw_roots, list):
        raise ConfigError(f"{CONFIG_NAME}: `roots` must be a list")
    roots = [_root(r, i) for i, r in enumerate(raw_roots)]
    seen: set[str] = set()
    for r in roots:
        if r.name in seen:
            raise ConfigError(f"root {r.name!r} is named twice; each root needs its own name")
        seen.add(r.name)
    return roots


def load_roots(path: Path | None = None) -> list[RootConfig]:
    """The configured roots; a missing file is no roots."""
    path = path or config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return parse(text)


def inside_vault(root: RootConfig) -> Path | None:
    """The vault a root's path lies inside, or None. A folder inside a vault is a
    `vault.yaml` mapping's job, not an index's."""
    try:
        resolved = root.path.resolve()
    except OSError:
        return None
    return find_vault(resolved)


def validate(roots: list[RootConfig], *, own_vault: Path | None, other_configs: dict[str, list[RootConfig]]) -> list[str]:
    """Problems that `status` refuses (exit 1): a root inside a vault; a root another registered
    vault's config also names (spec §3: one root, one harvesting vault). `other_configs` maps a
    vault name to that vault's roots. Returns the problems; empty means valid."""
    problems = []
    for root in roots:
        vault = inside_vault(root)
        if vault is not None:
            problems.append(
                f"root {root.name!r}: {root.path} is inside the vault {vault}; map that folder in its "
                f"{MARKER}/{MANIFEST} instead of indexing it")
        try:
            mine = root.path.resolve()
        except OSError:
            continue
        for vault_name, theirs in sorted(other_configs.items()):
            for other in theirs:
                try:
                    if other.path.resolve() == mine:
                        problems.append(
                            f"root {root.name!r}: {root.path} is also a root of the vault {vault_name!r} "
                            f"(as {other.name!r}); one root is indexed by one vault -- remove it from one config")
                except OSError:
                    continue
    return problems

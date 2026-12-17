"""The stat walk (spec §5): names, mtimes and sizes only; content is never read here.

A directory holding `.artmind/vault.yaml` is skipped with its whole subtree and counted, so
a root over `~/Documents` never sweeps a vault's notes, data or staging into an index.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from artmind.vault import is_vault

#: Every mode's ignores; a root's `ignore` adds to them. Matched on each path component.
DEFAULT_IGNORES = (
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".DS_Store", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "~$*", ".tmp*", "*.tmp", ".#*", "*.icloud", ".~lock.*",
    "Thumbs.db", "desktop.ini", ".obsidian", ".trash", ".Trash",
)

#: Read directly as text, bounded by the sample cap.
TEXT_SUFFIXES = frozenset({
    ".md", ".markdown", ".txt", ".text", ".rst", ".org", ".json", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".xml", ".tex", ".bib", ".log", ".tsv",
    ".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".go", ".rs", ".rb", ".sh", ".zsh",
    ".sql", ".r", ".c", ".h", ".cpp", ".hpp", ".swift", ".kt", ".scala", ".css", ".scss",
})


@dataclass(frozen=True)
class FileStat:
    rel: str          # posix path relative to the root
    mtime: int        # whole seconds
    size: int


@dataclass
class Walk:
    files: list[FileStat]
    vaults_skipped: list[str]   # relative paths of nested vaults left out


def _ignored(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def walk_files(root: Path, extra_ignores: tuple[str, ...] = ()) -> Walk:
    """Every file under `root`, sorted by relative path, ignores applied on names."""
    patterns = DEFAULT_IGNORES + tuple(extra_ignores)
    files: list[FileStat] = []
    skipped: list[str] = []

    def visit(folder: Path, rel: str) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            if _ignored(entry.name, patterns):
                continue
            child_rel = f"{rel}/{entry.name}" if rel else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if is_vault(Path(entry.path)):
                        skipped.append(child_rel)
                        continue
                    visit(Path(entry.path), child_rel)
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    files.append(FileStat(child_rel, int(st.st_mtime), st.st_size))
            except OSError:
                continue

    if is_vault(root):
        return Walk([], ["."])
    visit(root, "")
    files.sort(key=lambda f: f.rel)
    return Walk(files, skipped)


#: A folder holding one of these is a project in `readme` mode.
PROJECT_MARKERS = ("README.md", "pyproject.toml", "package.json")


def find_readme_folders(root: Path, depth: int, extra_ignores: tuple[str, ...] = ()) -> tuple[list[str], list[str]]:
    """(project folders, nested vaults skipped) for `readme` mode (spec §6): every directory up to
    `depth` levels below `root` whose direct child `README.md`, `pyproject.toml` or `package.json`
    exists. A project folder's own
    subfolders are not searched further: its README is its summary. A folder with no README and
    no project below it within `depth` is still listed when it is a direct child of the root, so
    the index stays complete over the tree's top level."""
    patterns = DEFAULT_IGNORES + tuple(extra_ignores)
    found: list[str] = []
    skipped: list[str] = []

    def visit(folder: Path, rel: str, level: int) -> bool:
        if level > 0 and any((folder / name).is_file() for name in PROJECT_MARKERS):
            found.append(rel)
            return True
        if level >= depth:
            return False
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return False
        any_below = False
        for entry in entries:
            if _ignored(entry.name, patterns) or not entry.is_dir(follow_symlinks=False):
                continue
            child_rel = f"{rel}/{entry.name}" if rel else entry.name
            if is_vault(Path(entry.path)):
                skipped.append(child_rel)
                continue
            below = visit(Path(entry.path), child_rel, level + 1)
            if not below and level == 0:
                found.append(child_rel)   # a top-level folder with no README: a name-only row
            any_below = any_below or below
        return any_below

    visit(root, "", 0)
    return sorted(found), skipped


def project_folders(walk: Walk) -> list[str]:
    """`project` mode's folders (spec §7): the root itself ('.') when it holds files directly,
    plus each direct child directory that contains files."""
    folders: set[str] = set()
    for f in walk.files:
        top = f.rel.split("/", 1)
        folders.add(top[0] if len(top) == 2 else ".")
    return sorted(folders)


def folder_of(rel: str) -> str:
    """The project folder a file belongs to (`project_folders`)."""
    parts = rel.split("/", 1)
    return parts[0] if len(parts) == 2 else "."


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

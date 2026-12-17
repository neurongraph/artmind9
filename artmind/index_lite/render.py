"""`Index/<name>/index.md` (spec §8): the rendering, one document per root."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import PurePosixPath

from artmind.index_lite.sidecar import FileRecord

TITLES = {"files": "Files", "readme": "Projects", "project": "Project folders"}


def _date(mtime: int | None) -> str:
    if not mtime:
        return ""
    return datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%d")


def _cell(text: str | None) -> str:
    return (text or "").replace("|", "/").replace("\n", " ").strip()


def _desc(rec: FileRecord) -> str:
    if rec.description:
        return _cell(rec.description)
    return f"_(name only: {_cell(rec.why) or 'not described'})_"


def _frontmatter(name: str, root_path: str, mode: str, generated_at: str) -> str:
    return (f"---\ntitle: \"Index: {name}\"\nindex_lite_root: \"{root_path}\"\nindex_lite_mode: {mode}\n"
            f"generated_at: \"{generated_at}\"\n---\n\n")


def render_files(name: str, root_path: str, generated_at: str, rows: list[FileRecord]) -> str:
    out = [_frontmatter(name, root_path, "files", generated_at),
           f"# Index: {name}\n\nFiles under `{root_path}`, what each one is, and when it last changed.\n"]
    by_folder: dict[str, list[FileRecord]] = {}
    for rec in rows:
        folder = str(PurePosixPath(rec.path).parent)
        by_folder.setdefault("." if folder == "." else folder, []).append(rec)
    for folder in sorted(by_folder, key=lambda f: ("" if f == "." else f)):
        out.append(f"\n## {'(top level)' if folder == '.' else folder}\n\n| File | Modified | What it is |\n|---|---|---|\n")
        for rec in sorted(by_folder[folder], key=lambda r: r.path):
            out.append(f"| {_cell(PurePosixPath(rec.path).name)} | {_date(rec.mtime)} | {_desc(rec)} |\n")
    if not rows:
        out.append("\n_No files._\n")
    return "".join(out)


def render_readme(name: str, root_path: str, generated_at: str, rows: list[FileRecord]) -> str:
    """`rows`: one per project folder; `path` is the folder, `mtime` the README's."""
    out = [_frontmatter(name, root_path, "readme", generated_at),
           f"# Index: {name}\n\nProjects under `{root_path}`, from each one's own README (or, without one, its pyproject.toml or package.json description).\n\n"
           "| Project | README date | What it is |\n|---|---|---|\n"]
    for rec in sorted(rows, key=lambda r: r.path):
        out.append(f"| {_cell(rec.path)} | {_date(rec.mtime) if rec.source in ('readme', 'manifest') else ''} | {_desc(rec)} |\n")
    if not rows:
        out.append("\n_No projects._\n")
    return "".join(out)


def render_project(name: str, root_path: str, generated_at: str, folders: list[tuple[str, str | None, int | None]]) -> str:
    """`folders`: (folder, its README's `## Summary`, newest file mtime)."""
    out = [_frontmatter(name, root_path, "project", generated_at),
           f"# Index: {name}\n\nProject folders under `{root_path}`, summarised from each folder's README.\n"]
    for folder, summary, mtime in sorted(folders, key=lambda f: ("" if f[0] == "." else f[0])):
        readme = f"{root_path}/README.md" if folder == "." else f"{root_path}/{folder}/README.md"
        title = "(top level)" if folder == "." else folder
        out.append(f"\n## {title}\n\n{summary or '_(no summary yet)_'}\n\n"
                   f"README: `{readme}`" + (f" · last change {_date(mtime)}" if mtime else "") + "\n")
    if not folders:
        out.append("\n_No project folders._\n")
    return "".join(out)

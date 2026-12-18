"""Images embedded in a vault note (spec docs/superpowers/specs/2026-12-18-note-and-html-images-design.md §1).

Pure: reads paths and bytes it is handed, never calls a model, never writes. `find_embeds` finds
`![[x.png]]`, `![[x.png|300]]`, `![[x.png#h]]` and `![alt](x.png)` (percent-decoded) whose suffix is
a standalone image (`ingest.STANDALONE_IMAGE_SUFFIXES`); remote and `data:` links, svg, pdf and
audio are never embeds here. `resolve` tries the path relative to the note, then to the vault root,
then a basename unique in the vault; a path outside the vault, in a hidden folder or missing gives
None. `indexed_body` replaces each resolved embed by a `> [!image] <name>` callout carrying the
description, one `describe` call per image file; an embed with no description stays as written."""

from __future__ import annotations

import glob
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

from artmind.document_identity import compute_content_sha256

_WIKI = re.compile(r"!\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_MD = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
#: Folders never searched for an image: artmind's own, git's, and app config.
_SKIP_DIRS = frozenset({".artmind", ".git", ".obsidian", ".claude", ".opencode", ".pi", ".trash"})


def _suffixes() -> frozenset[str]:
    from artmind.ingest import STANDALONE_IMAGE_SUFFIXES

    return STANDALONE_IMAGE_SUFFIXES


@dataclass(frozen=True)
class Embed:
    start: int
    end: int
    target: str


def find_embeds(body: str) -> list[Embed]:
    found: list[Embed] = []
    suffixes = _suffixes()
    for rx, decode in ((_WIKI, False), (_MD, True)):
        for m in rx.finditer(body):
            target = m.group(1).strip()
            if decode:
                target = unquote(target)
            if "://" in target or target.startswith("data:"):
                continue
            if Path(target).suffix.lower() not in suffixes:
                continue
            found.append(Embed(m.start(), m.end(), target))
    return sorted(found, key=lambda e: e.start)


def _inside(path: Path, vault_root: Path) -> bool:
    try:
        rel = path.resolve().relative_to(vault_root.resolve())
    except (OSError, ValueError):
        return False
    return not any(part in _SKIP_DIRS for part in rel.parts)


def _by_basename(name: str, vault_root: Path) -> list[Path]:
    if not name:
        return []
    return [
        p for p in vault_root.rglob(glob.escape(name))
        if p.is_file() and _inside(p, vault_root)
    ]


def resolve(target: str, note_path: Path, vault_root: Path) -> Path | None:
    for candidate in (Path(note_path).parent / target, Path(vault_root) / target):
        if candidate.is_file() and _inside(candidate, vault_root):
            return candidate.resolve()
    hits = _by_basename(Path(target).name, Path(vault_root))
    return hits[0].resolve() if len(hits) == 1 else None


def resolve_all(body: str, note_path: Path, vault_root: Path) -> dict[str, Path | None]:
    """Each distinct embed target in `body` → its file, or None."""
    out: dict[str, Path | None] = {}
    for e in find_embeds(body):
        if e.target not in out:
            out[e.target] = resolve(e.target, note_path, vault_root)
    return out


def _callout(name: str, description: str) -> str:
    lines = [f"> {line}" if line.strip() else ">" for line in description.strip().splitlines()]
    return f"> [!image] {name}\n" + "\n".join(lines)


def indexed_body(
    body: str, resolved: dict[str, Path | None], describe: Callable[[Path], str | None],
) -> str:
    """`body` with each resolved, described embed replaced by a callout on its own lines, one blank
    line either side; the text around it is kept, and so is the body's trailing newline."""
    descriptions: dict[Path, str | None] = {}
    blocks: list[str] = []
    last = 0
    for e in find_embeds(body):
        path = resolved.get(e.target)
        if path is None:
            continue
        if path not in descriptions:
            descriptions[path] = describe(path)
        description = descriptions[path]
        if not description or not description.strip():
            continue
        blocks.append(body[last:e.start].rstrip())
        blocks.append(_callout(path.name, description))
        last = e.end
        while last < len(body) and body[last] in " \t\r\n":
            last += 1
    if not blocks:
        return body
    rest = body[last:]
    blocks.append(rest)
    out = "\n\n".join(b for b in (x.rstrip("\n") for x in blocks) if b.strip())
    if not rest.strip() and body.endswith("\n"):
        out += "\n"
    elif rest.endswith("\n"):
        out += "\n"
    return out


def content_sha256(body: str, image_shas) -> str:
    """The note's version hash: the plain body hash when it has no image, else body + sorted shas."""
    shas = sorted(set(image_shas))
    if not shas:
        return compute_content_sha256(body)
    joined = body + "\n\0artmind-images:" + ",".join(shas)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()

"""README handling (spec §6, §7): the excerpt `readme` mode reads, and the marker block
`project` mode writes.

The block between the two markers is the only text `project` mode ever writes in a root.
A block the user edited since the last write is never clobbered: the new text goes to
`README (regenerated).md` beside it, with a `_regenerated` pointer in the original.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from artmind import frontmatter
from artmind.index_lite.sidecar import atomic_write_text
from artmind.preprocess.note_output import REGENERATED_FOR_KEY, REGENERATED_KEY, split_note

MARKER_BEGIN = "<!-- artmind:index-lite begin -->"
MARKER_END = "<!-- artmind:index-lite end -->"
README_PROMPT_VERSION = 1
README_NAME = "README.md"
CANDIDATE_NAME = "README (regenerated).md"
STAMP_KEY = "_index_lite"
EXCERPT_CHARS = 600
_MIN_PROSE = 80
SUMMARY_CHARS = 600


# ── readme mode: the excerpt ─────────────────────────────────────────────────


def excerpt(text: str) -> str | None:
    """The first prose block of a README of at least 80 characters, after the frontmatter and
    the first heading, bounded at 600; else the first block at all; None for an empty README."""
    _, _, body = split_note(text)
    blocks = [b.strip() for b in re.split(r"\n\s*\n", body) if b.strip()]
    prose = []
    for block in blocks:
        first = block.lstrip()
        if first.startswith(("#", "```", "<!--", "|", "![", "[![", "---", "===")):
            continue
        if all(ln.lstrip().startswith(("- ", "* ", "+ ")) or re.match(r"\s*\d+\.", ln) for ln in block.splitlines()):
            continue
        prose.append(" ".join(ln.strip() for ln in block.splitlines()))
    chosen = next((p for p in prose if len(p) >= _MIN_PROSE), prose[0] if prose else None)
    if chosen is None:
        return None
    if len(chosen) <= EXCERPT_CHARS:
        return chosen
    cut = chosen[:EXCERPT_CHARS].rsplit(" ", 1)[0]
    return (cut or chosen[:EXCERPT_CHARS]) + "…"


# ── project mode: the marker block ───────────────────────────────────────────


def block_sha(block: str) -> str:
    return hashlib.sha256(block.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def parse_sections(text: str) -> tuple[str, str | None, str]:
    """`(before, block, after)`: `block` is the text between the markers (None when absent);
    `before` keeps the frontmatter."""
    start = text.find(MARKER_BEGIN)
    end = text.find(MARKER_END, start + len(MARKER_BEGIN)) if start >= 0 else -1
    if start < 0 or end < 0:
        return text, None, ""
    return text[:start], text[start + len(MARKER_BEGIN):end].strip("\n"), text[end + len(MARKER_END):]


def wrap(block: str) -> str:
    return f"{MARKER_BEGIN}\n{block.strip()}\n{MARKER_END}"


def summary_of(block: str) -> str | None:
    """The `## Summary` section's text, one paragraph, bounded: the folder's index entry."""
    match = re.search(r"^##\s+Summary\s*$(.*?)(?=^##\s|\Z)", block, re.MULTILINE | re.DOTALL)
    if not match:
        return None
    text = " ".join(ln.strip() for ln in match.group(1).strip().splitlines() if ln.strip())
    if not text:
        return None
    if len(text) <= SUMMARY_CHARS:
        return text
    return text[:SUMMARY_CHARS].rsplit(" ", 1)[0] + "…"


_PROMPT = """You maintain the summary block of a project folder's README.md. Rewrite the block so
it says what the folder holds now.

Folder: {folder}

The current block (empty when there is none yet):
<<<
{current}
>>>

Samples of the folder's files that changed (each may be cut off):
{samples}

Write the new block in markdown, at most 100 lines. The first section must be `## Summary`:
one short paragraph saying what this project is, for whom, and its state. Then `## Contents`:
the main files or subfolders and what each is. Keep facts from the current block that the
samples do not contradict. Write only the block: no markers, no preamble, no code fences."""


def prompt_for(folder: str, current: str | None, samples: list[tuple[str, str]]) -> str:
    rendered = "\n\n".join(f"--- {rel}\n{text}" for rel, text in samples) or "(none could be read)"
    return _PROMPT.format(folder=folder, current=(current or "").strip(), samples=rendered)


def _readme_llm(model: str, prompt: str) -> str | None:
    """The README seam (tests stub it). A failure is None, never an exception."""
    from artmind.extraction import call_llm

    try:
        return call_llm(model, prompt, call_type="index_lite_readme", max_tokens=1500)
    except Exception:
        return None


def clean_block(answer: str | None) -> str | None:
    if not answer:
        return None
    text = answer.strip()
    fence = re.match(r"^```[a-z]*\n(.*)\n```$", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    text = text.replace(MARKER_BEGIN, "").replace(MARKER_END, "").strip()
    if not re.search(r"^##\s+Summary\s*$", text, re.MULTILINE):
        return None
    return "\n".join(text.splitlines()[:100])


@dataclass
class ReadmeOutcome:
    action: str                 # created | inserted | regenerated | unchanged | candidate | refused
    readme: str                 # path relative to the root
    block_sha256: str | None
    candidate: str | None = None
    reason: str | None = None


def plan_action(path: Path, recorded_sha: str | None) -> str:
    """What `write_readme` would do, without writing: created | inserted | regenerated | candidate."""
    if not path.exists():
        return "created"
    text = path.read_text(encoding="utf-8", errors="replace")
    _, block, _ = parse_sections(text)
    if block is None:
        return "inserted"
    return "regenerated" if recorded_sha is not None and block_sha(block) == recorded_sha else "candidate"


def write_readme(folder_path: Path, folder_rel: str, root_name: str, new_block: str,
                 recorded_sha: str | None) -> ReadmeOutcome:
    """Write `new_block` into the folder's README under the four rules of spec §7."""
    path = folder_path / README_NAME
    rel = f"{folder_rel}/{README_NAME}" if folder_rel != "." else README_NAME
    sha = block_sha(new_block)
    stamp = {STAMP_KEY: {"root": root_name, "block_sha256": sha}}
    if not path.exists():
        title = folder_path.name if folder_rel != "." else root_name
        text = frontmatter.set_fields(f"# {title}\n\n{wrap(new_block)}\n", stamp)
        atomic_write_text(path, text)
        return ReadmeOutcome("created", rel, sha)
    raw = path.read_text(encoding="utf-8")
    before, block, after = parse_sections(raw)
    if block is None:
        meta, head, body = split_note(raw)
        if head:
            text = head + f"\n{wrap(new_block)}\n\n" + body.lstrip("\n")
        else:
            text = f"{wrap(new_block)}\n\n{raw}"
        atomic_write_text(path, frontmatter.set_fields(text, stamp))
        return ReadmeOutcome("inserted", rel, sha)
    current = block_sha(block)
    if current == sha:
        return ReadmeOutcome("unchanged", rel, sha)
    if recorded_sha is not None and current == recorded_sha:
        text = before + wrap(new_block) + after
        text = frontmatter.set_fields(text, stamp)
        text = frontmatter.remove_fields(text, [REGENERATED_KEY])
        atomic_write_text(path, text)
        candidate = folder_path / CANDIDATE_NAME
        if candidate.exists():
            candidate.unlink()
        return ReadmeOutcome("regenerated", rel, sha)
    # Edited by hand since our last write: never clobber.
    cand_rel = f"{folder_rel}/{CANDIDATE_NAME}" if folder_rel != "." else CANDIDATE_NAME
    candidate = folder_path / CANDIDATE_NAME
    cand_text = frontmatter.set_fields(
        f"{wrap(new_block)}\n",
        {REGENERATED_FOR_KEY: f"[[{README_NAME[:-3]}]]", STAMP_KEY: {"root": root_name, "block_sha256": sha}})
    atomic_write_text(candidate, cand_text)
    pointer = frontmatter.set_fields(raw, {REGENERATED_KEY: f"[[{CANDIDATE_NAME[:-3]}]]"})
    if pointer != raw:
        atomic_write_text(path, pointer)
    return ReadmeOutcome("candidate", rel, recorded_sha, candidate=cand_rel,
                         reason=f"{rel}'s index-lite block was edited by hand; the new block is in {cand_rel}")

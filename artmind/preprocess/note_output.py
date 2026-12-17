"""Path 3 (spec 2026-12-05 §13): a binary's prepared text written into the vault as a note.

The note is the user's once written. artmind rewrites it only while its body is still exactly
what artmind wrote (`_prepared_sha256`); otherwise a regenerated copy goes to `_Inbox/` as a
candidate and the note gets one frontmatter pointer to it. A file at the target that this binary
did not write is never touched. Frontmatter edits go through `artmind.frontmatter`, which changes
no byte it was not asked to.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from artmind import frontmatter

SOURCE_KEY = "_source"
SOURCE_SHA_KEY = "_source_sha256"
RECIPE_KEY = "_recipe"
PREPARED_KEY = "_prepared_sha256"
REGENERATED_KEY = "_regenerated"
REGENERATED_FOR_KEY = "_regenerated_for"
INBOX = "_Inbox"
CANDIDATE_SUFFIX = " (regenerated)"
MAX_NUMBERED = 20


@dataclass(frozen=True)
class NoteOutcome:
    """What writing a binary's note did. `action`: written | regenerated | unchanged |
    candidate | refused. Paths are vault-relative (posix)."""

    action: str
    note: str
    candidate: str | None = None
    reason: str | None = None
    #: The name the binding asked for, when a file of the user's sat there and the note was
    #: written beside it as `<stem>~N`.
    numbered_from: str | None = None

    def to_json(self) -> dict:
        out = {"note": self.note, "note_action": self.action}
        if self.numbered_from:
            out["numbered_from"] = self.numbered_from
        if self.candidate:
            out["candidate"] = self.candidate
        if self.reason:
            out["reason"] = self.reason
        return out


def render_target(template: str, source_rel: str) -> str:
    """The note's vault path for a binary at `source_rel`: `{dir}` is the binary's folder,
    `{stem}` its file stem. Refuses a result outside the vault."""
    src = PurePosixPath(source_rel)
    folder = "" if str(src.parent) == "." else str(src.parent)
    rendered = template.replace("{dir}", folder).replace("{stem}", src.stem)
    parts = [p for p in rendered.split("/") if p not in ("", ".")]
    if not parts or ".." in parts or template.startswith("/"):
        raise ValueError(f"note path {rendered!r} from {template!r} is not inside the vault")
    return "/".join(parts)


def body_sha(body: str) -> str:
    """Hash of a note body as compared for edits: trailing whitespace ignored, line endings
    normalised, so an editor's final newline is not an edit."""
    norm = body.replace("\r\n", "\n").rstrip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def note_body(source_name: str, prepared: str) -> str:
    return f"![[{source_name}]]\n\n{prepared.strip()}\n"


def split_note(text: str) -> tuple[dict, str, str]:
    """`(frontmatter dict, text up to and including the closing ---, body)`."""
    parts = frontmatter._split(text)
    if parts is None:
        return {}, "", text
    head, block, tail = parts
    closing_end = tail.find("\n")
    closing = tail if closing_end == -1 else tail[:closing_end + 1]
    meta = frontmatter._load(block)
    return (meta if isinstance(meta, dict) else {}), head + block + closing, tail[len(closing):]


def _wikilink(rel: str) -> str:
    return f"[[{rel[:-3] if rel.endswith('.md') else rel}]]"


def _target_of(link) -> str | None:
    if not isinstance(link, str) or not link.startswith("[[") or not link.endswith("]]"):
        return None
    return link[2:-2] + ".md"


def candidate_path(note_rel: str) -> str:
    return f"{INBOX}/{PurePosixPath(note_rel).stem}{CANDIDATE_SUFFIX}.md"


def _write(vault: Path, rel: str, text: str) -> None:
    from artmind.vault import note_scratch_dir

    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    frontmatter.write_note(path, text, scratch_dir=note_scratch_dir(vault))


def numbered(note_rel: str, n: int) -> str:
    """`<dir>/<stem>~N.md` beside `note_rel` (N = 0 is `note_rel` itself)."""
    if n == 0:
        return note_rel
    p = PurePosixPath(note_rel)
    return str(p.with_name(f"{p.stem}~{n}{p.suffix}"))


def _written_from(path: Path, source_rel: str) -> bool:
    try:
        meta, _, _ = split_note(frontmatter.read_note(path))
    except (OSError, UnicodeDecodeError):
        return False
    return meta.get(SOURCE_KEY) == source_rel


def _pick_slot(vault: Path, note_rel: str, source_rel: str) -> tuple[str | None, bool]:
    """Where this source's note goes: `(path, free)`. A note already written from this source
    (the plain name or a `~N` one) is found again; otherwise the first free name, so a file the
    user wrote at the target is never touched and the output lands beside it as `~1`, `~2`..."""
    first_free = None
    for n in range(MAX_NUMBERED + 1):
        cand = numbered(note_rel, n)
        path = vault / cand
        if not path.exists():
            if first_free is None:
                first_free = cand
            continue
        if _written_from(path, source_rel):
            return cand, False
    return first_free, first_free is not None


def write_note_output(
    vault: Path, *, source_rel: str, source_sha256: str, recipe_label: str, prepared: str, template: str,
) -> NoteOutcome:
    """Write, regenerate or leave the note for the binary at `source_rel` (§13.4-§13.6)."""
    vault = Path(vault)
    note_rel = render_target(template, source_rel)
    body = note_body(PurePosixPath(source_rel).name, prepared)
    stamp = {SOURCE_KEY: source_rel, SOURCE_SHA_KEY: source_sha256, RECIPE_KEY: recipe_label,
             PREPARED_KEY: body_sha(body)}
    wanted = note_rel
    note_rel, free = _pick_slot(vault, note_rel, source_rel)
    if note_rel is None:
        return NoteOutcome("refused", wanted, reason=(
            f"{wanted} and its {MAX_NUMBERED} numbered neighbours exist and none was written from "
            f"{source_rel}; move some of them or set another `to` in the binding"))
    path = vault / note_rel
    if free:
        _write(vault, note_rel, frontmatter.set_fields(body, stamp))
        return NoteOutcome("written", note_rel, numbered_from=wanted if note_rel != wanted else None)

    raw = frontmatter.read_note(path)
    meta, head, existing_body = split_note(raw)

    if meta.get(PREPARED_KEY) == stamp[PREPARED_KEY]:
        # The text artmind would write is what it wrote last time: nothing to do but keep the
        # source/recipe stamp current and drop a pointer to a candidate that is gone.
        new = frontmatter.set_fields(raw, {SOURCE_SHA_KEY: source_sha256, RECIPE_KEY: recipe_label})
        new = _without_stale_pointer(vault, new, meta)
        if new != raw:
            _write(vault, note_rel, new)
        return NoteOutcome("unchanged", note_rel)

    if body_sha(existing_body) == meta.get(PREPARED_KEY):
        # Unedited since artmind wrote it: regenerate in place, every other key kept.
        new = frontmatter.set_fields(head + body, stamp)
        new = frontmatter.remove_fields(new, [REGENERATED_KEY])
        _write(vault, note_rel, new)
        cand = vault / candidate_path(note_rel)
        if cand.exists() and _is_candidate_for(cand, note_rel):
            cand.unlink()
        return NoteOutcome("regenerated", note_rel)

    # Edited: leave the note's body alone; the new text goes to _Inbox/ for the user to merge.
    cand_rel = candidate_path(note_rel)
    cand = vault / cand_rel
    if cand.exists() and not _is_candidate_for(cand, note_rel):
        return NoteOutcome("refused", note_rel, reason=(
            f"{note_rel} was edited, and {cand_rel} exists but is not its candidate; move that file"))
    cand_text = frontmatter.set_fields(body, {
        REGENERATED_FOR_KEY: _wikilink(note_rel), SOURCE_KEY: source_rel,
        SOURCE_SHA_KEY: source_sha256, RECIPE_KEY: recipe_label,
    })
    _write(vault, cand_rel, cand_text)
    pointer = frontmatter.set_fields(raw, {REGENERATED_KEY: _wikilink(cand_rel)})
    if pointer != raw:
        _write(vault, note_rel, pointer)
    return NoteOutcome("candidate", note_rel, candidate=cand_rel)


def _is_candidate_for(path: Path, note_rel: str) -> bool:
    try:
        meta, _, _ = split_note(frontmatter.read_note(path))
    except (OSError, UnicodeDecodeError):
        return False
    return meta.get(REGENERATED_FOR_KEY) == _wikilink(note_rel)


def _without_stale_pointer(vault: Path, text: str, meta: dict) -> str:
    target = _target_of(meta.get(REGENERATED_KEY))
    if target is not None and not (vault / target).exists():
        return frontmatter.remove_fields(text, [REGENERATED_KEY])
    return text


def clear_stale_pointer(vault: Path, note: Path) -> bool:
    """Remove a note's `_regenerated` pointer when its `_Inbox/` candidate is gone (the user
    merged and deleted it). True when the note was rewritten. Frontmatter only."""
    try:
        raw = frontmatter.read_note(note)
    except (OSError, UnicodeDecodeError):
        return False
    meta, _, _ = split_note(raw)
    if REGENERATED_KEY not in meta:
        return False
    new = _without_stale_pointer(Path(vault), raw, meta)
    if new == raw:
        return False
    from artmind.vault import note_scratch_dir

    frontmatter.write_note(note, new, scratch_dir=note_scratch_dir(vault))
    return True


def is_candidate(meta: dict) -> bool:
    """A file path 3 wrote to `_Inbox/` for the user to merge: never ingested, even when named."""
    return REGENERATED_FOR_KEY in (meta or {})

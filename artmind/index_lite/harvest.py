"""Harvest (spec §9): stamped baseline notes in a `project` root, routed into the vault.

Deterministic, no LLM. A note carries `_baseline_for` (its vault-relative target) and
`_baseline_project`. Routing, by where the note lives in the vault now (the target, else its
`_Inbox/` copy):

- nowhere yet → copied to `_Inbox/<stem>.md` (the user files it by moving it);
- unedited since the last harvest (body sha equals the one recorded) → updated in place;
- edited since → `_Inbox/<stem> (regenerated).md` with `note_output`'s `_regenerated_for`
  key and a `_regenerated` pointer on the note, so the existing ingest guard never ingests
  the candidate;
- source unchanged since the last harvest → nothing.

Reading the stamped notes' frontmatter is a local read; the dry run does it too (it makes
no LLM call and writes nothing).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from artmind import frontmatter
from artmind.index_lite.walk import FileStat, sha256_file
from artmind.preprocess import note_output
from artmind.preprocess.note_output import (
    INBOX,
    REGENERATED_FOR_KEY,
    REGENERATED_KEY,
    _wikilink,
    body_sha,
    candidate_path,
    split_note,
)

FOR_KEY = "_baseline_for"
PROJECT_KEY = "_baseline_project"


@dataclass
class HarvestItem:
    source: str                 # relative to the root
    target: str                 # vault-relative
    action: str                 # inbox | update | candidate | skip | refused
    dest: str | None = None     # the vault file written
    reason: str | None = None
    sha256: str | None = None   # the source's
    body_sha256: str | None = None
    mtime: int | None = None
    size: int | None = None


@dataclass
class HarvestPlan:
    items: list[HarvestItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def pending(self) -> list[HarvestItem]:
        return [i for i in self.items if i.action in ("inbox", "update", "candidate")]


def _safe_target(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or raw.startswith(("/", "~")) or "\\" in raw:
        return None
    parts = [p for p in PurePosixPath(raw.strip()).parts if p not in ("", ".")]
    if not parts or ".." in parts or parts[0] in (".artmind", ".git", INBOX):
        return None
    rel = "/".join(parts)
    return rel if rel.endswith(".md") else rel + ".md"


def _inbox_rel(target: str) -> str:
    return f"{INBOX}/{PurePosixPath(target).name}"


def _current_body_sha(path: Path) -> str | None:
    try:
        return body_sha(split_note(frontmatter.read_note(path))[2])
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def plan(root_path: Path, files: list[FileStat], vault: Path, records: dict[str, dict], *,
         dry_run: bool = False) -> HarvestPlan:
    """What a harvest would do for the `.md` files of a walk, writing nothing. On a dry run a
    stamped note is read for its frontmatter only and never hashed: a note the sidecar already
    records at the same mtime and size is unchanged, any other is planned."""
    out = HarvestPlan()
    for stat in files:
        if not stat.rel.endswith(".md"):
            continue
        path = root_path / stat.rel
        try:
            text = frontmatter.read_note(path)
        except (OSError, UnicodeDecodeError):
            continue
        meta, _, body = split_note(text)
        if FOR_KEY not in meta:
            continue
        unknown = sorted(k for k in meta if k.startswith("_baseline_") and k not in (FOR_KEY, PROJECT_KEY))
        if unknown:
            out.warnings.append(f"{stat.rel}: unknown stamp(s) {', '.join(unknown)} ignored")
        target = _safe_target(meta.get(FOR_KEY))
        if target is None:
            out.items.append(HarvestItem(stat.rel, str(meta.get(FOR_KEY)), "refused", reason=(
                f"{stat.rel}: `{FOR_KEY}` must be a path inside the vault, not {meta.get(FOR_KEY)!r}")))
            out.warnings.append(out.items[-1].reason)
            continue
        record = records.get(stat.rel) or {}
        if dry_run:
            sha = None
            same = record.get("mtime") == stat.mtime and record.get("size") == stat.size
        else:
            sha = sha256_file(path)
            same = record.get("sha256") == sha
        item = HarvestItem(stat.rel, target, "skip", sha256=sha, body_sha256=body_sha(body),
                           mtime=stat.mtime, size=stat.size)
        if same and record.get("target") == target:
            out.items.append(item)
            continue
        target_path, inbox = vault / target, vault / _inbox_rel(target)
        lives = target_path if target_path.exists() else inbox if inbox.exists() else None
        if lives is None:
            item.action, item.dest = "inbox", _inbox_rel(target)
        elif record.get("body_sha256") is not None and _current_body_sha(lives) == record["body_sha256"]:
            item.action, item.dest = "update", str(lives.relative_to(vault))
        else:
            item.action, item.dest = "candidate", candidate_path(str(lives.relative_to(vault)))
            item.reason = f"{lives.relative_to(vault)} was edited since the last harvest; the new note is in {item.dest}"
            out.warnings.append(item.reason)
        out.items.append(item)
    return out


def apply(root_path: Path, vault: Path, harvest_plan: HarvestPlan, records: dict[str, dict]) -> None:
    """Carry out a plan; `records` (the sidecar's harvest list, by source) is updated in place."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for item in harvest_plan.pending:
        text = frontmatter.read_note(root_path / item.source)
        if item.action in ("inbox", "update"):
            note_output._write(vault, item.dest, text)
        else:
            lives_rel = item.target if (vault / item.target).exists() else _inbox_rel(item.target)
            note_output._write(vault, item.dest, frontmatter.set_fields(text, {REGENERATED_FOR_KEY: _wikilink(lives_rel)}))
            raw = frontmatter.read_note(vault / lives_rel)
            pointer = frontmatter.set_fields(raw, {REGENERATED_KEY: _wikilink(item.dest)})
            if pointer != raw:
                note_output._write(vault, lives_rel, pointer)
        records[item.source] = {
            "source": item.source, "sha256": item.sha256, "mtime": item.mtime, "size": item.size,
            "target": item.target,
            # A candidate does not replace the note: the edit check keeps the last body we wrote.
            "body_sha256": item.body_sha256 if item.action != "candidate" else (records.get(item.source) or {}).get("body_sha256"),
            "harvested_at": now,
        }

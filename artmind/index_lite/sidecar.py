"""The sidecar (spec §4): `Index/<name>/index.sidecar.yaml`, and the two-step change check.

mtime and size equal to the sidecar → unchanged, nothing is read. Either differs → the file
is hashed: an equal sha is a cloud-sync touch (the sidecar's mtime is updated, the
description kept); a different sha is a real change.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from artmind.index_lite.walk import FileStat

SIDECAR_NAME = "index.sidecar.yaml"
INDEX_NAME = "index.md"


#: `why` of a row whose description call failed; the next run retries it.
CALL_FAILED = "the description call failed"
#: Prefix of a name-only reason that is a reader's failure (`convert.READER_FAILED`).
READER_FAILED = "could not be read"
#: `source` of a row that failed for a passing reason (a read timeout from a cloud drive, a
#: docling timeout, a failed model call): retried by the next runs up to `MAX_ATTEMPTS`
#: times while the file is unchanged, then left until `--retryFailed` or a change.
FAILED = "failed"
MAX_ATTEMPTS = 3


@dataclass
class FileRecord:
    path: str
    mtime: int
    size: int
    sha256: str | None = None
    description: str | None = None
    #: How the description was made: llm | readme | manifest | name-only (and why, in `why`).
    source: str | None = None
    why: str | None = None
    attempts: int | None = None     # `source: failed` rows: how many runs tried it
    reader: int | None = None       # name-only rows a reader failed on: `convert.READER_VERSION` then

    @property
    def failed(self) -> bool:
        return self.source == FAILED or self.why == CALL_FAILED

    def to_yaml(self) -> dict:
        out = {"path": self.path, "mtime": self.mtime, "size": self.size}
        for key in ("sha256", "description", "source", "why", "attempts", "reader"):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out


@dataclass
class Sidecar:
    root: str = ""
    mode: str = ""
    generated_at: str | None = None
    files: dict[str, FileRecord] = field(default_factory=dict)
    readmes: dict[str, dict] = field(default_factory=dict)     # folder → {path, block_sha256}
    harvest: dict[str, dict] = field(default_factory=dict)     # source rel → {source, sha256, target, harvested_at}

    def to_yaml(self) -> dict:
        return {
            "root": self.root,
            "mode": self.mode,
            "generated_at": self.generated_at,
            "files": [self.files[k].to_yaml() for k in sorted(self.files)],
            "readmes": [{"folder": k, **self.readmes[k]} for k in sorted(self.readmes)],
            "harvest": [self.harvest[k] for k in sorted(self.harvest)],
        }


def load(path: Path) -> Sidecar:
    """The sidecar at `path`; missing or unreadable → empty (a full re-read, never a crash)."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return Sidecar()
    if not isinstance(data, dict):
        return Sidecar()
    files = {}
    for row in data.get("files") or []:
        try:
            rec = FileRecord(path=str(row["path"]), mtime=int(row["mtime"]), size=int(row["size"]),
                             sha256=row.get("sha256"), description=row.get("description"),
                             source=row.get("source"), why=row.get("why"),
                             attempts=int(row["attempts"]) if row.get("attempts") is not None else None,
                             reader=int(row["reader"]) if row.get("reader") is not None else None)
        except (KeyError, TypeError, ValueError):
            continue
        files[rec.path] = rec
    readmes = {}
    for row in data.get("readmes") or []:
        if isinstance(row, dict) and isinstance(row.get("folder"), str):
            readmes[row["folder"]] = {k: v for k, v in row.items() if k != "folder"}
    harvest = {}
    for row in data.get("harvest") or []:
        if isinstance(row, dict) and isinstance(row.get("source"), str):
            harvest[row["source"]] = dict(row)
    return Sidecar(root=str(data.get("root") or ""), mode=str(data.get("mode") or ""),
                   generated_at=data.get("generated_at"), files=files, readmes=readmes, harvest=harvest)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(path: Path, sidecar: Sidecar) -> None:
    header = ("# Written by `artmind index-lite run`: what this index covers, and the change check's\n"
              "# snapshot. Do not edit; delete it to make the next run re-read every file.\n")
    atomic_write_text(path, header + yaml.safe_dump(sidecar.to_yaml(), sort_keys=False, allow_unicode=True))


@dataclass
class Classified:
    unchanged: list[FileRecord] = field(default_factory=list)
    touched: list[FileRecord] = field(default_factory=list)    # mtime/size moved, same content
    changed: list[FileStat] = field(default_factory=list)      # content differs from the record
    new: list[FileStat] = field(default_factory=list)
    gone: list[FileRecord] = field(default_factory=list)
    #: sha of each changed/new file, filled only when hashing was allowed.
    shas: dict[str, str] = field(default_factory=dict)

    @property
    def to_read(self) -> list[FileStat]:
        return self.changed + self.new


def classify(walked: list[FileStat], sidecar: Sidecar, *, sha_of: Callable[[str], str | None] | None,
             retry_failed: bool = False, readable: Callable[[str], bool] | None = None,
             reader_version: int | None = None) -> Classified:
    """Compare a walk with the sidecar. `sha_of(rel)` hashes a file (None when it cannot be
    read: a change, read again); `None` (the dry run: no content reads, spec R7) treats every
    mtime/size difference as a change. A failed row of an unchanged file is read again while it
    has attempts left (`MAX_ATTEMPTS`), or always with `retry_failed`. A name-only row that was
    never read (no sha: its kind had no reader) is read again once `readable(rel)` says it can be
    (LibreOffice installed, a new reader, `images: on`). A row a reader failed on ("could not
    be read") is read again once `reader_version` is past the one it records (a reader fix)."""
    out = Classified()
    seen = set()
    for stat in walked:
        seen.add(stat.rel)
        rec = sidecar.files.get(stat.rel)
        if rec is None:
            out.new.append(stat)
            continue
        same = rec.mtime == stat.mtime and rec.size == stat.size
        if rec.source == "name-only" and rec.sha256 is None and readable is not None and readable(stat.rel):
            out.changed.append(stat)   # listed by name for want of a reader; there is one now
            continue
        if (reader_version is not None and rec.source == "name-only" and (rec.why or "").startswith(READER_FAILED)
                and (rec.reader or 1) < reader_version):
            out.changed.append(stat)   # a reader fix since: try it again
            continue
        if rec.failed and (retry_failed or not same or (rec.attempts or 1) < MAX_ATTEMPTS):
            out.changed.append(stat)   # it failed last time: try again
            continue
        if same:
            out.unchanged.append(rec)
            continue
        if sha_of is None or rec.sha256 is None:
            out.changed.append(stat)
            continue
        sha = sha_of(stat.rel)
        if sha is None:
            out.changed.append(stat)
            continue
        if sha == rec.sha256:
            out.touched.append(FileRecord(stat.rel, stat.mtime, stat.size, sha, rec.description, rec.source, rec.why))
        else:
            out.shas[stat.rel] = sha
            out.changed.append(stat)
    out.gone = [rec for rel, rec in sorted(sidecar.files.items()) if rel not in seen]
    return out

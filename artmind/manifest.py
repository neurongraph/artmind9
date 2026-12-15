"""The ingest manifest — `.artmind/vault.yaml` (docs/vault.md).

`_meta/schema_mapping.md` in the banking corpus was this feature written as
prose: a table of which schema governs which folder, executed by hand as one
`ingest sync` per folder. Here it is configuration, and it does two jobs:

1. **Which domain** governs a path's extraction.
2. **Whether to ingest the path at all.** An unmapped path is never ingested,
   so an `attachments/` folder needs no separate ignore mechanism, and an
   unmapped `Inbox/` becomes a drafting area where *moving* a note into a
   mapped folder is what says "this is ready".

Separate from `artmind/vault.py` because that module must stay stdlib-only —
`paths.py` imports it at module load for every command. This one needs yaml and
is imported only by ingestion paths, which already pay for it.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from artmind.vault import MANIFEST, MARKER

# Only `manual` is acted on today. The others are accepted and validated so a
# manifest written for a later artmind does not fail to parse, but nothing
# schedules or hooks anything yet (see the triggers plan).
VALID_TRIGGERS = ("manual", "commit", "schedule")


class ManifestError(Exception):
    """`.artmind/vault.yaml` is unreadable, malformed, or self-contradictory."""


@dataclass(frozen=True)
class Mapping:
    """One `path` glob and the `domain` that governs everything matching it."""

    path: str
    domain: str

    def matches(self, relpath: str) -> bool:
        """Does this mapping cover `relpath` (vault-relative, posix)?

        `PurePath.full_match` gives real recursive-glob semantics, so
        `policies/**` covers `policies/a.md` and `policies/sub/b.md` alike.
        """
        return PurePosixPath(relpath).full_match(self.path)


@dataclass(frozen=True)
class Manifest:
    trigger: str = "manual"
    mappings: list[Mapping] = field(default_factory=list)

    def domain_for(self, relpath: str) -> str | None:
        """The domain governing `relpath`, or None when nothing maps it.

        **First match wins**, in the order written, so the manifest reads
        top-down like a routing table and a specific rule can be placed above a
        general one.
        """
        for mapping in self.mappings:
            if mapping.matches(relpath):
                return mapping.domain
        return None

    def domain_for_path(self, path: "Path | str", vault_root: "Path | str | None") -> str | None:
        """The domain governing a file, from its filesystem path.

        The one place a path becomes a vault-relative key: `None` when there is
        no vault, or the file lies outside it (the manifest says nothing about
        such a file), or no mapping covers it. Callers add their own fallback
        (`--domain`, the job's domain); frontmatter and `--setDomain` are applied
        later, in `ingest.ingest_file`.
        """
        if vault_root is None:
            return None
        try:
            rel = Path(path).resolve().relative_to(Path(vault_root)).as_posix()
        except ValueError:
            return None
        return self.domain_for(rel)

    def should_ingest(self, relpath: str) -> bool:
        """Whether `relpath` is ingested at all.

        A manifest with NO mappings maps nothing and therefore filters nothing —
        a vault that has not configured mappings behaves exactly as before this
        feature, rather than suddenly ingesting zero files.
        """
        if not self.mappings:
            return True
        return self.domain_for(relpath) is not None


def validate_domains(vault_manifest: "Manifest | None", available: "set[str] | list[str]") -> None:
    """Every domain a mapping names must exist.

    Checked once up front rather than failing partway through a batch -- or,
    worse, per file at extraction time long after the command returned success.

    Neutral about how the failure is surfaced, like `filter_for_ingest`: the CLI
    turns this into a `ClickException` and the admin console into an HTTP 400,
    so all three ingestion entry points enforce the same rule from one
    implementation.
    """
    if vault_manifest is None:
        return
    known = set(available)
    unknown = sorted({m.domain for m in vault_manifest.mappings if m.domain not in known})
    if unknown:
        raise ManifestError(
            f"Manifest maps to unknown domain(s): {', '.join(unknown)}. "
            "Run 'artmind domains list' to see available domains."
        )


def filter_for_ingest(
    vault_root: "Path | None", path: Path, files: "list[Path]"
) -> "tuple[Manifest | None, list[Path], int]":
    """Load the vault manifest and drop files no mapping covers.

    Filtering applies to a directory WALK only -- naming a file is an
    explicit request and is always honoured, mapped or not. Returns the
    manifest (``None`` outside a vault), the files to actually ingest, and
    how many were skipped by the filter.

    Shared by every surface that can trigger ingestion (the CLI's `ingest
    sync`/`async` and the admin console's `/api/ingest`) so "an unmapped path
    is never ingested" (docs/vault.md) can't drift true on one and false on
    another. Each caller translates a `ManifestError` into its own error type
    (`click.ClickException` for the CLI, `HTTPException` for the admin API).
    """
    if vault_root is None:
        return None, files, 0
    vault_manifest = load(vault_root)

    if not path.is_dir():
        return vault_manifest, files, 0

    kept, skipped = [], 0
    for f in files:
        try:
            rel = f.resolve().relative_to(vault_root).as_posix()
        except ValueError:
            kept.append(f)  # outside the vault; the manifest says nothing
            continue
        if vault_manifest.should_ingest(rel):
            kept.append(f)
        else:
            skipped += 1
    return vault_manifest, kept, skipped


def load(vault_root: Path) -> Manifest:
    """Read `<vault_root>/.artmind/vault.yaml`.

    A missing manifest is the normal state for a vault created before this
    feature, or one being initialised — never an error.
    """
    path = Path(vault_root) / MARKER / MANIFEST
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return Manifest()

    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise ManifestError(f"{path}: not valid YAML -- {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path}: expected a mapping at the top level")

    ingest = data.get("ingest") or {}
    if not isinstance(ingest, dict):
        raise ManifestError(f"{path}: 'ingest' must be a mapping, got {type(ingest).__name__}")

    trigger = ingest.get("trigger", "manual")
    if trigger not in VALID_TRIGGERS:
        raise ManifestError(
            f"{path}: unknown ingest trigger {trigger!r}. "
            f"Choose from: {', '.join(VALID_TRIGGERS)}."
        )

    raw_mappings = ingest.get("mappings") or []
    if not isinstance(raw_mappings, list):
        raise ManifestError(f"{path}: 'ingest.mappings' must be a list")

    mappings: list[Mapping] = []
    for index, entry in enumerate(raw_mappings):
        if not isinstance(entry, dict):
            raise ManifestError(f"{path}: ingest.mappings[{index}] must be a mapping")
        if not entry.get("path"):
            raise ManifestError(f"{path}: ingest.mappings[{index}] is missing 'path'")
        if not entry.get("domain"):
            raise ManifestError(
                f"{path}: ingest.mappings[{index}] ({entry['path']}) is missing 'domain'"
            )
        mappings.append(Mapping(path=str(entry["path"]), domain=str(entry["domain"])))

    return Manifest(trigger=trigger, mappings=mappings)


# ── vault_id (spec 2026-09-26 §6 A2) ─────────────────────────────────────────

#: Appended to vault.yaml by `ensure_vault_id` -- as text, so the user's own
#: comments, mappings and layout are never re-serialised. Quoted, so YAML can
#: never read the id as a number.
_VAULT_ID_BLOCK = """
# Names this vault in the graph's `vault sync` bookmark, so two vaults that
# share one Neo4j never share a bookmark. Minted once by `artmind init` and
# committed: every clone of this vault carries the same value. Do not edit it,
# and do not copy it into another vault.
vault_id: "{vault_id}"
"""


_NARRATOR_BLOCK = """
# The person "I", "me" and "my" refer to in this vault's first-person documents (`vault new
# --narrator`). Ingest sets it as the narrator of a domain whose schema declares one.
narrator: {name}
"""


def _read_yaml_dict(path: Path) -> dict | None:
    """vault.yaml parsed, `{}` when empty, None when absent."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise ManifestError(f"{path}: not valid YAML -- {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path}: expected a mapping at the top level")
    return data


def read_vault_id(vault_root: Path) -> str | None:
    """This vault's `vault_id`, or None when vault.yaml has none yet (a vault
    initialised before `vault sync` kept its bookmark in the graph)."""
    data = _read_yaml_dict(Path(vault_root) / MARKER / MANIFEST)
    if not data or data.get("vault_id") in (None, ""):
        return None
    return str(data["vault_id"])


def ensure_vault_id(vault_root: Path) -> tuple[str, bool]:
    """`(vault_id, minted)`. Mints a new id into vault.yaml only when it has
    none, by appending one block to the end of the file -- nothing else in
    the file changes. Idempotent: an existing id is returned as-is.

    A `vault_id:` key that is present but empty is refused rather than
    overwritten: appending a second key would leave YAML's duplicate-key
    behaviour to decide which one counts."""
    path = Path(vault_root) / MARKER / MANIFEST
    data = _read_yaml_dict(path)
    if data and "vault_id" in data:
        if data["vault_id"] in (None, ""):
            raise ManifestError(
                f"{path}: 'vault_id' is present but empty -- delete that line and re-run "
                "`artmind init` to mint one, or restore the value another clone of this vault has"
            )
        return str(data["vault_id"]), False
    vault_id = str(uuid.uuid4())
    raw = path.read_text(encoding="utf-8") if path.is_file() else ""
    raw = _strip_trailing_document_end_marker(raw)
    if raw and not raw.endswith("\n"):
        raw += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw + _VAULT_ID_BLOCK.format(vault_id=vault_id), encoding="utf-8")
    return vault_id, True


def read_narrator(vault_root: Path) -> str | None:
    """The narrator's name `vault new --narrator` put in vault.yaml, or None. Never raises."""
    try:
        data = _read_yaml_dict(Path(vault_root) / MARKER / MANIFEST)
    except ManifestError:
        return None
    value = (data or {}).get("narrator")
    return " ".join(value.split()) if isinstance(value, str) and value.strip() else None


def write_narrator(vault_root: Path, name: str) -> bool:
    """Append `narrator: NAME` to vault.yaml unless it has one (as text, like `ensure_vault_id`,
    so the user's comments and layout stay). True when written."""
    path = Path(vault_root) / MARKER / MANIFEST
    data = _read_yaml_dict(path)
    if data and "narrator" in data:
        return False
    raw = _strip_trailing_document_end_marker(path.read_text(encoding="utf-8")) if path.is_file() else ""
    if raw and not raw.endswith("\n"):
        raw += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw + _NARRATOR_BLOCK.format(name=json.dumps(" ".join(name.split()))), encoding="utf-8")
    return True


def _strip_trailing_document_end_marker(raw: str) -> str:
    """Drop a trailing YAML document-end marker line (`...`) so the
    `vault_id` block appended after it stays part of the same document.

    `...` on its own line is valid YAML that closes the current document;
    appending more text after it starts a *new* document, and a bare
    `vault_id: "..."` mapping is not a valid document on its own -- that is
    the exact defect this guards against. The marker only closes out
    whatever preceded it, so dropping it before appending `vault_id:` (a
    continuation of the same top-level mapping) preserves the file's
    meaning while keeping the result parseable. Trailing blank lines after
    the marker are dropped along with it; everything before it is untouched.

    A genuine document-end marker must start in column 0 (YAML requires
    it). The check below therefore strips only *trailing* whitespace before
    comparing (a real marker may have trailing spaces before the newline)
    and never leading whitespace -- an indented `...` is data, most
    plausibly the last line of a block/folded scalar (`notes: |`) that
    happens to read `...`, and must be left alone.
    """
    lines = raw.splitlines(keepends=True)
    # Walk backwards past trailing blank/whitespace-only lines to find the
    # last non-blank line.
    end = len(lines)
    while end > 0 and lines[end - 1].strip() == "":
        end -= 1
    if end > 0 and lines[end - 1].rstrip() == "...":
        return "".join(lines[: end - 1])
    return raw

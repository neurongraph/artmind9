"""Same-as groups — the one place a human judgment about identity may live.

The aggregate key is purely computed, so it never depends on stored state and
a rebuild is therefore reproducible. Everything that is a *judgment* — "these
two keys denote the same thing" — is exiled here, into a curated file, so that
the deterministic half stays deterministic.

**Groups, not pairs.** Pairs compose transitively and transitive identity
avalanches: on the live corpus, alias closure fused `FCA` + `PRA` +
`Regulatory Authorities` into one five-member component. A group is an
explicit, bounded assertion with one member named canonical.

**Convention: `group[0]` is the canonical member.** Every function in this
module and every consumer (`projection.py`'s group-aware rebuild) relies on
this ordering rather than carrying a second, parallel "which one is
canonical" value — `load_groups` enforces it on the way in, `save_groups`
preserves it on the way out.

Phase 6 ships `sameas propose / list / approve / reject` (`artmind/sameas.py`)
and the rebuild's application of groups (`projection.py`). This module stays
the curated-file boundary: loading, saving, and validating `same_as.yaml`
itself, nothing about how a group is proposed or applied.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from loguru import logger

from artmind.observations import key_string, normalize_identity
from paths import SAME_AS_FILE

# Run folder, not data dir: a same-as group is curation a human authored, and
# curation belongs beside `.env` and the schemas rather than among ingestion
# artifacts (see docs/stores-and-repos.md).
SAME_AS_PATH = Path(SAME_AS_FILE)


_ENTITY_ID_RE = re.compile(r"[0-9a-f]{64}")


def _parse_key(value: str) -> tuple[str, str, str] | None:
    """A `name|CLASS|domain` string as an aggregate key.

    The name part is folded with `normalize_identity` (NFKC, casefold,
    whitespace) -- the folding every stored key already carries, and a no-op
    on one. Without it a hand-written `Embassy Tech Zone|LOCATION|d` names a
    key no Entity has, and the group silently merges nothing.
    """
    text = str(value).strip()
    if _ENTITY_ID_RE.fullmatch(text):
        logger.warning(
            "same_as: ignoring {!r} -- an entity id, not an aggregate key; "
            "list the entity's key ('name|CLASS|domain') instead", value,
        )
        return None
    parts = text.split("|")
    if len(parts) != 3:
        logger.warning("same_as: ignoring malformed key {!r} (expected 'name|CLASS|domain')", value)
        return None
    name, entity_class, domain = parts
    return (normalize_identity(name), entity_class.strip(), domain.strip())


def _validate_pairs(
    pairs: list[tuple[list[tuple[str, str, str]], str]]
) -> list[tuple[list[tuple[str, str, str]], str]]:
    """Drop overlap between groups rather than resolve it by closure.

    A key claimed by more than one group is a curation error, not a hint to
    merge the groups — "no union-find, no closure" is the whole point of
    groups over pairs. First group (file order) wins: if its own canonical is
    already claimed, the whole later group is dropped; if a non-canonical
    member is already claimed, only that member drops out of the later group.
    Tolerant by design, like `load_groups` itself — a curation-file mistake is
    a missed merge, which is visible and recoverable, not a failed commit.
    """
    claimed: set[tuple[str, str, str]] = set()
    out: list[tuple[list[tuple[str, str, str]], str]] = []
    for group, mode in pairs:
        canonical = group[0]
        if canonical in claimed:
            logger.warning(
                "same_as: canonical {} is already claimed by an earlier group; dropping this group",
                canonical,
            )
            continue
        kept = [canonical]
        for member in group[1:]:
            if member in claimed:
                logger.warning(
                    "same_as: key {} is already claimed by an earlier group; dropping it here",
                    member,
                )
                continue
            kept.append(member)
        claimed.add(canonical)
        if len(kept) > 1:
            claimed.update(kept)
            out.append((kept, mode))
    return out


def validate_groups(
    groups: list[list[tuple[str, str, str]]]
) -> list[list[tuple[str, str, str]]]:
    """`_validate_pairs` over groups that carry no mode."""
    return [g for g, _ in _validate_pairs([(g, "merge") for g in groups])]


def load_groups(path: Path | None = None) -> list[list[tuple[str, str, str]]]:
    """Curated groups as lists of aggregate keys, canonical first.

    Tolerant by design: a malformed file, a group missing a valid `canonical`
    field, or overlapping groups yield fewer groups and a warning rather than
    failing an ingest. A missing group is a missed merge, which is visible and
    recoverable; a failed commit over a curation typo is not.
    """
    target = path or SAME_AS_PATH
    if not target.exists():
        return []
    try:
        text = target.read_text(encoding="utf-8")
    except Exception as e:
        logger.warning("same_as: could not read {}: {}", target, e)
        return []
    return parse_groups(text, source=str(target))


def parse_groups_with_modes(
    text: str | None, *, source: str = "same_as.yaml"
) -> list[tuple[list[tuple[str, str, str]], str]]:
    """`load_groups` over the file's TEXT rather than its path, as `(group, mode)` pairs.

    The one parse path: `mode` is `merge` or `link` per entry (an unknown mode is a merge, with a
    warning), and the overlap rule of `validate_groups` runs on the pairs, so a mode never outlives its
    group.

    `vault sync` hands this the file as committed at a revision (`git show
    <rev>:.artmind/same_as.yaml`) -- never the working tree (spec 2026-09-26
    §6 A1). Same tolerance as `load_groups`: None, empty, unparseable or
    non-mapping text yields no groups and (for a parse failure) a warning.
    """
    if not text:
        return []
    try:
        raw = yaml.safe_load(text) or {}
    except Exception as e:
        logger.warning("same_as: could not parse {}: {}", source, e)
        return []
    if not isinstance(raw, dict):
        logger.warning("same_as: {} is not a mapping with a 'groups' list; ignoring it", source)
        return []

    pairs: list[tuple[list[tuple[str, str, str]], str]] = []
    for entry in raw.get("groups") or []:
        entry = entry or {}
        members = [_parse_key(m) for m in entry.get("members") or []]
        members = [m for m in members if m]
        canonical = _parse_key(entry["canonical"]) if entry.get("canonical") else None
        if len(members) < 2:
            continue
        if canonical is None or canonical not in members:
            logger.warning(
                "same_as: group has no valid 'canonical' among its members "
                "(canonical={!r}, members={}); skipping",
                entry.get("canonical"), members,
            )
            continue
        # Canonical first — the convention every consumer relies on.
        ordered = [canonical] + [m for m in members if m != canonical]
        mode = entry.get("mode") or "merge"
        if mode not in GROUP_MODES:
            logger.warning("same_as: unknown mode {!r}; the group is treated as a merge", mode)
            mode = "merge"
        pairs.append((ordered, mode))
    return _validate_pairs(pairs)


def parse_groups(text: str | None, *, source: str = "same_as.yaml") -> list[list[tuple[str, str, str]]]:
    return [g for g, _ in parse_groups_with_modes(text, source=source)]


#: `mode:` of a same-as group. `merge` (absent) folds same-(class, domain) members into the canonical;
#: `link` keeps every member as its own Entity joined by SAME_AS (undated occasion twins, P7b).
GROUP_MODES = ("merge", "link")


def link_canonicals_from_text(text: str | None, *, source: str = "same_as.yaml") -> set[tuple[str, str, str]]:
    """Canonicals of the surviving groups whose `mode` is `link`, from the file's TEXT (`vault sync` reads it at a revision)."""
    return {g[0] for g in load_link_groups_from_text(text, source=source)}


def load_link_groups_from_text(
    text: str | None, *, source: str = "same_as.yaml"
) -> list[list[tuple[str, str, str]]]:
    return [g for g, mode in parse_groups_with_modes(text, source=source) if mode == "link"]


def _read_text(target: Path) -> str:
    try:
        return target.read_text(encoding="utf-8") if target.exists() else ""
    except OSError:
        return ""


def link_canonicals(path: Path | None = None) -> set[tuple[str, str, str]]:
    """Canonicals of the groups whose `mode` is `link` (after `validate_groups`)."""
    return {g[0] for g in load_link_groups(path)}


def load_link_groups(path: Path | None = None) -> list[list[tuple[str, str, str]]]:
    target = path or SAME_AS_PATH
    return load_link_groups_from_text(_read_text(target), source=str(target))


def save_groups(
    groups: list[list[tuple[str, str, str]]], path: Path | None = None, *, link: set | None = None
) -> None:
    """Write curated groups back to `same_as.yaml`. `group[0]` is canonical,
    matching `load_groups`'s convention exactly, so a round-trip is stable.

    `link`: canonicals whose group is written `mode: link`. None keeps the file's current link
    canonicals, so a caller that knows nothing of links never turns one into a merge."""
    target = path or SAME_AS_PATH
    link = link_canonicals(target) if link is None else set(link)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "groups": [
            {
                "canonical": key_string(group[0]),
                **({"mode": "link"} if group[0] in link else {}),
                "members": [key_string(m) for m in group],
            }
            for group in groups
        ]
    }
    target.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def groups_touching(
    keys, groups: list[list[tuple[str, str, str]]] | None = None
) -> list[list[tuple[str, str, str]]]:
    """The groups that contain at least one of `keys`."""
    groups = groups if groups is not None else load_groups()
    wanted = set(keys)
    return [g for g in groups if wanted & set(g)]


def content_hash(path: Path | None = None) -> str:
    """Hash of the curation file, for `:ProjectionState`'s drift check. Empty
    string when there is no file — which is itself a stable, comparable
    value."""
    import hashlib

    target = path or SAME_AS_PATH
    if not target.exists():
        return ""
    return hashlib.sha256(target.read_bytes()).hexdigest()

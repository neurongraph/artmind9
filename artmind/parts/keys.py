"""Part keys (spec 2026-12-10 §7.3, §8.2). Pure: the identity string an observation's aggregate key
is built from (`observations.aggregate_key(identity=...)`), never a name.

1. a declared identifier's value (already normalised by the caller);
2. a numbered section: `<document identity>#<number>`, kept across versions only while its title
   is the same as in the previous staging (else `...@<version>`);
3. any other part: `<document key>@<version>#<path>`.
"""
from __future__ import annotations

import re

from artmind.document_entity import document_classes, references
from artmind.parts.candidates import Candidate
from artmind.structure import ITEM, NUMBERED, PATH_SEP, ROW, Node

_EDGE_PUNCT = re.compile(r"^[\W_]+|[\W_]+$")


def normalise_title(title) -> str:
    """A title compared across versions: case, spacing and surrounding punctuation ignored."""
    return _EDGE_PUNCT.sub("", " ".join(str(title or "").split()).casefold())


def document_identity(schema: dict, title: str, filename: str, folder: str) -> str:
    """The document's own reference when the schema opts a `document_entity` class in and the title
    and file name give exactly one; else `folder` (the document key, stable across versions)."""
    if document_classes(schema):
        refs = references(title, filename)
        if len(refs) == 1:
            return next(iter(refs))
    return folder


def positions(nodes: list[Node], cands: list[Candidate]) -> dict[int, int]:
    """Candidate `n` -> its 1-based position among the same-kind children of its parent (used for
    rows and items, which carry no label of their own)."""
    seen: dict[tuple, int] = {}
    node_by_id = {n.id: n for n in nodes}
    out: dict[int, int] = {}
    for node in nodes:
        if node.kind in (ROW, ITEM):
            k = seen.get((node.parent, node.kind), 0) + 1
            seen[(node.parent, node.kind)] = k
            out[node.id] = k
    return {c.n: out[c.node_id] for c in cands if c.node_id in out and c.node_id in node_by_id}


def part_key(cand: Candidate, *, identifier: str | None, doc_identity: str, folder: str, version: int,
             prior: dict[tuple[str, int], str], position: int | None = None, ordinal: int = 1) -> str:
    """The identity string of a part. `prior` maps a number to the normalised title it had in the
    previous staging of this document (`prior_titles`), keyed (number, occurrence ordinal) so a
    repeated number compares with its own previous occurrence; `ordinal` is this candidate's; `position` (`positions`) is a row's or
    item's place under its parent."""
    if identifier:
        return identifier
    if cand.kind == NUMBERED and cand.number:
        key = f"{doc_identity}#{cand.number}"
        before = prior.get((cand.number, ordinal))
        if isinstance(before, str):
            before = (before, "")
        if before is not None:
            title, suffix = before
            if title != normalise_title(cand.name):
                key += f"@{version}"
            elif suffix:  # unchanged since the version that retitled it: that key, exactly
                key += suffix
        return key
    path = cand.path.replace(PATH_SEP, "/")
    if cand.kind in (ROW, ITEM):
        label = f"{'row' if cand.kind == ROW else 'item'}:{position or 1}"
        path = f"{path}/{label}" if path else label
    return f"{folder}@{version}#{path}"


def member_key(list_key: str, k: int) -> str:
    """The identity string of the k-th (1-based) item of a titled list."""
    return f"{list_key}/item:{k}"


_VERSION_SUFFIX = re.compile(r"(@\d+)(?:~\d+)?$")


def prior_titles(observations: list[dict]) -> dict[tuple[str, int], tuple[str, str]]:
    """(number, occurrence ordinal) -> (normalised title, the staged key's `@<version>` suffix or
    ""), from the part observations (those carrying `_part_number`), in staged order: a number
    repeated in one document has ordinals 1, 2, ..."""
    out: dict[tuple[str, int], tuple[str, str]] = {}
    seen: dict[str, int] = {}
    for obs in observations or []:
        number = obs.get("_part_number")
        if number:
            number = str(number)
            seen[number] = seen.get(number, 0) + 1
            m = _VERSION_SUFFIX.search(str(obs.get("_key_identity") or ""))
            out[(number, seen[number])] = (normalise_title(obs.get("name")), m.group(1) if m else "")
    return out


def assign_keys(cands: list[Candidate], nodes: list[Node], *, identifiers: dict[int, str | None],
                doc_identity: str, folder: str, version: int,
                prior: dict[tuple[str, int], str]) -> dict[int, str]:
    """Candidate `n` -> its identity string over a whole document. A second and later candidate
    producing the same key (two sibling sections titled "Notes", a number repeated in a body and
    an appendix) gets `~2`, `~3` in document order; a declared identifier is never suffixed (one
    identifier is one entity). Apply before member keys are derived: members inherit the suffix."""
    pos = positions(nodes, cands)
    numbers: dict[str, int] = {}
    seen: dict[str, int] = {}
    out: dict[int, str] = {}
    for cand in cands:
        identifier = identifiers.get(cand.n)
        ordinal = 1
        if cand.kind == NUMBERED and cand.number:
            numbers[cand.number] = ordinal = numbers.get(cand.number, 0) + 1
        key = part_key(cand, identifier=identifier, doc_identity=doc_identity, folder=folder,
                       version=version, prior=prior, position=pos.get(cand.n), ordinal=ordinal)
        if not identifier:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key}~{seen[key]}"
        out[cand.n] = key
    return out

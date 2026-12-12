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
             prior: dict[str, str], position: int | None = None) -> str:
    """The identity string of a part. `prior` maps a number to the normalised title it had in the
    previous staging of this document (`prior_titles`); `position` (`positions`) is a row's or
    item's place under its parent."""
    if identifier:
        return identifier
    if cand.kind == NUMBERED and cand.number:
        key = f"{doc_identity}#{cand.number}"
        before = prior.get(cand.number)
        if before is not None and before != normalise_title(cand.name):
            key += f"@{version}"
        return key
    path = cand.path.replace(PATH_SEP, "/")
    if cand.kind in (ROW, ITEM):
        label = f"{'row' if cand.kind == ROW else 'item'}:{position or 1}"
        path = f"{path}/{label}" if path else label
    return f"{folder}@{version}#{path}"


def member_key(list_key: str, k: int) -> str:
    """The identity string of the k-th (1-based) item of a titled list."""
    return f"{list_key}/item:{k}"


def prior_titles(observations: list[dict]) -> dict[str, str]:
    """Number -> normalised title, from the part observations (those carrying `_part_number`)."""
    out: dict[str, str] = {}
    for obs in observations or []:
        number = obs.get("_part_number")
        if number:
            out.setdefault(str(number), normalise_title(obs.get("name")))
    return out

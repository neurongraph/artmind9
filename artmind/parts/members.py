"""Titled-list members (spec 2026-12-10 §6.5 item 5). Pure.

The items of a classified titled list become its members: an item that is wholly the name (or an
alias) of a linked vocabulary entity in the list's chunk is linked to that observation, any other
item is a member node of the list's class keyed `<list key>/item:<k>`. Each member gives one
`HAS_MEMBER` relationship from the list. The text of an item stays in the body, read by span.
"""
from __future__ import annotations

import re

from artmind.observations import aggregate_key, key_string, observation_id
from artmind.parts.candidates import MAX_NAME_WORDS, Candidate, part_name
from artmind.parts.keys import member_key
from artmind.structure import ITEM, TITLED_ITEM, Node
from artmind.vocabulary.forms import normalise

_MARKER = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
#: Fields of a list observation a member does not inherit.
_NOT_INHERITED = ("type", "description", "context", "aliases", "properties", "_part_number", "_part_path",
                  "_part_kind", "_span_start", "_span_end", "_member_of", "_vocabulary_id", "_described",
                  "_scope", "canonical_name", "_label_of")


def _item_text(node: Node, body: str) -> str:
    text = _MARKER.sub("", body[node.start:node.end].strip(), count=1)
    return text.replace("**", "").strip().rstrip(".;,:").strip()


def _linked(text: str, observations: list[dict], chunk_id) -> dict | None:
    wanted = normalise(text)
    if not wanted:
        return None
    for obs in observations:
        if not obs.get("_vocabulary_id") or obs.get("chunk_id") != chunk_id:
            continue
        forms = [obs.get("name"), *(obs.get("aliases") or [])]
        if any(normalise(f) == wanted for f in forms if f):
            return obs
    return None


def _relationship(list_obs: dict, target: dict, derivation: str = "stated") -> dict:
    return {
        "rel_type": "HAS_MEMBER", "source_id": list_obs["id"], "source_name": list_obs.get("name"),
        "target_id": target["id"], "target_name": target.get("name"),
        "source_observation_id": list_obs["id"], "target_observation_id": target["id"],
        "chunk_id": list_obs.get("chunk_id"), "_derivation": derivation,
    }


def members(list_obs: dict, list_cand: Candidate, nodes: list[Node], body: str, observations: list[dict],
            *, folder: str, version: int, classified: dict[int, dict] | None = None) -> tuple[list[dict], list[dict]]:
    """`(member_obs, rels)` for a classified titled list. `observations` are the document's staged
    observations; a linked one matches only in the list observation's chunk. `folder` and `version`
    are kept for the caller's key scheme (member keys derive from the list's own key).

    `classified` maps a structure node id to the observation the classification call made of that
    node (a titled item is a candidate too): such an item links to that observation and makes no
    member node, so it is counted once. Only direct children of the list are members; a nested
    sub-item folds into its parent item (read with it by span) and is no member of its own."""
    list_key = list_obs.get("_key_identity") or str(list_obs.get("key") or "").split("|", 1)[0]
    entity_class = list_obs.get("entity_class") or ""
    domain = list_obs.get("_domain") or str(list_obs.get("key") or "").rsplit("|", 1)[-1]
    chunk_id = list_obs.get("chunk_id")
    member_obs: list[dict] = []
    rels: list[dict] = []
    k = 0
    for node in nodes:
        if node.parent != list_cand.node_id or node.kind not in (ITEM, TITLED_ITEM):
            continue
        k += 1
        text = _item_text(node, body)
        target = (classified or {}).get(node.id) or _linked(text, observations, chunk_id)
        if target is None:
            identity = member_key(list_key, k)
            obs = {key: value for key, value in list_obs.items() if key not in _NOT_INHERITED}
            obs.update({
                "id": observation_id(chunk_id, None, entity_class, domain, identity=identity),
                "name": " ".join(part_name(node, body).split()[:MAX_NAME_WORDS]),
                "key": key_string(aggregate_key(None, entity_class, domain, identity=identity)),
                "_key_identity": identity, "_key_source": "part", "_part_kind": "item", "_part_path": list_cand.path,
                "_span_start": node.start, "_span_end": node.end, "_member_of": list_key,
            })
            member_obs.append(obs)
            target = obs
        rels.append(_relationship(list_obs, target))
    return member_obs, rels

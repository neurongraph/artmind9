"""Same-as PROPOSALS — the review queue between a proposer and `same_as.yaml`.

Two proposers feed one queue, both landing on `:SameAsProposal` nodes:

- `conflicts.py`'s `candidate_pairs` + `llm_adjudicate` (cross-domain,
  blocked by `entity_class` via the `entity_embedding` ANN index) — its
  `"same_entity_consistent"` verdict, previously discarded, now proposes a
  group instead of nothing. See `conflicts.materialize`.
- `refine_graph.py`'s intra-class name clustering + merge-resolution prompt
  (naming variants a per-document canonicalization pass didn't catch across
  documents) — its destructive apply (`apoc.mergeNodes`) is gone; the
  clustering and the prompt survive as this queue's other producer. See
  `refine_graph.propose_merges`.

A proposal names a canonical member and its group — the same shape
`same_as.yaml` itself uses (`same_as.py`'s `group[0]` = canonical
convention) — so approving one is a direct append, not a translation step.

This module owns the queue's lifecycle (`propose` / `list_proposals` /
`approve` / `approve_many` / `reject`); it never generates candidates itself — "don't write a
second proposer."
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from loguru import logger

from artmind.cli_conventions import Change, Effect
from artmind.effects import topics_touching
from artmind.graph_query import neo4j_session
from artmind.observations import key_string
from artmind.vault import RELATIVE, vault_ref


def _parse_key(value: str) -> tuple[str, str, str] | None:
    parts = str(value).split("|")
    return tuple(parts) if len(parts) == 3 else None  # type: ignore[return-value]


_SCHEMA_CACHE: dict[tuple, dict] = {}


def _schema_for(domain: str) -> dict:
    """The schema an entity of `domain` was keyed under, a family root's children merged in.

    Cached per process, keyed by the schemas directory and the name, size and mtime of every
    schema file in the domain's family, so an edited schema is read again and an unchanged
    one is parsed once however many proposals are checked."""
    if not domain:
        return {}
    from pathlib import Path

    import paths
    from artmind.schema_validate import family_schema

    directory = Path(paths.DOMAIN_SCHEMAS_DIR)
    root = domain.split(".", 1)[0]
    try:
        files = tuple(sorted(
            (f.name, st.st_mtime_ns, st.st_size)
            for f in directory.glob(f"{root}*_schema.yaml") for st in [f.stat()]
        ))
    except OSError:
        files = None
    key = (str(directory), domain, files)
    if files is None or key not in _SCHEMA_CACHE:
        schema = family_schema(domain, schemas_dir=directory)
        if files is None:
            return schema
        _SCHEMA_CACHE[key] = schema
    return _SCHEMA_CACHE[key]


def identity_refusal(
    canonical: tuple[str, str, str], members: list[tuple[str, str, str]], schema_for=None, mode: str = "merge",
) -> str | None:
    """Why this group may not be a same-as group, or None (spec 2026-11-15 §5.3).

    A `category` member is a label many occasions share, never folded by review; `occasion`
    members fold only on one date -- their keys' date tokens (`split_occasion`) must be
    equal, so a month occasion (`~2024-03`) never folds with a day in that month.
    A `part` member (a place in a document) is never folded: `identity_tools_apply` is the one gate.
    Identity is `schema_validate.class_identity` of the member's own domain schema
    (`schema_for`, default `_schema_for`, read once per domain here).

    `mode="link"` (P7b, an undated or coarser twin joined to its dated canonical by `SAME_AS`) accepts an
    occasion group when every key shares one class and domain family, the canonical is dated, and every
    member is undated or its token strictly contains the canonical's. Other identities are unchanged."""
    from artmind.observations import split_occasion
    from artmind.schema_validate import class_identity, identity_tools_apply

    load = schema_for or _schema_for
    schemas: dict[str, dict] = {}
    tokens: set[str | None] = set()
    has_occasion = False
    for name, cls, domain in [canonical, *members]:
        if domain not in schemas:
            schemas[domain] = load(domain) or {}
        ident = class_identity(schemas[domain], cls)
        if not identity_tools_apply(schemas[domain], cls):
            return f"identity:{ident} ({cls})"
        if ident == "category":
            return f"identity:category ({cls})"
        if ident == "occasion":
            has_occasion = True
            tokens.add(split_occasion(name)[1])
    if has_occasion and mode == "link":
        from artmind.twins import token_contains, token_interval

        family = canonical[2].split(".")[0]
        if any(m[1] != canonical[1] or m[2].split(".")[0] != family for m in members):
            return "identity:occasion (link across classes)"
        canonical_token = split_occasion(canonical[0])[1]
        if canonical_token is None or token_interval(canonical_token) is None:
            return "identity:occasion (link needs a dated canonical)"
        for member in members:
            token = split_occasion(member[0])[1]
            if token is not None and not token_contains(token, canonical_token):
                return "identity:occasion (link member dated outside its canonical)"
        return None
    if has_occasion and len(tokens) > 1:
        return "identity:occasion (different dates)"
    return None


def proposal_id(canonical: str, members: list[str], mode: str = "merge") -> str:
    """Deterministic id from (canonical, sorted members) — re-proposing the
    identical group updates it in place (`MERGE`) rather than duplicating.

    A link proposal (P7b) hashes `"::link"` too, so it never shares an id with the merge
    proposal of the same keys; a merge proposal's id is unchanged."""
    payload = canonical + "::" + "|".join(sorted(members)) + ("::link" if mode == "link" else "")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def propose(
    session,
    canonical: tuple[str, str, str],
    members: list[tuple[str, str, str]],
    *,
    source: str,
    reason: str = "",
    model: str = "",
    mode: str = "merge",
) -> str | None:
    """Write (`MERGE`) one same-as proposal. `members` need not already
    include `canonical` — it is added if missing.

    Returns None, writing nothing, when the group breaks its members' declared identity
    (`identity_refusal`): every proposer, `--fromFile` included, goes through here.
    `mode="link"` proposes an undated or coarser twin joined to its dated canonical by `SAME_AS`."""
    refusal = identity_refusal(canonical, list(members), mode=mode)
    if refusal:
        logger.info("sameas: not proposing {} <- {} ({}; source={})",
                    key_string(canonical), [key_string(m) for m in members], refusal, source)
        return None
    all_members = sorted({key_string(canonical)} | {key_string(m) for m in members})
    canonical_str = key_string(canonical)
    pid = proposal_id(canonical_str, all_members, mode)
    session.run(
        """
        MERGE (p:SameAsProposal {id: $id})
        ON CREATE SET p.status = 'open', p.detected_at = $now
        SET p.canonical = $canonical, p.members = $members, p.source = $source,
            p.reason = $reason, p.detected_by_model = $model, p.mode = $mode
        """,
        id=pid, canonical=canonical_str, members=all_members,
        source=source, reason=reason, model=model, mode=mode,
        now=datetime.now(timezone.utc).isoformat(),
    )
    logger.info("sameas: proposed {} <- {} (source={})", canonical_str, all_members, source)
    return pid


def list_proposals(status: str | None = "open") -> list[dict]:
    """The review queue. `status='all'` (or `None`) lists every proposal
    regardless of status; otherwise filters to it (`open`, `approved`,
    `rejected`)."""
    clause = "" if not status or status == "all" else "WHERE p.status = $status"
    with neo4j_session() as session:
        rows = session.run(
            f"MATCH (p:SameAsProposal) {clause} "
            "RETURN properties(p) AS p ORDER BY p.detected_at DESC",
            status=status,
        ).data()
    # A proposal written before link mode carries no `mode`: it is a merge.
    return [{**p, "mode": p.get("mode") or "merge"} if p else p for p in (r.get("p") for r in rows)]


def get_proposal(proposal_id_: str) -> dict | None:
    with neo4j_session() as session:
        rec = session.run(
            "MATCH (p:SameAsProposal {id: $id}) RETURN properties(p) AS p", id=proposal_id_
        ).single()
    return rec.get("p") if rec else None


def _plan_group(
    proposal: dict | None, proposal_id_: str, canonical: str | None, claimed: set[tuple[str, str, str]]
) -> tuple[str, list[tuple[str, str, str]], list[str], str]:
    """The group `proposal` would add, given the keys `claimed` by earlier
    groups: `(canonical string, group with canonical first, dropped members, mode)`.

    Mirrors `same_as.validate_groups` (the check that runs when the file is
    next read) so a group is refused HERE rather than approved and then
    silently dropped there: a claimed canonical refuses the whole group, a
    claimed non-canonical member only drops out of it. Raises `ValueError`
    with the reason when the proposal can't be approved.
    """
    if not proposal:
        raise ValueError(f"No SameAsProposal with id {proposal_id_!r}")
    if proposal.get("status") != "open":
        raise ValueError(f"Proposal {proposal_id_!r} is already {proposal['status']!r}, not open")

    canonical_str = canonical or proposal["canonical"]
    members_str = list(proposal.get("members") or [])
    if canonical_str not in members_str:
        raise ValueError(
            f"canonical {canonical_str!r} is not among the proposal's members {members_str}"
        )
    canonical_key = _parse_key(canonical_str)
    member_keys = [k for m in members_str if (k := _parse_key(m))]
    if not canonical_key or len(member_keys) < 2:
        raise ValueError(f"Proposal {proposal_id_!r} has too few valid keys to form a group")
    if canonical_key in claimed:
        raise ValueError(
            f"canonical {canonical_str!r} is already claimed by an earlier same-as group; "
            "the proposal stays open"
        )
    others = [m for m in member_keys if m != canonical_key]
    # Re-checked here: an open proposal may predate the identity rule (spec 2026-11-15 §5.3).
    refusal = identity_refusal(canonical_key, others, mode=proposal.get("mode") or "merge")
    if refusal:
        raise ValueError(f"Proposal {proposal_id_!r} breaks its members' identity: {refusal}")
    dropped = [key_string(m) for m in others if m in claimed]
    kept = [m for m in others if m not in claimed]
    if not kept:
        raise ValueError(
            f"every other member of proposal {proposal_id_!r} is already claimed by an earlier "
            "same-as group; the proposal stays open"
        )
    return canonical_str, [canonical_key] + kept, dropped, proposal.get("mode") or "merge"


def _plan_batch(proposal_ids: list[str], canonical: str | None):
    """Read-only: the groups `proposal_ids` would add, in order, against the keys already claimed."""
    from artmind import same_as

    groups = same_as.load_groups()
    claimed = {key for group in groups for key in group}
    planned: list[dict] = []
    skipped: list[dict] = []
    for pid in dict.fromkeys(proposal_ids):
        try:
            canonical_str, group, dropped, mode = _plan_group(get_proposal(pid), pid, canonical, claimed)
        except ValueError as e:
            skipped.append({"id": pid, "reason": str(e)})
            continue
        claimed.update(group)
        groups.append(group)
        planned.append({
            "id": pid, "mode": mode,
            "status": "partial" if dropped else "approved",
            "canonical": canonical_str, "group": [key_string(k) for k in group],
            "dropped_members": dropped, "_group": group,
        })
    return groups, planned, skipped


def approval_effect(planned: list[dict]) -> Effect:
    """What approving `planned` does: groups appended to `same_as.yaml`, then a scoped rebuild."""
    domains = sorted({k[2] for x in planned for k in x["_group"] if k[2]})
    keys = [m for x in planned for m in x["group"]]
    if not planned:
        return Effect(summary="No proposal can be approved; nothing changes.")
    merges = [x for x in planned if x.get("mode") != "link"]
    links = [x for x in planned if x.get("mode") == "link"]
    merged = sum(len(x["group"]) - 1 for x in merges)
    linked = sum(len(x["group"]) - 1 for x in links)

    def _count(n: int) -> str:
        return f"{n} entit{'y' if n == 1 else 'ies'}"

    parts = []
    if merges:
        parts.append(f"Merge {_count(merged)} into {len(merges)} canonical "
                     f"entit{'y' if len(merges) == 1 else 'ies'}")
    if links:
        parts.append(f"{'Link' if not merges else 'link'} {_count(linked)} to {len(links)} canonical "
                     f"entit{'y' if len(links) == 1 else 'ies'}")
    changes = []
    if merges:
        changes.append(Change("entity_merge", len(merges),
                              [{"canonical": x["canonical"], "group": x["group"]} for x in merges]))
    if links:
        changes.append(Change("same_as_link", len(links),
                              [{"member": m, "canonical": x["canonical"]} for x in links
                               for m in x["group"] if m != x["canonical"]]))
    return Effect(
        summary=f"{' and '.join(parts)}; the projection is rebuilt over {len(domains)} domain(s).",
        changes=changes,
        stale_topics=topics_touching(entity_keys=keys),
        reversible=True,
        undo=("artmind sameas unlink --member KEY, for each linked member" if links and not merges else
              "remove the group from same_as.yaml, then artmind projection rebuild"
              + (f" --domain {domains[0]}" if len(domains) == 1 else "")
              + ("; a linked member: artmind sameas unlink --member KEY" if links else "")),
        travels=True, records=[vault_ref(RELATIVE.same_as)],
    )


def approve_many(proposal_ids: list[str], *, canonical: str | None = None, dry_run: bool = False) -> dict:
    """Approve several proposals with ONE `same_as.yaml` write and ONE rebuild.

    Each approval used to rebuild every touched domain, so a batch of N paid
    N full rebuilds when only the last one's result survives. Here the groups
    are planned in order against the keys already claimed (by the file and by
    earlier proposals in this batch), written together, and the projection is
    rebuilt once over the union of the touched domains.

    A proposal that can't be approved -- unknown, already resolved, a bad
    canonical, or a canonical already claimed -- is reported in `skipped` with
    its reason and stays as it was (open ones stay open); it does not stop the
    others. A claimed non-canonical member only drops out of that group
    (`dropped_members`).

    `dry_run` stops after the plan: nothing is written, rebuilt or marked.

    Rebuild scope, and what this does NOT clear, are as for `approve`.
    """
    from artmind import projection, same_as

    groups, planned, skipped = _plan_batch(proposal_ids, canonical)
    effect = approval_effect(planned)

    summary = None
    if planned and not dry_run:
        link = same_as.link_canonicals() | {x["_group"][0] for x in planned if x.get("mode") == "link"}
        same_as.save_groups(groups, link=link)
        with neo4j_session() as session:
            session.run(
                """
                UNWIND $items AS item
                MATCH (p:SameAsProposal {id: item.id})
                SET p.status = 'approved', p.resolved_at = $now, p.approved_canonical = item.canonical
                """,
                items=[{"id": x["id"], "canonical": x["canonical"]} for x in planned],
                now=datetime.now(timezone.utc).isoformat(),
            )
            # The FULL domain string per touched key, not its top-level family.
            # `projection.full_rebuild`'s domain scoping already rolls a domain
            # UP to its descendants via `STARTS WITH (d + '.')` (see
            # `all_keys`/`domain_predicate`) -- passing the truncated family name
            # (e.g. "banking") is therefore indistinguishable from a corpus-wide
            # rebuild whenever every real domain nests one level under it, which
            # is true of every domain in this schema set today. See
            # neurongraph/artmind9#12.
            touched_domains = sorted({k[2] for x in planned for k in x["_group"] if k[2]})
            summary = session.execute_write(
                lambda tx: projection.full_rebuild(
                    tx, touched_domains or None,
                    synthesis_loader=lambda ks: projection.load_synthesis_batch(tx, ks),
                )
            )
        for x in planned:
            logger.info("sameas: approved {} -> group of {} member(s)", x["id"], len(x["group"]))
    for x in planned:
        del x["_group"]
    return {"approved": planned, "skipped": skipped, "projection": summary, "effect": effect.to_json()}


def approve(proposal_id_: str, *, canonical: str | None = None, dry_run: bool = False) -> dict:
    """Approve one proposal: append its group to `same_as.yaml`, mark it
    approved, and run a projection rebuild scoped to the touched domains.

    A full (not incremental) rebuild, scoped by domain -- `sameas approve` is
    rare and human-triggered, not per-document, so correctness over
    incrementality: an incremental rebuild seeded from a hand-picked key set
    risks missing a member whose own document commit predates the group (see
    `projection._plan_groups`'s docstring on what a caller must guarantee).

    `canonical` overrides which member becomes canonical (must be one of the
    proposal's members); omitted, the proposer's own suggestion is used.
    Raises `ValueError` when the proposal can't be approved (see
    `approve_many` for several at once, which skips instead). `dry_run`
    plans and reports without writing.

    This does NOT clear `:ProjectionState`'s drift flag -- that only happens
    on a truly full (`--domain` omitted) `projection rebuild`, since this
    rebuild is scoped to the domains this one group touches, not everything
    `same_as.yaml` as a whole could affect.
    """
    result = approve_many([proposal_id_], canonical=canonical, dry_run=dry_run)
    if result["skipped"]:
        raise ValueError(result["skipped"][0]["reason"])
    done = result["approved"][0]
    return {
        "id": done["id"], "status": "approved", "canonical": done["canonical"],
        "group": done["group"], "projection": result["projection"],
        **({"dropped_members": done["dropped_members"]} if done["dropped_members"] else {}),
        "effect": result["effect"],
    }


def _reject_effect(proposal_id_: str, canonical: str | None) -> dict:
    return Effect(
        summary=f"Reject the same-as proposal for {canonical}; no entity changes.",
        changes=[Change("proposal_reject", 1, [{"id": proposal_id_, "canonical": canonical}])],
    ).to_json()


def reject(proposal_id_: str, reason: str | None = None, *, dry_run: bool = False) -> dict:
    if dry_run:
        proposal = get_proposal(proposal_id_)
        if not proposal:
            raise ValueError(f"No SameAsProposal with id {proposal_id_!r}")
        return {"id": proposal_id_, "status": "rejected", "reason": reason,
                "effect": _reject_effect(proposal_id_, proposal.get("canonical"))}
    with neo4j_session() as session:
        rec = session.run(
            """
            MATCH (p:SameAsProposal {id: $id})
            SET p.status = 'rejected', p.resolved_at = $now, p.resolution_reason = $reason
            RETURN p.id AS id, p.status AS status, p.canonical AS canonical
            """,
            id=proposal_id_, now=datetime.now(timezone.utc).isoformat(), reason=reason,
        ).single()
    if not rec:
        raise ValueError(f"No SameAsProposal with id {proposal_id_!r}")
    logger.info("sameas: rejected {} ({})", proposal_id_, reason or "no reason given")
    return {"id": rec["id"], "status": rec["status"], "reason": reason,
            "effect": _reject_effect(proposal_id_, rec.get("canonical"))}


def _unlink_effect(member: str, canonical: str, removed_group: bool) -> Effect:
    return Effect(
        summary=(f"Unlink {member} from {canonical}; both entities stay, the SAME_AS edge goes"
                 + ("; the group is removed" if removed_group else "") + "."),
        changes=[Change("same_as_unlink", 1, [{"member": member, "canonical": canonical}])],
        stale_topics=topics_touching(entity_keys=[member, canonical]),
        reversible=True,
        undo="run `artmind sameas twins` again (it links a strong match anew, or proposes it), "
             "or add the member back to its group in same_as.yaml",
        travels=True, records=[vault_ref(RELATIVE.same_as)],
    )


def _record_unlink(canonical: tuple[str, str, str], member: tuple[str, str, str]) -> None:
    """A rejected link proposal for the pair, so the twin sweep never links or proposes it again
    (the member can still be proposed to a different canonical)."""
    canonical_str, member_str = key_string(canonical), key_string(member)
    members = sorted({canonical_str, member_str})
    now = datetime.now(timezone.utc).isoformat()
    with neo4j_session() as session:
        session.run(
            """
            MERGE (p:SameAsProposal {id: $id})
            ON CREATE SET p.detected_at = $now
            SET p.status = 'rejected', p.canonical = $canonical, p.members = $members, p.mode = 'link',
                p.source = 'unlink', p.reason = 'unlinked by the user', p.resolved_at = $now,
                p.resolution_reason = 'unlinked'
            """,
            id=proposal_id(canonical_str, members, "link"), canonical=canonical_str, members=members, now=now,
        )


def _rebuild_mart(domains) -> None:
    """Best-effort: a link change moves facts and mentions, so a declared mart is rebuilt (as `vault sync`
    does); a failure never fails the command."""
    try:
        from artmind.mart import hooks as mart_hooks

        mart_hooks.build_after(sorted(d for d in domains if d))
    except Exception as exc:  # never break the caller
        logger.warning("sameas: mart rebuild failed: {}", exc)


def unlink(member: str, *, dry_run: bool = False) -> dict:
    """Remove `member` (a `name|CLASS|domain` key) from its link-mode group in `same_as.yaml` and rebuild
    the member's and the canonical's keys. A group left with only its canonical is removed. The member
    keeps its own Entity, so nothing else changes. Raises `ValueError` for a key in no link group."""
    from artmind import projection, same_as

    member_key = _parse_key(member)
    groups = same_as.load_groups()
    link = same_as.link_canonicals()
    target = next((g for g in groups if g[0] in link and member_key in g[1:]), None) if member_key else None
    if target is None and member_key in link:
        raise ValueError(f"{member!r} is the canonical of a link group; unlink each member instead")
    if target is None:
        raise ValueError(f"{member!r} is not a member of a link group in same_as.yaml")
    canonical = target[0]
    kept = [k for k in target if k != member_key]
    removed_group = len(kept) < 2
    effect = _unlink_effect(member, key_string(canonical), removed_group)
    result = {"member": member, "canonical": key_string(canonical), "group_removed": removed_group,
              "effect": effect.to_json()}
    if dry_run:
        return result
    new_groups = [g for g in groups if g is not target]
    new_link = set(link)
    if removed_group:
        new_link.discard(canonical)
    else:
        new_groups.insert(groups.index(target), kept)
    # The tombstone first: if the graph write fails, same_as.yaml is still as it was.
    _record_unlink(canonical, member_key)
    same_as.save_groups(new_groups, link=new_link)
    result["projection"] = projection.rebuild_in_batches([member_key, canonical])
    _rebuild_mart({member_key[2], canonical[2]})
    logger.info("sameas: unlinked {} from {}", member, key_string(canonical))
    return result

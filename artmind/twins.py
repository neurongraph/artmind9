"""Undated occasion twins (P7b): an undated or coarser-dated occasion that another document dates is
linked to its dated twin with `SAME_AS` (member -> canonical), a `mode: link` group in `same_as.yaml`.

Plan `docs/superpowers/plans/2026-12-12-schema-led-extraction-p7b-undated-twins.md`.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date

_TOKEN_RE = re.compile(r"(?P<y>\d{4})(?:-(?:(?P<m>\d{2})(?:-(?P<d>\d{2}))?|Q(?P<q>[1-4])|H(?P<h>[12])))?")


def token_interval(token: str) -> tuple[date, date] | None:
    """The closed day interval an occasion token (`2026`, `2026-H2`, `2026-Q3`, `2026-07`, `2026-07-02`) covers."""
    match = _TOKEN_RE.fullmatch(token or "")
    if not match:
        return None
    year = int(match["y"])
    try:
        if match["d"]:
            day = date(year, int(match["m"]), int(match["d"]))
            return day, day
        if match["m"]:
            month = int(match["m"])
            return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        if match["q"]:
            first = 3 * (int(match["q"]) - 1) + 1
            return date(year, first, 1), date(year, first + 2, calendar.monthrange(year, first + 2)[1])
        if match["h"]:
            first = 1 if match["h"] == "1" else 7
            return date(year, first, 1), date(year, first + 5, calendar.monthrange(year, first + 5)[1])
        return date(year, 1, 1), date(year, 12, 31)
    except ValueError:
        return None


def token_contains(outer: str, inner: str) -> bool:
    """True when `outer`'s interval strictly contains `inner`'s as a different token
    (`2026-07` contains `2026-07-02`; equal tokens are an ordinary merge, not a link)."""
    if outer == inner:
        return False
    a, b = token_interval(outer), token_interval(inner)
    return bool(a and b and a[0] <= b[0] and b[1] <= a[1])


# ── evidence and decisions (design note 3) ──────────────────────────────────────────

#: A name this similar (token Jaccard) with a shared who/where target is strong evidence.
STRONG_NAME = 0.8
#: A name this similar is enough for a proposal.
PROPOSE_NAME = 0.3

_WORD_RE = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").casefold()))


def name_similarity(a: str, b: str) -> float:
    """Token-set Jaccard of two names (case folded, stopwords and digits kept; no embedding call)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _norm(value) -> str:
    return str(value).strip().casefold()


def values_compatible(a, b) -> bool:
    """Two unequal values that state the same thing at different lengths ("potentially affected" and
    "potentially affected customers"): the shorter has at least two words, every one of them is in the
    longer, and both carry the same numbers. A number, a one-word code or a different number never is."""
    wa, wb = _words(str(a)), _words(str(b))
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if len(short) < 2 or not short <= long_:
        return False
    return {w for w in wa if w.isdigit()} == {w for w in wb if w.isdigit()}


class WorkerRunning(ValueError):
    """The ingest worker is running; a real sweep must wait."""


@dataclass(frozen=True)
class Decision:
    action: str  # "link" | "propose" | "none"
    canonical: dict | None = None
    evidence: dict = field(default_factory=dict)
    ambiguous: int = 0


def _date_of(row: dict) -> str:
    return str(row.get("valid_from") or row.get("token") or "")[:10]


def score(member: dict, candidate: dict) -> dict | None:
    """The evidence for `member` being a twin of the dated `candidate`; None when a required condition
    fails (not the same row, either already linked, the candidate undated, or the member's date not
    strictly containing the candidate's)."""
    if member["_id"] == candidate["_id"] or member.get("linked") or candidate.get("linked"):
        return None
    ctoken = candidate.get("token")
    if not ctoken:
        return None
    mtoken = member.get("token")
    if mtoken is not None and not token_contains(mtoken, ctoken):
        return None
    values = differ = compatible = 0
    mprops, cprops = member.get("props") or {}, candidate.get("props") or {}
    for key in mprops.keys() & cprops.keys():
        if mprops[key] is None or cprops[key] is None:
            continue
        if _norm(mprops[key]) == _norm(cprops[key]):
            values += 1
        elif values_compatible(mprops[key], cprops[key]):
            compatible += 1  # neither evidence nor a contradiction
        else:
            differ += 1
    doc_dates = [str(d)[:10] for d in member.get("doc_dates") or [] if d]
    cdate = _date_of(candidate)
    return {
        "after_document": bool(doc_dates and cdate and cdate > max(doc_dates)),
        # No date on the mentioning document: the time rule cannot be checked, so never link on it.
        "document_date_unknown": not doc_dates,
        "who_where": bool(set(member.get("who_where") or []) & set(candidate.get("who_where") or [])),
        "values": values, "values_differ": differ, "values_compatible": compatible,
        "name": round(name_similarity(member["name"], candidate["name"]), 3),
        "name_exact": _norm(member["name"]) == _norm(candidate["name"]),
        "about": bool(set(member.get("about") or []) & set(candidate.get("about") or [])),
    }


def _strong(ev: dict) -> bool:
    # who/where plus one equal value is enough only with a related name (or a second equal value).
    return bool((ev["who_where"] and ev["values"] >= 1 and (ev["name"] >= PROPOSE_NAME or ev["values"] >= 2))
                or ev["name_exact"] or (ev["name"] >= STRONG_NAME and ev["who_where"]))


def _worth_proposing(ev: dict) -> bool:
    return bool(_strong(ev) or ev["name"] >= PROPOSE_NAME or (ev["who_where"] and ev["values"] >= 1))


def decide(member: dict, dated: list[dict]) -> Decision:
    """Link, propose or leave `member` alone (design note 3).

    A candidate with a differing declared value is dropped. A unique, strong candidate dated no later
    than the member's document links; a strong one dated after it is only proposed (a header date can
    be older than its content). With several candidates the best by (values, who/where, name) is proposed
    and the rest counted in `ambiguous`."""
    scored = []
    for candidate in dated:
        ev = score(member, candidate)
        if ev is not None and ev["values_differ"] == 0:
            scored.append((candidate, ev))
    # A candidate with no evidence at all (different name, no shared who/where) is not a rival: only
    # the ones worth a proposal count toward "the only candidate".
    worth = [(c, e) for c, e in scored if _worth_proposing(e)]
    if not worth:
        return Decision("none")
    if len(worth) == 1:
        candidate, ev = worth[0]
        if _strong(ev) and not ev["after_document"] and not ev["document_date_unknown"]:
            return Decision("link", candidate, ev)
    best, ev = max(worth, key=lambda x: (x[1]["values"], x[1]["who_where"], x[1]["name"], x[0]["key"]))
    return Decision("propose", best, ev, ambiguous=len(worth) - 1)


# ── the sweep (design note 4) ─────────────────────────────────────────────────────

def _key(value: str):
    parts = str(value).split("|")
    return tuple(parts) if len(parts) == 3 else None


_CANDIDATES_CYPHER = """
MATCH (e:Entity)
WHERE {scope} AND e.entity_class IN $classes
RETURN e._id AS _id, e.key AS key, e.name AS name, e.entity_class AS cls, e._domain AS domain,
       e._valid_from AS valid_from,
       COLLECT {{ MATCH (e)-[:AGGREGATES]->(o:Observation) WHERE o._doc_valid_from IS NOT NULL
                 RETURN DISTINCT o._doc_valid_from AS v }} AS doc_dates,
       COLLECT {{ MATCH (e)-[r:RELATES_TO]-(n:Entity) WHERE r.role IN ['who', 'where']
                 RETURN DISTINCT n._id AS v }} AS who_where,
       COLLECT {{ MATCH (e)-[r:RELATES_TO]-(n:Entity) WHERE r.role = 'about'
                 RETURN DISTINCT n._id AS v }} AS about,
       [k IN $props | [k, e[k]]] AS props,
       EXISTS {{ MATCH (e)-[:SAME_AS]->(:Entity) }} AS linked
"""


def load_candidates(session, domains, classes, props=(), skipped: list | None = None) -> list[dict]:
    """Every occasion Entity of `classes` in `domains` (family roll-up included), in the row shape
    `decide` reads. `linked` is true for an entity that is already a member of a `SAME_AS` link (an
    outgoing edge): a canonical that other twins link to stays a candidate, so a third document's
    mention can join the same one. A row whose key is not `name|CLASS|domain` (a name holding `|`) is
    left out and appended to `skipped` as `{"member": key, "reason": ...}`."""
    from artmind.graph_query import domain_predicate
    from artmind.observations import split_occasion

    rows = session.run(
        _CANDIDATES_CYPHER.format(scope=domain_predicate("e")),
        domains=list(domains), classes=list(classes), props=list(props),
    ).data()
    out = []
    for r in rows:
        key = r.get("key") or ""
        parsed = _key(key)
        if parsed is None:
            if skipped is not None:
                skipped.append({"member": key, "reason": "key does not parse as name|CLASS|domain"})
            continue
        token = split_occasion(parsed[0])[1]
        out.append({
            "_id": r["_id"], "key": key, "name": r.get("name") or "", "cls": r.get("cls"),
            "domain": r.get("domain"), "token": token, "valid_from": r.get("valid_from"),
            "doc_dates": [d for d in r.get("doc_dates") or [] if d],
            "who_where": [x for x in r.get("who_where") or [] if x],
            "about": [x for x in r.get("about") or [] if x],
            "props": {k: v for k, v in (r.get("props") or []) if v is not None},
            "linked": bool(r.get("linked")),
        })
    return out


def _scan_scope(domains) -> tuple[list[str], list[str], list[str]]:
    """(occasion classes with roles declared, the union of their declared non-temporal keys, warnings)."""
    from artmind.observations import declared_property_order
    from artmind.schema_validate import classes_with_identity, declares_roles, family_schema

    classes: set[str] = set()
    props: set[str] = set()
    warnings: list[str] = []
    for domain in domains:
        schema = family_schema(domain)
        if not declares_roles(schema):
            warnings.append(f"{domain}: the schema declares no relationship roles; twins are not searched")
            continue
        order = declared_property_order(schema, include_temporal=False, include_own=False)
        for cls in classes_with_identity(schema, "occasion"):
            from artmind.graph_query import normalize_entity_class

            try:
                label = normalize_entity_class(cls)
            except ValueError:
                continue
            classes.add(label)
            props.update(order.get(cls, []))
    return sorted(classes), sorted(props), warnings


_DECISIONS_CYPHER = """
MATCH (p:SameAsProposal)
WHERE p.mode = 'link' AND p.status IN ['rejected', 'open']
RETURN p.canonical AS canonical, p.members AS members, p.status AS status
"""


def load_decisions(session) -> set[tuple[str, str]]:
    """(canonical key, member key) pairs the sweep must not decide again: a link proposal the user
    rejected (an `unlink` records one too) and one still open (it waits for the user and is never
    linked automatically). Another canonical for the same member is a different pair."""
    pairs: set[tuple[str, str]] = set()
    for r in session.run(_DECISIONS_CYPHER).data():
        canonical = r.get("canonical")
        for member in r.get("members") or []:
            if canonical and member and member != canonical:
                pairs.add((canonical, member))
    return pairs


def _group_claims() -> tuple[set, set, set]:
    """(every key in any same_as.yaml group, keys that are a non-canonical member, group canonicals)."""
    from artmind import same_as

    groups = same_as.load_groups()
    return ({k for g in groups for k in g}, {k for g in groups for k in g[1:]}, {g[0] for g in groups})


def plan_sweep(domains, session=None) -> dict:
    """Find twins in `domains`: `{"links": [...], "proposals": [...], "ambiguous": n, "scanned": n,
    "classes": [...], "warnings": [...], "skipped": [...]}`. Reads only. A link or proposal row is
    `{member, canonical, member_name, canonical_name, evidence}` (keys are `name|CLASS|domain`)."""
    from artmind.graph_query import read_session

    domains = [domains] if isinstance(domains, str) else list(domains)
    classes, props, warnings = _scan_scope(domains)
    plan = {"links": [], "proposals": [], "ambiguous": 0, "scanned": 0, "classes": classes,
            "warnings": warnings, "skipped": []}
    if not classes:
        return plan

    def load(s):
        return (load_candidates(s, domains, classes, props, plan["skipped"]), load_decisions(s))

    if session is None:
        with read_session() as s:
            rows, blocked = load(s)
    else:
        rows, blocked = load(session)
    _, members_in_files, canonicals_in_files = _group_claims()
    for r in rows:
        if _key(r["key"]) in members_in_files:
            r["linked"] = True
    plan["scanned"] = len(rows)
    by_scope: dict[tuple, list[dict]] = {}
    for r in rows:
        by_scope.setdefault((r["cls"], str(r["domain"]).split(".")[0]), []).append(r)
    for group in by_scope.values():
        dated = [r for r in group if r["token"]]
        for member in group:
            if member["linked"] or _key(member["key"]) in canonicals_in_files:
                continue
            d = decide(member, [c for c in dated if (c["key"], member["key"]) not in blocked])
            if d.action == "none":
                continue
            plan["ambiguous"] += d.ambiguous
            item = {"member": member["key"], "canonical": d.canonical["key"],
                    "member_name": member["name"], "canonical_name": d.canonical["name"],
                    "evidence": d.evidence}
            plan["links" if d.action == "link" else "proposals"].append(item)
    for bucket in ("links", "proposals"):
        plan[bucket].sort(key=lambda x: (x["canonical"], x["member"]))
    return plan


def _reason(evidence: dict) -> str:
    parts = []
    if evidence.get("who_where"):
        parts.append("shared who/where")
    if evidence.get("values"):
        parts.append(f"{evidence['values']} equal value(s)")
    if evidence.get("name_exact"):
        parts.append("same name")
    elif evidence.get("name"):
        parts.append(f"name similarity {evidence['name']}")
    if evidence.get("after_document"):
        parts.append("twin dated after the mentioning document")
    if evidence.get("document_date_unknown"):
        parts.append("the mentioning document has no date")
    return "undated twin: " + ", ".join(parts)


def sweep(domains, *, dry_run: bool = False) -> dict:
    """Run the sweep: strong unique twins are linked (one `same_as.yaml` write, one rebuild), the rest are
    proposed (`source="twins"`). `dry_run` reads and plans only. Raises `ValueError` while the ingest
    worker runs (a real run only)."""
    from artmind import projection, same_as
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching
    from artmind.graph_query import neo4j_session
    from artmind.sameas import identity_refusal, propose
    from artmind.vault import RELATIVE, vault_ref

    domains = [domains] if isinstance(domains, str) else list(domains)
    if not dry_run:
        from artmind.backfill import refuse_while_worker_runs

        try:
            refuse_while_worker_runs()
        except ValueError as e:
            raise WorkerRunning(str(e)) from e
    plan = plan_sweep(domains)
    skipped: list[dict] = list(plan.get("skipped") or [])

    groups = same_as.load_groups()
    link = set(same_as.link_canonicals())
    claimed = {k for g in groups for k in g}
    members_of_links = {k for g in groups if g[0] in link for k in g[1:]}
    acceptable_links, acceptable_proposals = [], []
    planned_members: set = set()
    planned_canonicals: set = set()
    for item in plan["links"]:
        c, m = _key(item["canonical"]), _key(item["member"])
        refusal = identity_refusal(c, [m], mode="link")
        if refusal is None and (m in planned_canonicals or c in planned_members):
            refusal = "chain; resolves on the next sweep"
        if refusal is None and m in claimed:
            refusal = "member already in a same-as group"
        if refusal is None and c in members_of_links:
            refusal = "canonical is itself a member of a link group"
        if refusal is None and c in claimed and c not in link:
            refusal = "canonical already in a merge group"
        if refusal:
            skipped.append({**{k: item[k] for k in ("member", "canonical")}, "reason": refusal})
            continue
        claimed.add(m)
        planned_members.add(m)
        planned_canonicals.add(c)
        acceptable_links.append(item)
    for item in plan["proposals"]:
        c, m = _key(item["canonical"]), _key(item["member"])
        refusal = identity_refusal(c, [m], mode="link")
        if refusal:
            skipped.append({**{k: item[k] for k in ("member", "canonical")}, "reason": refusal})
        else:
            acceptable_proposals.append(item)

    effect = Effect(
        summary=(f"Link {len(acceptable_links)} undated twin(s) to their dated canonicals and propose "
                 f"{len(acceptable_proposals)} more; both entities of each pair stay."),
        changes=[
            Change("same_as_link", len(acceptable_links),
                   [{"member": x["member"], "canonical": x["canonical"]} for x in acceptable_links]),
            Change("same_as_proposal", len(acceptable_proposals),
                   [{"member": x["member"], "canonical": x["canonical"]} for x in acceptable_proposals]),
        ],
        stale_topics=topics_touching(entity_keys=[k for x in acceptable_links for k in (x["member"], x["canonical"])]),
        reversible=True, undo="artmind sameas unlink --member <key>, for each linked member",
        travels=True, records=[vault_ref(RELATIVE.same_as)],
    )
    result = {"domains": domains, "classes": plan["classes"], "scanned": plan["scanned"],
              "ambiguous": plan["ambiguous"], "links": acceptable_links, "proposals": acceptable_proposals,
              "skipped": skipped, "warnings": plan["warnings"], "effect": effect.to_json()}
    if dry_run:
        return result

    if acceptable_links:
        new_groups = [list(g) for g in groups]
        for item in acceptable_links:
            c, m = _key(item["canonical"]), _key(item["member"])
            existing = next((g for g in new_groups if g[0] == c), None)
            if existing is not None:
                existing.append(m)
            else:
                new_groups.append([c, m])
            link.add(c)
        same_as.save_groups(new_groups, link=link)
    proposed = 0
    if acceptable_proposals:
        with neo4j_session() as session:
            for item in acceptable_proposals:
                pid = propose(session, _key(item["canonical"]), [_key(item["member"])], source="twins",
                              reason=_reason(item["evidence"]), mode="link")
                if pid:
                    proposed += 1
    result["proposed"] = proposed
    if acceptable_links:
        keys = [k for x in acceptable_links for k in (_key(x["member"]), _key(x["canonical"]))]
        result["projection"] = projection.rebuild_in_batches(list(dict.fromkeys(keys)))
        from artmind.sameas import _rebuild_mart

        _rebuild_mart({k[2] for k in (_key(x[s]) for x in acceptable_links for s in ("member", "canonical"))})
    return result

"""Supersession proposals -- the adjudicator's `superseded` verdict, held for a person.

Superseding a document retires it, and a retired document leaves vector search, so a
wrong verdict silently removes evidence. The conflict adjudicator therefore never
applies one (study bug F2: both documents it retired in the banking pilot shared a topic
and were not versions of one another). It writes a proposal; `ingest
supersession-proposals accept` applies it through `temporal.apply_supersession`, `reject`
closes it. A declaration in the documents (`ingest detect-supersession`) or a person
(`ingest supersede`) are the only other ways a supersession is applied.

A proposal is one JSON file, `.artmind/data/curation/supersession_proposals/<id>.json`
(written like every curation record: atomic, sorted keys, one file per record, so it
travels with the vault). It is not a registered curation `Kind`: it has no graph form, so
`vault sync` has nothing to apply.

    {"id", "newer_doc_id", "older_doc_id", "newer_name", "older_name",
     "documents": [{"id", "name", "domain"}, x2], "domains",
     "direction_by": "metadata" | "effective_date" | null,
     "aspect", "evidence_a", "evidence_b", "model", "proposed_at",
     "status": "open" | "accepted" | "rejected", "decided_at"}

`newer_*` / `older_*` are null (and `direction_by` null) when neither the documents'
metadata nor their dates say which replaces the other: the person names the newer one
when accepting. The id is sha1 of `newer|older`, or of the sorted pair when the direction
is undecided, so re-detecting a pair rewrites nothing and a rejected proposal is never
reopened (the record on disk wins over a fresh detection, as conflicts do).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from artmind import curation_records

NAME = "supersession_proposals"
STATUSES = ("open", "accepted", "rejected")

#: `detected_by` of a supersession a person accepted from a proposal.
REVIEWED = "adjudicator-reviewed"


def proposal_id(doc_a: str, doc_b: str) -> str:
    """sha1 of the sorted document-id pair. The direction lives in the record only, so a pair
    whose direction was undecided and later decided (or flipped) is still the same proposal
    and a rejected one is never reopened."""
    return hashlib.sha1("|".join(sorted((doc_a, doc_b))).encode("utf-8")).hexdigest()


def direction_basis(side_a: dict, side_b: dict) -> str | None:
    """Why the direction is known: `metadata` (links or status) or `effective_date`;
    None when `supersession_direction.decide` cannot say."""
    from artmind import supersession_direction as sd

    if sd.decide(side_a, side_b) is None:
        return None
    if sd.decide({**side_a, "_valid_from": None}, {**side_b, "_valid_from": None}) is not None:
        return "metadata"
    return "effective_date"


_LINKED = (
    "MATCH (x)-[s:SUPERSEDES]-(y) WHERE x.id = $a AND y.id = $b AND (x:Document OR x:DocumentHistory) "
    "RETURN count(s) AS n"
)


def _evidence_ids(chunks: list) -> list[dict]:
    """Chunk and document ids only (no chunk text), like a conflict record."""
    return [{"chunk_id": c.get("id") or c.get("chunk_id"), "doc_id": c.get("doc_id")} for c in chunks or []]


def propose(side_a: dict, side_b: dict, verdict: dict, evidence_a: list, evidence_b: list, model: str,
            session=None) -> dict:
    """Write the proposal for two documents (`{id, name, domain, meta, _valid_from, ...}`) and
    return `{"proposed": id, "status": ..., "new": bool}`. An existing record is kept as it is;
    a pair a `SUPERSEDES` edge already links (checked through `session`) gets no proposal
    (status `already_superseded`)."""
    from artmind import supersession_direction as sd

    decided = sd.decide(side_a, side_b)
    newer, older = decided if decided else (None, None)
    pid = proposal_id(side_a["id"], side_b["id"])
    existing = curation_records.read_record(NAME, pid)
    if existing is not None:
        return {"proposed": pid, "status": existing.get("status", "open"), "new": False}
    if session is not None:
        row = session.run(_LINKED, a=side_a["id"], b=side_b["id"]).single()
        if row and row.get("n"):
            return {"proposed": None, "status": "already_superseded", "new": False}
    documents = [{"id": s["id"], "name": s.get("name") or "", "domain": s.get("domain")} for s in (side_a, side_b)]
    record = {
        "id": pid,
        "newer_doc_id": newer["id"] if newer else None,
        "older_doc_id": older["id"] if older else None,
        "newer_name": (newer.get("name") or None) if newer else None,
        "older_name": (older.get("name") or None) if older else None,
        "documents": documents,
        "domains": sorted({d["domain"] for d in documents if d["domain"]}),
        "direction_by": direction_basis(side_a, side_b) if decided else None,
        "aspect": verdict.get("aspect") or "",
        "evidence": [{"side": "a", **e} for e in _evidence_ids(evidence_a)]
                    + [{"side": "b", **e} for e in _evidence_ids(evidence_b)],
        "model": model,
        "proposed_at": datetime.now(timezone.utc).isoformat(),
        "status": "open",
        "decided_at": None,
    }
    curation_records.write_record(NAME, record)
    return {"proposed": pid, "status": "open", "new": True}


def read_all() -> list[dict]:
    """Every proposal file in this working tree, oldest first."""
    folder = curation_records.curation_dir() / NAME
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        record = curation_records.parse(path.read_bytes())
        if record is not None:
            out.append(record)
    return sorted(out, key=lambda r: (str(r.get("proposed_at") or ""), r["id"]))


def list_proposals(status: str = "open", domains: list[str] | None = None) -> list[dict]:
    """Proposals of one `status` (`all` for every one), those touching `domains` when given."""
    rows = []
    for record in read_all():
        if status != "all" and record.get("status") != status:
            continue
        if domains and not any(_in_domain(d, domains) for d in record.get("domains") or []):
            continue
        rows.append(record)
    return rows


def _in_domain(domain: str, wanted: list[str]) -> bool:
    """Equal to a wanted domain or a dotted child of it (no graph read)."""
    return any(domain == w or domain.startswith(w + ".") for w in wanted)


def _load(proposal: str) -> dict:
    record = curation_records.read_record(NAME, proposal)
    if record is None:
        raise ValueError(f"No supersession proposal {proposal!r}. List them with `artmind ingest supersession-proposals list`.")
    return record


def _direction(record: dict, newer: str | None) -> tuple[str, str]:
    """`(newer_doc_id, older_doc_id)`: `newer` (a document name or id of the proposal) when
    given, else the proposal's own direction."""
    docs = record.get("documents") or []
    if newer:
        picked = [d for d in docs if newer in (d["id"], d["name"])]
        if len(picked) != 1:
            raise ValueError(
                f"--newer {newer!r} names {'none' if not picked else 'both'} of the proposal's documents "
                f"({', '.join(repr(d['name'] or d['id']) for d in docs)}); a document name or id is accepted."
            )
        other = [d for d in docs if d is not picked[0]]
        return picked[0]["id"], other[0]["id"]
    if record.get("newer_doc_id") and record.get("older_doc_id"):
        return record["newer_doc_id"], record["older_doc_id"]
    raise ValueError(
        "The direction of this proposal is undecided: pass --newer NAME with the document that replaces the other "
        f"({', '.join(repr(d['name'] or d['id']) for d in docs)})."
    )


_DOCS = (
    "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id IN $ids RETURN DISTINCT d.id AS id"
)


def _require_documents(newer_id: str, older_id: str, record: dict) -> None:
    """Both documents must still exist (live or retired); a missing one is named."""
    from artmind.graph_query import read_session

    with read_session() as session:
        found = {r["id"] for r in session.run(_DOCS, ids=[newer_id, older_id]).data()}
    names = {d["id"]: d.get("name") or d["id"] for d in record.get("documents") or []}
    missing = [names.get(i, i) for i in (newer_id, older_id) if i not in found]
    if missing:
        raise ValueError(f"Document(s) no longer in the graph: {', '.join(repr(m) for m in missing)}; "
                         "the proposal cannot be accepted.")


def _with_proposal_file(effect: dict, proposal_id_: str) -> dict:
    """The supersession `effect`, plus the proposal file it also changes; reversible by `unsupersede`."""
    from artmind.vault import RELATIVE, vault_ref

    ref = vault_ref(RELATIVE.curation_record(NAME, proposal_id_))
    return {**effect, "records": [*effect.get("records", []), ref]}


def _require_open(record: dict, verb: str) -> None:
    if record.get("status") != "open":
        raise ValueError(f"Proposal {record['id']} is already {record.get('status')}; it cannot be {verb}ed.")


def accept(proposal: str, newer: str | None = None, dry_run: bool = False) -> dict:
    """Apply the proposal's supersession (`detected_by="adjudicator-reviewed"`) and mark it
    accepted. `dry_run` reads only and returns the `effect`."""
    from artmind import supersession_records
    from artmind.temporal import apply_supersession, supersession_effect

    record = _load(proposal)
    _require_open(record, "accept")
    newer_id, older_id = _direction(record, newer)
    _require_documents(newer_id, older_id, record)
    effect = _with_proposal_file(supersession_effect(newer_id, older_id, "document", None), record["id"])
    if dry_run:
        return {"proposal": record["id"], "newer": newer_id, "older": older_id, "scope": "document",
                "effect": effect, "dry_run": True}
    # An edge already on record (a person's, a detector's) keeps its own `detected_by`.
    existing = curation_records.read_record(
        "supersessions", supersession_records.record_id(newer_id, older_id, "document")) or {}
    applied = apply_supersession(newer_id, older_id, "document", None,
                                 detected_by=existing.get("detected_by") or REVIEWED)
    names = {d["id"]: d["name"] for d in record.get("documents") or []}
    curation_records.write_record(NAME, {
        **record, "status": "accepted", "decided_at": datetime.now(timezone.utc).isoformat(),
        "newer_doc_id": newer_id, "older_doc_id": older_id,
        "newer_name": names.get(newer_id) or None, "older_name": names.get(older_id) or None,
    })
    return {"proposal": record["id"], **applied, "effect": effect}


def reject(proposal: str, dry_run: bool = False) -> dict:
    """Mark the proposal rejected; nothing else is written."""
    from artmind.cli_conventions import Change, Effect
    from artmind.vault import RELATIVE, vault_ref

    record = _load(proposal)
    _require_open(record, "reject")
    names = [d["name"] or d["id"] for d in record.get("documents") or []]
    effect = Effect(
        summary=f"Reject the proposal that one of {' / '.join(repr(n) for n in names)} supersedes the other; "
                "nothing is superseded or retired, and a later detection does not reopen it.",
        changes=[Change("proposal_reject", 1, [{"proposal": record["id"], "documents": names}])],
        reversible=False, travels=True,
        records=[vault_ref(RELATIVE.curation_record(NAME, record["id"]))],
    ).to_json()
    if dry_run:
        return {"proposal": record["id"], "effect": effect, "dry_run": True}
    curation_records.write_record(NAME, {**record, "status": "rejected", "decided_at": datetime.now(timezone.utc).isoformat()})
    return {"proposal": record["id"], "status": "rejected", "effect": effect}


_APPLIED = """
MATCH (n)-[s:SUPERSEDES]->(o)
WHERE s.detected_by = 'adjudicator' AND (n:Document OR n:DocumentHistory) AND (o:Document OR o:DocumentHistory)
RETURN n.id AS newer_id, n.name AS newer, o.id AS older_id, o.name AS older, s.scope AS scope,
       s.effective AS effective, s.record_id AS record_id, n._domain AS newer_domain, o._domain AS older_domain,
       o:DocumentHistory AS older_retired
ORDER BY o.name, n.name
"""


def list_applied(domains: list[str] | None = None) -> list[dict]:
    """Supersessions an earlier adjudicator applied on its own (`detected_by: adjudicator`),
    each with the `ingest unsupersede` command that undoes it."""
    import shlex

    from artmind import supersession_records
    from artmind.graph_query import expand_domain_family, read_session

    scope = set()
    for d in domains or []:
        scope.update(expand_domain_family(d))
    with read_session() as session:
        rows = session.run(_APPLIED).data()
    out = []
    for r in rows:
        pair_domains = sorted({d for d in (r.get("newer_domain"), r.get("older_domain")) if d})
        if scope and not scope.intersection(pair_domains):
            continue
        rid = r.get("record_id") or supersession_records.record_id(
            r["newer_id"], r["older_id"], r.get("scope") or "document")
        out.append({
            "newer": r["newer"], "older": r["older"], "newer_id": r["newer_id"], "older_id": r["older_id"],
            "scope": r.get("scope"), "effective": r.get("effective"), "domains": pair_domains,
            "older_retired": bool(r.get("older_retired")),
            "record_id": rid,
            "undo": "artmind ingest unsupersede --id " + shlex.quote(rid),
        })
    return out

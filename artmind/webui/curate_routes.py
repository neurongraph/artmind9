"""Admin-console routes for the Curate tab (spec 2026-11-12 §2).

Thin: every route calls the library function the CLI calls and returns its `effect`.
A write with `dry_run: true` writes nothing. Neo4j work runs off the event loop.
Library calls are module-level wrappers so tests can replace them.
"""
from __future__ import annotations

import asyncio
import os
import threading

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from artmind.webui.data_model_gate import data_model_gate

_sweep: dict = {"state": "idle"}
_propose: dict = {"state": "idle"}


# ── pure helpers ─────────────────────────────────────────────────────
def parse_member(key: str) -> dict:
    parts = str(key).split("|")
    name, cls, domain = (parts + ["", "", ""])[:3] if len(parts) < 3 else (parts[0], parts[1], parts[2])
    return {"key": key, "name": name, "class": cls, "domain": domain}


def domain_matches(member_domain: str, wanted: str) -> bool:
    return member_domain == wanted or member_domain.startswith(wanted + ".")


def classify_proposal(proposal: dict) -> dict:
    """Row for the pane: parsed members and Merge/Link, as `sameas._plan_group` decides it
    at approve time (spec §2.2): a `mode: link` proposal is a link; a merge-mode one is a merge when
    members share class and domain, else a link."""
    members = [parse_member(m) for m in proposal.get("members") or []]
    mode = proposal.get("mode") or "merge"
    same = len({(m["class"], m["domain"]) for m in members}) <= 1
    action = "link" if mode == "link" else ("merge" if same else "link")
    return {
        "id": proposal.get("id"), "canonical": proposal.get("canonical"), "members": members,
        "reason": proposal.get("reason") or "", "source": proposal.get("source") or "",
        "status": proposal.get("status"), "detected_at": proposal.get("detected_at"),
        "resolution_reason": proposal.get("resolution_reason"),
        "class": members[0]["class"] if members else "", "action": action, "mode": mode,
    }


# ── library wrappers (replaced in tests) ─────────────────────────────
def _list_proposals(status):
    from artmind import sameas
    return sameas.list_proposals(status)


def _proposal(pid):
    from artmind import sameas
    return sameas.get_proposal(pid)


def _approve_many(ids, canonical, dry_run):
    from artmind import sameas
    return sameas.approve_many(ids, canonical=canonical, dry_run=dry_run)


def _link_groups() -> list:
    from artmind import same_as
    return [[same_as.key_string(k) for k in g] for g in same_as.load_link_groups()]


def _unlink(member, dry_run):
    from artmind import sameas
    return sameas.unlink(member, dry_run=dry_run)


def _reject(pid, reason, dry_run):
    from artmind import sameas
    return sameas.reject(pid, reason, dry_run=dry_run)


def _evidence(key: str) -> list[dict]:
    from artmind.conflicts import gather_evidence
    from artmind.graph_query import neo4j_session
    from artmind.observations import entity_id

    parts = tuple(key.split("|"))
    if len(parts) != 3:
        return []
    with neo4j_session() as session:
        return gather_evidence(session, entity_id(parts), 3)


def _open_conflicts() -> int:
    from artmind.cli import _get_available_domains
    from artmind.graph_query import list_conflicts

    domains = _get_available_domains()
    return len(list_conflicts(domains, status="open")["rows"]) if domains else 0


def _projection_status() -> dict:
    from artmind import projection
    from artmind.graph_query import read_session

    with read_session() as session:
        return session.execute_read(projection.status)


def _plan_sweep() -> dict:
    from artmind import projection
    return projection.plan_full_rebuild(None)


def _run_sweep() -> dict:
    from artmind.ingest import rebuild_and_sweep_all
    return rebuild_and_sweep_all()


# ── request models ───────────────────────────────────────────────────
class ApproveRequest(BaseModel):
    ids: list[str]
    canonical: str | None = None
    dry_run: bool = True


class UnlinkRequest(BaseModel):
    member: str
    dry_run: bool = True


class RejectRequest(BaseModel):
    ids: list[str]
    reason: str
    dry_run: bool = True


class SweepRequest(BaseModel):
    dry_run: bool = True


# ── CLI bridge: commands whose logic lives in a Click body run in process (output unchanged) ──
_cli_lock = threading.Lock()


def _cli(args: list[str]) -> dict:
    """Run `artmind <args> --compact` in process and return its JSON; a failure raises ValueError."""
    import json

    from click.testing import CliRunner

    from artmind.cli import cli

    with _cli_lock:
        result = CliRunner().invoke(cli, [*args, "--compact"])
    if result.exit_code != 0:
        text = " ".join(ln.strip(" │╭╮╰╯─") for ln in (result.output or "").splitlines())
        text = " ".join(text.replace("Error", "", 1).split())
        raise ValueError(text or f"artmind {' '.join(args)} failed")
    return json.loads(result.stdout)


def _sample(column: dict):
    """A column's distinct_sample, from its profile (a JSON string or dict)."""
    import json

    profile = column.get("profile_json") or column.get("profile") or {}
    if isinstance(profile, str):
        try:
            profile = json.loads(profile)
        except ValueError:
            return None
    return (profile or {}).get("distinct_sample") or column.get("distinct_sample")


# ── more library wrappers ────────────────────────────────────────────
def _domains_for(domain: str) -> list[str]:
    from artmind.cli import _get_available_domains

    return [domain] if domain else _get_available_domains()


def _list_conflicts(status, domain):
    from artmind.graph_query import list_conflicts

    domains = _domains_for(domain)
    return list_conflicts(domains, status=status)["rows"] if domains else []


def _closed_documents(doc_ids) -> set:
    """Documents that carry a valid_to (an older version): one side of a conflict may be stale."""
    from artmind.graph_query import neo4j_session

    if not doc_ids:
        return set()
    with neo4j_session() as session:
        rows = session.run(
            "MATCH (d:Document) WHERE d.id IN $ids AND d._valid_to IS NOT NULL "
            "OR (d.id IN $ids AND EXISTS { MATCH (:Document)-[:SUPERSEDES]->(d) }) RETURN DISTINCT d.id AS id",
            ids=list(doc_ids),
        ).data()
    return {r["id"] for r in rows}


def _resolve_conflict(cid, status, reason, dry_run):
    from artmind.conflicts import resolve_conflict

    return resolve_conflict(cid, status, reason, dry_run=dry_run)


def _describe(domain, table, column, text, dry_run):
    from artmind import table_metadata

    return table_metadata.describe(domain, table, text, column, dry_run=dry_run)


def _descriptions(domain, table):
    from artmind import table_metadata

    return table_metadata.read(domain, table)


def _check_op(op) -> None:
    if op.kind == "mapping":
        if op.action not in ("confirm", "clear", "set"):
            raise ValueError("mapping action must be confirm, clear or set")
        if not op.column:
            raise ValueError("a mapping needs a column")
        if op.action != "clear" and not op.entity_class:
            raise ValueError(f"{op.column}: entity_class is required")
    elif op.kind == "bridge":
        if op.action not in ("confirm", "clear") or not op.column:
            raise ValueError("a bridge op needs a column and the action confirm or clear")
    elif op.kind != "describe":
        raise ValueError(f"unknown op kind {op.kind!r}")


def _batch_words(ops) -> str:
    counts: dict[str, int] = {}
    for op in ops:
        key = {"describe": "describe"}.get(op.kind) or f"{op.action} {op.kind}"
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{k} x{n}" for k, n in counts.items())


def _apply_batch(table, domain, ops):
    """Run each op in turn; one failing op does not stop the rest. Returns per-op outcomes."""
    results = []
    for op in ops:
        label = f"{op.kind} {op.action} {op.column or table}".replace("  ", " ")
        try:
            if op.kind == "describe":
                _describe(domain, table, op.column, op.text, False)
            else:
                _table_write(op.kind, table, domain, op.action, op.column, op.entity_class)
            results.append({"op": label, "ok": True})
        except ValueError as exc:
            results.append({"op": label, "ok": False, "error": str(exc)})
    return results


def _effect(summary: str, **more) -> dict:
    return {"summary": summary, **more}


def _table_write(kind, table, domain, action, column, value):
    """The registry writes behind `db mappings|bridge|grain` (no dry run exists for them)."""
    from artmind.cli import _reexport_table_meta, _resolve_table_row
    from artmind.structured import registry as reg

    row = _resolve_table_row(table, (domain,) if domain else ())
    tid = row["id"]
    if kind == "mapping":
        if action == "confirm":
            if reg.set_mapping_confirmed(tid, column, value, True) == 0:
                raise ValueError(f"no mapping for column {column!r} / class {value!r}")
        elif action == "set":
            reg.upsert_mapping(tid, column, value, 1.0, confirmed=True)
        else:
            reg.clear_mappings(tid, column)
    elif kind == "bridge":
        if action == "confirm":
            if reg.set_column_role_confirmed(tid, column, True) == 0:
                raise ValueError(f"no bridge column {column!r} on {table!r}")
        else:
            reg.clear_column_roles(tid, column)
    else:
        reg.set_grain(tid, value, confirmed=True)
    _reexport_table_meta(tid)
    return {"table": table, "domain": row["domain"], "done": True}


# ── request models (steps 2-5) ───────────────────────────────────────
class CloseRequest(BaseModel):
    status: str
    reason: str
    dry_run: bool = True


class MappingRequest(BaseModel):
    domain: str = ""
    action: str
    column: str
    entity_class: str | None = None
    dry_run: bool = True


class GrainRequest(BaseModel):
    domain: str = ""
    grain: str
    dry_run: bool = True


class DescribeRequest(BaseModel):
    domain: str
    column: str | None = None
    text: str = ""
    dry_run: bool = True


class BatchOp(BaseModel):
    kind: str                      # mapping | bridge | describe
    action: str = ""               # mapping: confirm|clear|set; bridge: confirm|clear
    column: str | None = None
    entity_class: str | None = None
    text: str = ""


class BatchRequest(BaseModel):
    domain: str = ""
    ops: list[BatchOp]
    dry_run: bool = True


class BridgeRequest(BaseModel):
    domain: str = ""
    action: str
    column: str
    dry_run: bool = True


class DomainRequest(BaseModel):
    domain: str


class MartMemberRequest(BaseModel):
    domain: str
    dimension: str
    member: str
    levels: dict[str, str]
    dry_run: bool = True


class MartBuildRequest(BaseModel):
    domain: str
    dry_run: bool = True


class MartOp(BaseModel):
    action: str                       # accept | reject
    id: str
    levels: dict[str, str] | None = None


class MartBatchRequest(BaseModel):
    domain: str
    ops: list[MartOp]
    dry_run: bool = True


def _mart_declaration(domain: str):
    from artmind.mart.declaration import load_declaration

    decl = load_declaration(domain)
    if decl is None:
        raise ValueError(f"no mart declaration for {domain!r}")
    return decl


def _mart_vocabulary(domain: str) -> dict:
    from artmind.mart import review

    return review.vocabulary(_mart_declaration(domain))


VOCABULARY_ACTIONS = ("accept", "reject", "rename", "merge", "split")


class VocabularyRequest(BaseModel):
    domain: str
    id: str = ""                      # the entry (merge: the one kept)
    drop_id: str = ""                 # merge: folded into `id`
    name: str = ""                    # rename, split
    alias: str = ""                   # split
    aliases: list[str] = []           # accept
    disambiguator: str = ""           # split
    narrator: bool = False            # accept
    dry_run: bool = True


class VocabularyBatchOp(BaseModel):
    action: str
    id: str = ""
    drop_id: str = ""
    name: str = ""
    alias: str = ""
    aliases: list[str] = []
    disambiguator: str = ""
    type: str = ""                    # retype; accept and reclass may carry one
    cls: str = Field("", alias="class")   # reclass: the class the entry moves to

    model_config = ConfigDict(populate_by_name=True)


class VocabularyBatchRequest(BaseModel):
    domain: str
    ops: list[VocabularyBatchOp]
    dry_run: bool = True


class ProposeRequest(BaseModel):
    domain: str
    match: str = ""
    dry_run: bool = True


def vocabulary_args(action: str, req: VocabularyRequest) -> list[str]:
    """The `artmind vocabulary <action>` argv for a pane request; ValueError on a missing argument."""
    need = {"accept": ("id",), "reject": ("id",), "rename": ("id", "name"), "merge": ("id", "drop_id"),
            "split": ("id", "alias")}[action]
    for field in need:
        if not str(getattr(req, field)).strip():
            raise ValueError(f"{action} needs {field}")
    args = ["vocabulary", action, req.id.strip()]
    if action == "merge":
        args.append(req.drop_id.strip())
    args += ["--domain", req.domain]
    if action == "accept":
        for a in req.aliases:
            args += ["--alias", a]
        if req.narrator:
            args.append("--narrator")
    elif action == "rename":
        args += ["--name", req.name.strip()]
    elif action == "split":
        args += ["--alias", req.alias.strip()]
        if req.name.strip():
            args += ["--name", req.name.strip()]
        if req.disambiguator.strip():
            args += ["--disambiguator", req.disambiguator.strip()]
    if req.dry_run:
        args.append("--dryRun")
    return args


def _vocabulary_status(domain: str):
    from artmind.vocabulary import status

    return status.safe_status(domain)


def _vocabulary_pending_total() -> int:
    """Pending names across every staged domain (the overview strip)."""
    from artmind.vocabulary import status

    total = 0
    for domain in status.staged_domains():
        s = status.safe_status(domain)
        total += int((s or {}).get("pending") or 0)
    return total


def _run_propose_job(args: list[str]) -> None:
    try:
        _propose.update(state="done", result=_cli(args))
    except Exception as exc:  # noqa: BLE001 - shown to the operator
        _propose.update(state="failed", error=str(exc))


def _run_sweep_job() -> None:
    try:
        _sweep.update(state="done", result=_run_sweep())
    except Exception as exc:  # noqa: BLE001 - shown to the operator
        _sweep.update(state="failed", error=str(exc))


def register_curate_routes(app: FastAPI) -> FastAPI:
    @app.get("/api/curate/overview")
    async def overview():
        warnings: list[str] = []
        out: dict = {"sameas_open": None, "conflicts_open": None, "drift": None, "vocabulary_pending": None}
        for key, label, fn, pick in (
            ("sameas_open", "same-as", lambda: _list_proposals("open"), len),
            ("conflicts_open", "conflicts", _open_conflicts, lambda v: v),
            ("drift", "projection", _projection_status, lambda v: bool(v.get("drift"))),
            ("vocabulary_pending", "vocabulary", _vocabulary_pending_total, lambda v: v),
        ):
            try:
                out[key] = pick(await asyncio.to_thread(fn))
            except Exception as exc:  # noqa: BLE001 - a queue that cannot be read says so
                warnings.append(f"{label}: could not read ({exc})")
        out["warnings"] = warnings
        return out

    @app.get("/api/curate/sameas")
    async def sameas_list(status: str = "open", domain: str = "", source: str = ""):
        rows = [classify_proposal(p) for p in await asyncio.to_thread(_list_proposals, status)]
        if domain:
            rows = [r for r in rows if any(domain_matches(m["domain"], domain) for m in r["members"])]
        if source:
            rows = [r for r in rows if r["source"] == source]
        return {"status": status, "rows": rows}

    @app.get("/api/curate/sameas/links")
    async def sameas_links(domain: str = ""):
        rows = []
        for group in await asyncio.to_thread(_link_groups):
            canonical, members = parse_member(group[0]), [parse_member(k) for k in group[1:]]
            if domain and not any(domain_matches(m["domain"], domain) for m in [canonical, *members]):
                continue
            rows.append({"canonical": canonical, "members": members})
        return {"rows": rows}

    @app.post("/api/curate/sameas/unlink", dependencies=[Depends(data_model_gate)])
    async def sameas_unlink(req: UnlinkRequest):
        try:
            return await asyncio.to_thread(_unlink, req.member, req.dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/curate/sameas/{pid}/evidence")
    async def sameas_evidence(pid: str):
        proposal = await asyncio.to_thread(_proposal, pid)
        if not proposal:
            raise HTTPException(status_code=404, detail=f"no proposal {pid}")
        members = []
        for m in classify_proposal(proposal)["members"]:
            m["evidence"] = await asyncio.to_thread(_evidence, m["key"])
            members.append(m)
        return {"id": pid, "members": members}

    @app.post("/api/curate/sameas/approve", dependencies=[Depends(data_model_gate)])
    async def sameas_approve(req: ApproveRequest):
        if not req.ids:
            raise HTTPException(status_code=400, detail="no proposals selected")
        if req.canonical and len(req.ids) != 1:
            raise HTTPException(status_code=400, detail="a canonical override applies to one proposal")
        try:
            return await asyncio.to_thread(_approve_many, req.ids, req.canonical, req.dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/curate/sameas/reject", dependencies=[Depends(data_model_gate)])
    async def sameas_reject(req: RejectRequest):
        if not req.reason.strip():
            raise HTTPException(status_code=400, detail="a reason is required")
        results = []
        for pid in req.ids:
            try:
                results.append(await asyncio.to_thread(_reject, pid, req.reason.strip(), req.dry_run))
            except ValueError as exc:
                results.append({"id": pid, "error": str(exc)})
        return {"dry_run": req.dry_run, "results": results}

    @app.post("/api/curate/sweep", status_code=200, dependencies=[Depends(data_model_gate)])
    async def sweep(req: SweepRequest):
        if req.dry_run:
            return {"dry_run": True, "plan": await asyncio.to_thread(_plan_sweep)}
        if _sweep.get("state") == "running":
            raise HTTPException(status_code=409, detail="a sweep is already running")
        _sweep.clear()
        _sweep["state"] = "running"
        threading.Thread(target=_run_sweep_job, daemon=True).start()
        return {"dry_run": False, "state": "running"}

    @app.get("/api/curate/sweep")
    async def sweep_status():
        return dict(_sweep)

    # ── conflicts ────────────────────────────────────────────────────
    @app.get("/api/curate/conflicts")
    async def conflicts_list(status: str = "open", domain: str = ""):
        rows = await asyncio.to_thread(_list_conflicts, status, domain)
        ids = {e["doc_id"] for r in rows for e in r.get("evidence") or [] if e.get("doc_id")}
        closed = await asyncio.to_thread(_closed_documents, ids)
        groups: dict[str, list] = {}
        for r in rows:
            r = dict(r)
            r["older_side_docs"] = sorted({e["doc_id"] for e in r.get("evidence") or [] if e.get("doc_id") in closed})
            groups.setdefault((r.get("conflict") or {}).get("aspect") or "", []).append(r)
        return {"status": status, "groups": [{"aspect": a, "rows": g} for a, g in groups.items()]}

    @app.post("/api/curate/conflicts/{cid}/close", dependencies=[Depends(data_model_gate)])
    async def conflict_close(cid: str, req: CloseRequest):
        if not req.reason.strip():
            raise HTTPException(status_code=400, detail="a reason is required")
        try:
            return await asyncio.to_thread(_resolve_conflict, cid, req.status, req.reason.strip(), req.dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── structured tables ────────────────────────────────────────────
    @app.get("/api/curate/tables")
    async def tables_list(domain: str = ""):
        scope = ["--domain", domain] if domain else []
        try:
            review = await asyncio.to_thread(_cli, ["db", "review", *scope])
            schema = await asyncio.to_thread(_cli, ["db", "schema", *scope])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cols = {t["table_name"]: t.get("columns") or [] for t in schema.get("tables", [])}
        for t in review.get("tables", []):
            try:
                t["descriptions"] = await asyncio.to_thread(_descriptions, t.get("domain") or domain, t["table"])
            except ValueError:
                t["descriptions"] = {"description": "", "columns": {}}
            t["column_names"] = [c["name"] for c in cols.get(t["table"], [])]
            t["samples"] = {c["name"]: _sample(c) for c in cols.get(t["table"], []) if _sample(c)}
        return review

    async def _table_op(kind, table, domain, action, column, value, dry_run, words):
        if dry_run:
            return {"dry_run": True, "effect": _effect(words, reversible=False)}
        try:
            return await asyncio.to_thread(_table_write, kind, table, domain, action, column, value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/curate/tables/{table}/mapping", dependencies=[Depends(data_model_gate)])
    async def table_mapping(table: str, req: MappingRequest):
        if req.action not in ("confirm", "clear", "set"):
            raise HTTPException(status_code=400, detail="action must be confirm, clear or set")
        if req.action != "clear" and not req.entity_class:
            raise HTTPException(status_code=400, detail="entity_class is required")
        words = {
            "confirm": f"Confirm column {req.column} as {req.entity_class} on {table}.",
            "set": f"Set column {req.column} to {req.entity_class} (confirmed) on {table}.",
            "clear": f"Clear every class mapped to column {req.column} on {table}.",
        }[req.action]
        return await _table_op("mapping", table, req.domain, req.action, req.column, req.entity_class, req.dry_run, words)

    @app.post("/api/curate/tables/{table}/grain", dependencies=[Depends(data_model_gate)])
    async def table_grain(table: str, req: GrainRequest):
        words = f"Confirm {table}'s grain as {req.grain}."
        return await _table_op("grain", table, req.domain, "set", None, req.grain, req.dry_run, words)

    @app.post("/api/curate/tables/{table}/bridge", dependencies=[Depends(data_model_gate)])
    async def table_bridge(table: str, req: BridgeRequest):
        if req.action not in ("confirm", "clear"):
            raise HTTPException(status_code=400, detail="action must be confirm or clear")
        words = f"{req.action.capitalize()} the bridge role of column {req.column} on {table}."
        return await _table_op("bridge", table, req.domain, req.action, req.column, None, req.dry_run, words)

    @app.post("/api/curate/tables/{table}/batch", dependencies=[Depends(data_model_gate)])
    async def table_batch(table: str, req: BatchRequest):
        if not req.ops:
            raise HTTPException(status_code=400, detail="nothing selected")
        try:
            for op in req.ops:
                _check_op(op)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        words = f"On {table}: {_batch_words(req.ops)}."
        if req.dry_run:
            return {"dry_run": True, "effect": _effect(words, reversible=False)}
        results = await asyncio.to_thread(_apply_batch, table, req.domain, req.ops)
        failed = [r for r in results if not r["ok"]]
        if failed:
            raise HTTPException(status_code=400, detail=f"{len(results) - len(failed)} done, {len(failed)} failed: "
                                + "; ".join(f"{r['op']}: {r['error']}" for r in failed[:3]))
        return {"dry_run": False, "results": results,
                "effect": _effect(f"{len(results)} change(s) on {table}: {_batch_words(req.ops)}.", reversible=False)}

    @app.post("/api/curate/tables/{table}/describe", dependencies=[Depends(data_model_gate)])
    async def table_describe(table: str, req: DescribeRequest):
        what = f"{table}.{req.column}" if req.column else table
        try:
            result = await asyncio.to_thread(_describe, req.domain, table, req.column, req.text, req.dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        summary = (f"Set the description of {what}." if result.get("changed") else f"{what} already has that description.")
        return {**result, "dry_run": req.dry_run,
                "effect": _effect(summary, reversible=True, undo=f"previous text: {result.get('before') or '(none)'}")}

    @app.post("/api/curate/catalogue", dependencies=[Depends(data_model_gate)])
    async def catalogue(req: DomainRequest):
        try:
            return await asyncio.to_thread(_cli, ["db", "catalogue", "--domain", req.domain])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── mart ─────────────────────────────────────────────────────────
    @app.get("/api/curate/mart")
    async def mart(domain: str, dimension: str = "", match: str = "", max_confidence: float | None = None,
                   sort: str = "confidence", limit: int = 50, offset: int = 0, status: bool = True):
        args = ["mart", "review", "list", "--domain", domain, "--sort", sort,
                "--limit", str(max(1, min(limit, 500))), "--offset", str(max(0, offset))]
        if dimension:
            args += ["--dimension", dimension]
        if match.strip():
            args += ["--match", match.strip()]
        if max_confidence is not None:
            args += ["--maxConfidence", str(max_confidence)]
        try:
            review = await asyncio.to_thread(_cli, args)
            out = {"rows": review.get("rows", []), "rows_total": review.get("rows_total", 0),
                   "offset": review.get("offset", 0), "by_dimension": review.get("by_dimension", {})}
            if status:
                out["status"] = await asyncio.to_thread(_cli, ["mart", "status", "--domain", domain])
                out["vocabulary"] = await asyncio.to_thread(_mart_vocabulary, domain)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return out

    @app.post("/api/curate/mart/batch", dependencies=[Depends(data_model_gate)])
    async def mart_batch(req: MartBatchRequest):
        from artmind.mart import review

        try:
            decl = await asyncio.to_thread(_mart_declaration, req.domain)
            planned = await asyncio.to_thread(review.plan, decl, [op.model_dump() for op in req.ops])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        effect = _effect(review.summary(planned).capitalize(), reversible=True,
                         undo="accept it with corrected levels (a user record)")
        if req.dry_run:
            return {"dry_run": True, "planned": planned, "effect": effect}
        done = await asyncio.to_thread(review.apply, decl, planned)
        return {"dry_run": False, "done": done, "effect": effect}

    @app.post("/api/curate/mart/member", dependencies=[Depends(data_model_gate)])
    async def mart_member(req: MartMemberRequest):
        args = ["mart", "review", "set", "--domain", req.domain, "--dimension", req.dimension, "--member", req.member]
        for k, v in req.levels.items():
            args += ["--level", f"{k}={v}"]
        if req.dry_run:
            args.append("--dryRun")
        try:
            return await asyncio.to_thread(_cli, args)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/curate/mart/build", dependencies=[Depends(data_model_gate)])
    async def mart_build(req: MartBuildRequest):
        args = ["mart", "build", "--domain", req.domain] + (["--dryRun"] if req.dry_run else [])
        try:
            return await asyncio.to_thread(_cli, args)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── vocabulary ───────────────────────────────────────────────────
    @app.get("/api/curate/vocabulary")
    async def vocabulary_list(domain: str = ""):
        if not domain.strip():
            raise HTTPException(status_code=400, detail="pick a domain")
        try:
            listed = await asyncio.to_thread(
                _cli, ["vocabulary", "list", "--domain", domain, "--status", "pending", "--limit", "5000"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"domain": domain, "status": await asyncio.to_thread(_vocabulary_status, domain),
                "rows": listed.get("rows") or [], "rows_total": listed.get("rows_total", 0)}

    @app.post("/api/curate/vocabulary/propose", dependencies=[Depends(data_model_gate)])
    async def vocabulary_propose(req: ProposeRequest):
        args = ["vocabulary", "propose", "--domain", req.domain]
        if req.match.strip():
            args += ["--match", req.match.strip()]
        if req.dry_run:
            try:
                return await asyncio.to_thread(_cli, [*args, "--dryRun"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if _propose.get("state") == "running":
            raise HTTPException(status_code=409, detail="a proposal is already running")
        _propose.clear()
        _propose.update(state="running", domain=req.domain)
        threading.Thread(target=_run_propose_job, args=(args,), daemon=True).start()
        return {"dry_run": False, "state": "running"}

    @app.get("/api/curate/vocabulary/propose")
    async def vocabulary_propose_status():
        return dict(_propose)

    @app.post("/api/curate/vocabulary/batch", dependencies=[Depends(data_model_gate)])
    async def vocabulary_batch(req: VocabularyBatchRequest):
        """Many decisions as one change (`artmind vocabulary batch`): one preview, one Apply, one rekey.
        Registered before the `{action}` route, which would otherwise take `batch` as an action."""
        import json
        import tempfile

        if not req.ops:
            raise HTTPException(status_code=400, detail="no decisions to apply")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump([op.model_dump(by_alias=True) for op in req.ops], fh)
            path = fh.name
        args = ["vocabulary", "batch", "--domain", req.domain, "--ops", f"@{path}"]
        if req.dry_run:
            args.append("--dryRun")
        try:
            return await asyncio.to_thread(_cli, args)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    @app.post("/api/curate/vocabulary/{action}", dependencies=[Depends(data_model_gate)])
    async def vocabulary_decide(action: str, req: VocabularyRequest):
        if action not in VOCABULARY_ACTIONS:
            raise HTTPException(status_code=404, detail=f"no vocabulary action {action!r}")
        try:
            return await asyncio.to_thread(_cli, vocabulary_args(action, req))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app

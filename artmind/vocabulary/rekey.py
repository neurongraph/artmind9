"""Rekey staged observations to the saved vocabulary (spec 2026-12-10 §10.3).

A review decision (rename, merge, split, reject) or a promotion changes which entry a staged
mention belongs to. Nothing is re-extracted: the staged `observations.json` / `relationships.json`
are rewritten, the changed folders committed, and the projection rebuilt once.

The plan is derived from the current vocabulary alone -- each mention's target comes from its own
`_vocabulary_id`, `name` and `_scope`, never from a before/after diff -- so running it twice
changes nothing the second time and a retry needs no record of the decision.

Re-committing a folder whose observation ids changed needs no extra retirement: every commit
first moves *all* of the document's current observations to `:ObservationHistory`
(`ingest._retract_prior_version`, by `doc_id`), revives those it writes again, and the affected
keys include the prior version's (`projection.keys_for_document`). An id that no longer appears
stays in history, stamped `version:<n>`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from artmind import ingest
from artmind.observations import aggregate_key, key_string, observation_id
from artmind.vocabulary.forms import normalise
from artmind.vocabulary import model
from artmind.vocabulary.model import Entry, Vocabulary

SAMPLE_LIMIT = 10


@dataclass
class FolderPlan:
    observations: list[dict]
    relationships: list[dict]
    changes: list[tuple[str, str, str]] = field(default_factory=list)
    changed: bool = False


def _live(vocab: Vocabulary, vid: str) -> tuple[Entry | None, str]:
    for e in vocab.entries:
        if e.id == vid:
            return e, "rename"
    for e in vocab.entries:
        if vid in e.merged_ids:
            return e, "merge"
    return None, ""


def _resolve(vocab: Vocabulary, vid: str, name: str) -> tuple[Entry | None, str]:
    """The live entry a mention carrying `vid` belongs to, and which decision put it there
    (`rename` when it is its own entry, `merge`, `split`); `(None, ...)` for none or a rejected one.

    A split is looked for against the whole merge chain: the id the mention carries, the live
    entry it resolves to and that entry's merged ids, so a split made after a merge still takes
    the alias's mentions in one run."""
    live, kind = _live(vocab, vid)
    chain = {vid}
    if live is not None:
        chain |= {live.id, *live.merged_ids}
    wanted = normalise(name)
    for e in vocab.entries:  # a split alias moves off the entry it was split from
        if e.split_from in chain and e.split_alias and normalise(e.split_alias) == wanted:
            live, kind = _live(vocab, e.id)
            return (None, "") if live is None or live.status == "rejected" else (live, "split")
    if live is None or live.status == "rejected":
        return None, ""
    return live, kind


def _union(a, b) -> list:
    out = list(a or [])
    out += [x for x in (b or []) if x not in out]
    return out


def plan_folder(observations: list[dict], relationships: list[dict], vocab: Vocabulary, *,
                scope: str, promoted: dict | None = None) -> FolderPlan:
    """Rewritten copies of a folder's observations and relationships under `vocab`.

    `scope` is the folder's document token (`observations.scope_token`); `promoted` maps
    `(class, normalised name)` to the entry a document-scoped name was promoted to."""
    new_obs: list[dict] = []
    changes: list[tuple[str, str, str]] = []
    id_map: dict[str, str] = {}      # old observation id -> id it ends up under
    name_of: dict[str, str] = {}     # old observation id -> its new canonical name
    by_new_id: dict[str, dict] = {}
    name_map: dict[tuple[str, str], str] = {}  # (chunk, old name) -> new canonical, for rels without ids
    for o in observations:
        new, kind = _retarget(o, vocab, scope, promoted or {})
        if kind:
            changes.append((kind, o.get("key") or "", new["key"]))
        old_id = o.get("id")
        twin = by_new_id.get(new["id"])
        if twin is not None:  # two mentions of one chunk now one: first kept, aliases/context joined
            for k in ("aliases", "context"):
                joined = _union(twin.get(k), new.get(k))
                if joined:
                    twin[k] = joined
            kept = twin
            for w in (new.get("name"), o.get("name")):  # the dropped twin's wording stays findable
                if (w and w not in (twin.get("name"), twin.get("canonical_name"))
                        and w not in (twin.get("aliases") or [])):
                    twin["aliases"] = [*(twin.get("aliases") or []), w]
        else:
            by_new_id[new["id"]] = new
            new_obs.append(new)
            kept = new
        if kind:
            for w in {o.get("name"), o.get("canonical_name")} - {None, ""}:
                name_map[(o.get("chunk_id") or "", w)] = kept.get("canonical_name") or ""
        if old_id:
            id_map[old_id] = kept["id"]
            name_of[old_id] = kept.get("canonical_name") or ""
    new_keys = {o["id"]: o.get("key") for o in new_obs if o.get("id")}

    new_rels: list[dict] = []
    seen: set[str] = set()
    rewritten: set[str] = set()
    for r in relationships:
        out = dict(r)
        for side in ("source", "target"):
            field_id = f"{side}_observation_id"
            old = r.get(field_id)
            if old in id_map:
                out[field_id] = id_map[old]
                if id_map[old] != old and name_of.get(old):
                    out[f"{side}_name"] = name_of[old]
            elif not old and (r.get("chunk_id") or "", r.get(f"{side}_name")) in name_map:
                out[f"{side}_name"] = name_map[(r.get("chunk_id") or "", r.get(f"{side}_name"))]
        s_id, t_id = out.get("source_observation_id"), out.get("target_observation_id")
        if s_id and t_id:
            if s_id == t_id or (s_id in new_keys and new_keys.get(s_id) == new_keys.get(t_id)):
                continue  # became a self-loop
        elif not s_id and not t_id and out != r and out.get("source_name") == out.get("target_name"):
            continue
        dump = json.dumps(out, sort_keys=True, default=str)
        if dump in seen and (out != r or dump in rewritten):
            continue  # identical after the collapse
        seen.add(dump)
        if out != r:
            rewritten.add(dump)
        new_rels.append(out)

    changed = bool(changes) or new_obs != observations or new_rels != relationships
    return FolderPlan(new_obs, new_rels, changes, changed)


def _retarget(o: dict, vocab: Vocabulary, scope: str, promoted: dict) -> tuple[dict, str]:
    """One observation under `vocab`: `(copy, kind)`, `kind` empty when it stays as it is."""
    vid = o.get("_vocabulary_id")
    cls = o.get("entity_class") or ""
    entry: Entry | None = None
    kind = ""
    if vid:
        entry, kind = _resolve(vocab, vid, o.get("name") or "")
        if entry is None:
            kind = "reject"
    elif o.get("_scope") == "document" and not o.get("_described"):
        hit = promoted.get((cls, normalise(o.get("canonical_name") or o.get("name"))))
        if hit is not None:
            entry, kind = hit, "promote"
    if not kind:
        return o, ""

    new = dict(o)
    if entry is not None:
        new["_vocabulary_id"] = entry.id
        new.pop("_scope", None)
        if entry.type:  # the reviewed type is the entity's type; a retype reaches staging on the next rekey
            new["type"] = entry.type
        else:
            new.pop("type", None)
        canonical, use_scope = entry.name, None
    else:
        new.pop("_vocabulary_id", None)
        new["_scope"] = "document"
        canonical, use_scope = o.get("name") or o.get("canonical_name") or "", scope
    new["canonical_name"] = canonical
    if o.get("_key_identity"):  # a declared identifier keys it: the name never moves the key
        new.pop("_scope", None)
        return (new, kind) if new != o else (o, "")
    domain = o.get("_domain") or ""
    new["key"] = key_string(aggregate_key(canonical, cls, domain, scope=use_scope))
    new["id"] = observation_id(o.get("chunk_id") or "", canonical, cls, domain, scope=use_scope)
    if new == o:
        return o, ""
    return new, kind


def _refuse_while_worker_runs() -> None:
    from artmind import backfill

    backfill.refuse_while_worker_runs()


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _failed_path(domain: str) -> Path:
    return ingest.LOGS_DIR / "vocabulary-rekey" / f"{domain}.json"


def failed_folders(domain: str) -> list[str]:
    """Folders whose last rekey commit failed (private: names only, in the run folder's logs)."""
    data = _read(_failed_path(domain), {})
    return sorted(set(data.get("folders") or [])) if isinstance(data, dict) else []


def _record_failed(domain: str, names: list[str]) -> None:
    import os
    import tempfile

    path = _failed_path(domain)
    if not names:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".rekey-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"folders": sorted(set(names))}, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def rekey_domain(domain: str, vocab: Vocabulary, *, dry_run: bool, promoted: dict | None = None,
                 folders: list | None = None, rebuild: bool = True, retry: bool = False,
                 check_worker: bool = True) -> dict:
    """Rekey every staged folder of `domain` to `vocab`; commit what changed, rebuild once.

    `folders` limits the run to those folder names (or paths). A folder whose commit fails is
    recorded in `logs/vocabulary-rekey/<domain>.json` (cleared when it later commits); `retry`
    recommits exactly those folders -- their staging is already rekeyed, which a plain run finds
    unchanged. Returns `{scanned, folders, observations,
    changed (folder names), sample, committed, commit_failed, rebuild}` (`folders`/`observations`: what changed)."""
    from artmind import retime

    if not dry_run and check_worker:  # the worker's own finalize passes False: it is the worker
        _refuse_while_worker_runs()
    from artmind.observations import scope_token

    wanted = {Path(f).name for f in folders} if folders else None
    if retry:
        pending = set(failed_folders(domain))
        wanted = pending if wanted is None else wanted & pending

    scanned, to_write, changed_obs = 0, [], 0
    sample: list[str] = []
    for folder in retime.staging_folders(domain):
        if wanted is not None and folder.name not in wanted:
            continue
        document = _read(folder / "document.json", {}) or {}
        if document.get("source_kind") in ("table", ingest.USER_CHAT_SOURCE_KIND):
            continue
        scanned += 1
        observations = _read(folder / "observations.json", []) or []
        relationships = _read(folder / "relationships.json", []) or []
        plan = plan_folder(observations, relationships, vocab, scope=scope_token(folder.name),
                           promoted=promoted)
        if plan.changed:
            changed_obs += len(plan.changes)
            for kind, old, new in plan.changes:
                if len(sample) < SAMPLE_LIMIT:
                    sample.append(f"{kind}: {old} -> {new}")
        if plan.changed or retry:
            to_write.append((folder, plan))

    committed, failed = 0, []
    if not dry_run:
        for folder, plan in to_write:
            if plan.changed:
                ingest.write_staging(folder, {"observations.json": plan.observations,
                                              "relationships.json": plan.relationships})
            try:
                ok = ingest.commit_to_graph(folder, domain, defer_rebuild=True)
            except Exception as e:  # one folder must not stop the rest
                logger.error("rekey: commit of {} failed: {}", folder.name, e)
                ok = False
            if ok:
                committed += 1
            else:
                failed.append(folder.name)
        still = (set(failed_folders(domain)) - {p.name for p, _ in to_write}) | set(failed)
        _record_failed(domain, sorted(still))
    rebuilt = ingest.rebuild_projection(domain) if committed and rebuild and not dry_run else None
    return {
        "domain": domain,
        "dry_run": dry_run,
        "scanned": scanned,
        "folders": sum(1 for _, p in to_write if p.changed),
        "observations": changed_obs,
        "changed": [p.name for p, plan in to_write if plan.changed],
        "sample": sample,
        "committed": committed,
        "commit_failed": failed,
        "rebuild": rebuilt,
    }


def family_domains(vocab_domain: str) -> list[str]:
    """The domains whose staging a vocabulary file speaks for: `vocab_domain` itself and, when it is
    a family root, its dotted children that have no vocabulary file of their own (`model.load_for`
    reads the root's file for them)."""
    out = [vocab_domain]
    if "." not in vocab_domain and ingest.KG_DIR.is_dir():
        for d in sorted(ingest.KG_DIR.glob(f"{vocab_domain}.*")):
            if d.is_dir() and not model.vocabulary_file(d.name).is_file():
                out.append(d.name)
    return out


def linking_targets(domain: str, vocab_domain: str) -> list[str]:
    """`domain` and the domains sharing `vocab_domain`'s file whose schema is `extraction: linking`."""
    return list(dict.fromkeys([domain, *family_domains(vocab_domain)]))


def failed_family(domain: str, vocab_domain: str) -> dict[str, list[str]]:
    """`{domain: folders whose last rekey commit failed}` over the targets that have any."""
    out = {}
    for d in dict.fromkeys([domain, *family_domains(vocab_domain)]):
        if failed := failed_folders(d):
            out[d] = failed
    return out


def rekey_family(domain: str, vocab: Vocabulary, *, dry_run: bool, promoted: dict | None = None,
                 rebuild: bool = True, retry: bool = False, check_worker: bool = True) -> dict:
    """`rekey_domain` over `domain` and every linking domain sharing `vocab`'s file.

    `promoted` and `rebuild` apply to `domain` alone: a promotion is counted per domain, and a
    caller that rebuilds `domain` itself cannot rebuild the others, so each of those rebuilds once
    here. The result has `rekey_domain`'s keys summed over the domains, plus `domains` and
    `changed_paths` (full folder paths; `changed` keeps the folder names)."""
    out = {"domain": domain, "dry_run": dry_run, "scanned": 0, "folders": 0, "observations": 0,
           "changed": [], "changed_paths": [], "sample": [], "committed": 0, "commit_failed": [],
           "rebuild": None, "domains": []}
    for target in linking_targets(domain, vocab.domain):
        own = target == domain
        done = rekey_domain(target, vocab, dry_run=dry_run, promoted=promoted if own else None,
                            rebuild=rebuild if own else True, retry=retry, check_worker=check_worker)
        out["domains"].append(target)
        for k in ("scanned", "folders", "observations", "committed"):
            out[k] += done[k]
        out["changed"] += done["changed"]
        out["changed_paths"] += [str(ingest.KG_DIR / target / n) for n in done["changed"]]
        out["sample"] += done["sample"][:max(0, SAMPLE_LIMIT - len(out["sample"]))]
        out["commit_failed"] += done["commit_failed"]
        if own:
            out["rebuild"] = done["rebuild"]
    return out

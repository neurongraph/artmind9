"""`artmind vault carry-over --from V1` (plan 2026-12-13-schema-led-extraction-p9-rollout, Task 2).

Run inside a fresh v2 vault: brings what a person made in a v1 vault (documents, config,
schemas, structured tables, same-as decisions) across, and names the v2 vault as v1's
successor. Never copied: traces, conversations, caches, insights snapshots, the registry,
staging, curation records, `same_as.yaml` itself, logs.

`plan()` reads both vaults and writes nothing; `apply()` performs a plan. The report is the
plan's own, so a dry run and the real run say the same thing.

Vocabulary seeding reads names straight from the v1 `same_as.yaml` aggregate keys
(`name|CLASS|domain`, the name in its normalised, lower-cased form), so no entity ids are
matched. A group becomes one `accepted` entry with `source: carry-over`.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import click
import yaml

from artmind import data_model, schema_yaml
from artmind.vault import MANIFEST, MARKER, VaultLayout, is_vault
from artmind.vocabulary import model as vmodel
from artmind.vocabulary.forms import normalise

#: Top-level folders of a v1 vault that are not documents.
EXCLUDED_ROOTS = (".artmind", ".git", ".obsidian", ".claude", ".opencode", ".pi")
#: `.artmind/domains/<dir>` folders copied as files.
CONFIG_DOMAIN_DIRS = ("views", "topic_plans", "mart", "insights", "preprocess", "plan", "metadata", "table_mappings")
SCHEMA_GUIDE = "docs/schema-port-guide.md"
_SKIP_NAMES = {".DS_Store"}
REJECTION_NOTE = ("not carried: rejected same-as pairs live in the v1 graph as machine-local proposals and "
                  "the vocabulary has no pair rejection")


class CarryOverError(click.ClickException):
    """The carry-over cannot start: wrong vault, or a target that is not fresh."""


@dataclass
class Plan:
    target: Path
    source: Path
    copies: dict[str, list[tuple[Path, Path]]] = field(default_factory=dict)  # step -> (src, dst)
    report: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    vault_yaml: dict | None = None  # merged manifest to write, None = leave
    schema_writes: list[tuple[Path, bytes]] = field(default_factory=list)
    vocabularies: dict[str, vmodel.Vocabulary] = field(default_factory=dict)  # changed ones only
    successor_file: Path | None = None


# ── refusals ─────────────────────────────────────────────────────────────────

def _registry_used(db: Path) -> bool:
    """True when the registry holds a document or a job. `vault new` creates an empty one
    (setup and the first sync bookmark), which is still fresh; an unreadable file is used."""
    if not db.exists():
        return False
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("documents", "ingestion_jobs"):
                if table in tables and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    return True
        finally:
            con.close()
    except sqlite3.Error:
        return True
    return False


def _fresh_problem(layout: VaultLayout) -> str | None:
    if _registry_used(layout.registry_db):
        return "its registry holds documents or jobs"
    if layout.kg_dir.is_dir() and any(layout.kg_dir.glob("*/*")):
        return "it holds staged documents"
    if layout.curation_dir.is_dir() and any(layout.curation_dir.iterdir()):
        return "it holds curation records"
    if layout.same_as.exists():
        return "it has a same_as.yaml"
    return None


def check_vaults(target: Path, source: Path) -> None:
    import paths

    if not is_vault(source):
        raise CarryOverError(f"--from {source} is not an artmind vault ({source / MARKER / MANIFEST} not found).")
    if target.resolve() == source.resolve():
        raise CarryOverError("--from is this vault: carry-over copies from another vault into this one.")
    problem = _fresh_problem(VaultLayout(target))
    if problem:
        raise CarryOverError(f"{target} is not a fresh vault ({problem}); carry-over runs once, into a new vault.")
    if Path(paths.DOMAIN_VOCABULARY_DIR).resolve() != VaultLayout(target).vocabulary_dir.resolve():
        raise CarryOverError("Run `vault carry-over` from inside the target vault (its vocabulary folder is not this vault's).")


# ── file copies ──────────────────────────────────────────────────────────────

def _files(root: Path):
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink() and p.name not in _SKIP_NAMES:
            yield p


def _classify(pairs: list[tuple[Path, Path]]) -> tuple[list[tuple[Path, Path]], int, list[Path]]:
    """`(to_copy, identical, conflicts)`: an existing target file is left alone."""
    to_copy, same, conflicts = [], 0, []
    for src, dst in pairs:
        if dst.exists():
            if dst.is_file() and dst.read_bytes() == src.read_bytes():
                same += 1
            else:
                conflicts.append(dst)
        else:
            to_copy.append((src, dst))
    return to_copy, same, conflicts


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _copy_report(step: str, pairs, target: Path, plan: Plan) -> dict:
    to_copy, same, conflicts = _classify(pairs)
    plan.copies.setdefault(step, []).extend(to_copy)
    if conflicts:
        shown = ", ".join(_rel(c, target) for c in conflicts[:3]) + (", ..." if len(conflicts) > 3 else "")
        plan.warnings.append(f"{step}: {len(conflicts)} file(s) already in the target differ and were left alone ({shown})")
    return {"files": len(pairs), "to_copy": len(to_copy), "identical": same,
            "conflicts": [_rel(c, target) for c in conflicts[:20]], "conflicts_total": len(conflicts),
            "sample": [_rel(d, target) for _, d in to_copy[:10]]}


def _plan_documents(plan: Plan) -> None:
    src_root, dst_root = plan.source, plan.target
    pairs = []
    for entry in sorted(src_root.iterdir()):
        if entry.name in EXCLUDED_ROOTS or entry.name in _SKIP_NAMES:
            continue
        if entry.is_symlink():
            continue
        for f in ([entry] if entry.is_file() else _files(entry)):
            pairs.append((f, dst_root / f.relative_to(src_root)))
    plan.report["documents"] = _copy_report("documents", pairs, dst_root, plan)


def _plan_config(plan: Plan) -> None:
    src, dst = VaultLayout(plan.source), VaultLayout(plan.target)
    pairs = []
    for name in CONFIG_DOMAIN_DIRS:
        folder = src.domains_dir / name
        if folder.is_dir():
            pairs += [(f, dst.domains_dir / name / f.relative_to(folder)) for f in _files(folder)]
    if src.reviews_dir.is_dir():
        pairs += [(f, dst.reviews_dir / f.relative_to(src.reviews_dir)) for f in _files(src.reviews_dir)]
    report = _copy_report("config", pairs, plan.target, plan)
    report["manifest"] = _plan_manifest(plan, src, dst)
    plan.report["config"] = report


def _read_yaml(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _plan_manifest(plan: Plan, src: VaultLayout, dst: VaultLayout) -> dict:
    v1, v2 = _read_yaml(src.vault_yaml), _read_yaml(dst.vault_yaml)
    if v1 is None or v2 is None:
        plan.warnings.append("config: vault.yaml could not be read in one of the vaults; ingest.mappings not carried")
        return {"merged": False, "mappings": 0}
    ingest1 = v1.get("ingest") if isinstance(v1.get("ingest"), dict) else {}
    ingest2 = v2.get("ingest") if isinstance(v2.get("ingest"), dict) else {}
    merged = dict(ingest2)
    for key in ("mappings", "trigger"):
        if key in ingest1:
            merged[key] = ingest1[key]
    if merged == ingest2:
        return {"merged": False, "mappings": len(ingest1.get("mappings") or [])}
    plan.vault_yaml = {**v2, "ingest": merged}
    return {"merged": True, "mappings": len(merged.get("mappings") or []), "trigger": merged.get("trigger")}


# ── schemas ──────────────────────────────────────────────────────────────────

def _plan_schemas(plan: Plan) -> dict[str, dict]:
    """Plans the schema step; returns `{domain: parsed target schema}` for the vocabulary step."""
    import paths

    src, dst = VaultLayout(plan.source), VaultLayout(plan.target)
    packaged_dir = Path(paths.PACKAGE_SCHEMAS_DIR)
    meta_path = dst.meta_yaml if dst.meta_yaml.is_file() else Path(paths.PACKAGE_META_YAML)
    meta = _read_yaml(meta_path) or {}
    packaged, copied, failing, unchanged = [], [], [], 0
    target_schemas: dict[str, dict] = {}

    def parse(text: bytes):
        return schema_yaml.safe_load(text.decode("utf-8"))

    # what the target holds now (a fresh vault is seeded with the packaged ones)
    if dst.schemas_dir.is_dir():
        for f in sorted(dst.schemas_dir.glob("*_schema.yaml")):
            try:
                target_schemas[f.name.removesuffix("_schema.yaml")] = parse(f.read_bytes()) or {}
            except Exception:  # noqa: BLE001 - a bad seeded file just yields no schema
                pass
    for f in sorted(src.schemas_dir.glob("*_schema.yaml")) if src.schemas_dir.is_dir() else []:
        domain = f.name.removesuffix("_schema.yaml")
        shipped = packaged_dir / f.name
        if shipped.is_file():
            data = shipped.read_bytes()
            packaged.append(f.name)
            schema = parse(data) or {}
        else:
            data = f.read_bytes()
            try:
                schema = parse(data) or {}
                issues = validate_schema_issues(schema, meta, f.name)
            except Exception as exc:  # noqa: BLE001
                schema, issues = {}, [f"cannot be read: {exc}"]
            copied.append(f.name)
            if issues:
                failing.append({"schema": f.name, "issues": len(issues), "first": issues[0]})
        target = dst.schemas_dir / f.name
        if target.is_file() and target.read_bytes() == data:
            unchanged += 1
        else:
            plan.schema_writes.append((target, data))
        target_schemas[domain] = schema
    meta_report = "kept the target's"
    if src.meta_yaml.is_file() and not dst.meta_yaml.is_file():
        plan.copies.setdefault("schemas", []).append((src.meta_yaml, dst.meta_yaml))
        meta_report = "copied (the target had none)"
    if failing:
        plan.warnings.append(f"schemas: {len(failing)} vault-only schema(s) fail validation; see {SCHEMA_GUIDE}")
    plan.report["schemas"] = {
        "packaged": packaged, "copied": copied, "unchanged": unchanged,
        "failing": failing, "meta": meta_report,
        "failed": bool(failing),
        "sample": [d.name for d, _ in plan.schema_writes[:10]],
    }
    return target_schemas


def validate_schema_issues(schema: dict, meta: dict, name: str) -> list[str]:
    from artmind.schema_validate import validate_schema

    return list(validate_schema(schema, meta, name))


# ── structured tables ────────────────────────────────────────────────────────

def _plan_tables(plan: Plan) -> None:
    src, dst = VaultLayout(plan.source), VaultLayout(plan.target)
    pairs = []
    for s, d in ((src.structured_dir, dst.structured_dir), (src.structured_text_dir, dst.structured_text_dir)):
        if s.is_dir():
            pairs += [(f, d / f.relative_to(s)) for f in _files(s)]
    plan.report["tables"] = _copy_report("tables", pairs, plan.target, plan)


# ── vocabulary seeding ───────────────────────────────────────────────────────

def display_names(source: Path) -> dict[tuple[str, str, str], str]:
    """Aggregate key -> display name from v1 staging (read-only): the most frequent
    `canonical_name`, else `name`; ties go to the longest, then the first seen."""
    import json

    from artmind.observations import normalize_identity

    counts: dict[tuple, dict[str, list]] = {}  # key -> name -> [count, first_seen]
    order = 0
    kg = VaultLayout(source).kg_dir
    for f in sorted(kg.glob("*/*/observations.json")) if kg.is_dir() else []:
        try:
            rows = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("key"), str):
                continue
            parts = row["key"].split("|")
            if len(parts) != 3:
                continue
            key = (normalize_identity(parts[0]), parts[1].strip(), parts[2].strip())
            for rank, field_name in ((0, "canonical_name"), (1, "name")):
                value = row.get(field_name)
                if isinstance(value, str) and value.strip():
                    slot = counts.setdefault((rank, key), {}).setdefault(value.strip(), [0, order])
                    slot[0] += 1
                    order += 1
                    break
    out: dict[tuple[str, str, str], str] = {}
    for rank in (0, 1):
        for (r, key), names in counts.items():
            if r == rank and key not in out:
                out[key] = min(names, key=lambda n: (-names[n][0], -len(n), names[n][1]))
    return out

def _plan_vocabulary(plan: Plan, schemas: dict[str, dict]) -> None:
    from artmind.same_as import parse_groups_with_modes
    from artmind.schema_validate import class_identity

    src = VaultLayout(plan.source)
    report = {"groups_read": 0, "groups_carried": 0, "entries_created": 0, "entries_merged": 0,
              "aliases_added": 0, "dropped": {}, "by_domain": {}, "carried_modes": {}, "rejections": REJECTION_NOTE,
              "names_from_key": 0,
              "names_note": "names are the display form from v1 staging; a key not found there falls back to its lower-cased key name (names_from_key)", "sample": []}
    plan.report["vocabulary"] = report
    if not src.same_as.is_file():
        return
    try:
        pairs = parse_groups_with_modes(src.same_as.read_text(encoding="utf-8"), source=str(src.same_as))
    except OSError:
        plan.warnings.append("vocabulary: v1 same_as.yaml could not be read; nothing seeded")
        return
    report["groups_read"] = len(pairs)
    dropped: dict[str, int] = report["dropped"]

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    display = display_names(plan.source)

    def shown(key) -> str:
        if key in display:
            return display[key]
        report["names_from_key"] += 1
        return key[0]

    vocabs: dict[str, vmodel.Vocabulary] = {}
    touched: set[str] = set()
    for group, mode in pairs:
        classes = {k[1] for k in group}
        domains = {k[2] for k in group}
        if len(classes) != 1 or len(domains) != 1:
            drop("mixed_class_or_domain")
            continue
        (cls,), (domain,) = tuple(classes), tuple(domains)
        schema = schemas.get(domain) or {}
        types = schema.get("entity_types") if isinstance(schema, dict) else None
        if not isinstance(types, dict) or cls not in types:
            drop("class_not_declared")
            continue
        identity = class_identity(schema, cls)
        if identity != "name":
            drop(f"identity_{identity}")
            continue
        try:
            vocab = vocabs.get(domain) or vocabs.setdefault(domain, vmodel.load(domain))
        except vmodel.VocabularyError as exc:
            plan.warnings.append(f"vocabulary: {domain}: {exc}")
            drop("vocabulary_unreadable")
            continue
        name = shown(group[0]).strip()
        seen = {name.casefold()}
        aliases = []
        for key in group[1:]:
            alias = shown(key).strip()
            if alias and alias.casefold() not in seen:
                seen.add(alias.casefold())
                aliases.append(alias)
        hits = vocab.by_form(cls, normalise(name))
        for alias in aliases:
            hits += [e for e in vocab.by_form(cls, normalise(alias)) if e not in hits]
        if hits:
            entry = hits[0]
            before = len(entry.aliases)
            known = entry.forms()
            for alias in [name, *aliases]:
                if normalise(alias) and normalise(alias) not in known:
                    entry.aliases.append(alias)
                    known.add(normalise(alias))
            added = len(entry.aliases) - before
            report["aliases_added"] += added
            report["entries_merged"] += 1
        else:
            vocab.entries.append(vmodel.Entry(
                id=vocab.new_id(cls, name), name=name, entity_class=cls, status="accepted",
                aliases=aliases, documents=0, source="carry-over"))
            report["entries_created"] += 1
            report["aliases_added"] += len(aliases)
        touched.add(domain)
        report["groups_carried"] += 1
        report["carried_modes"][mode] = report["carried_modes"].get(mode, 0) + 1
        report["by_domain"][domain] = report["by_domain"].get(domain, 0) + 1
        if len(report["sample"]) < 10:
            report["sample"].append(f"{domain}/{cls}: {name}")
    for domain in sorted(touched):
        vocab = vocabs[domain]
        for line in vmodel.alias_conflicts(vocab):
            plan.warnings.append(f"vocabulary: {domain}: {line}")
        plan.vocabularies[domain] = vocab


def _plan_narrators(plan: Plan, schemas: dict[str, dict]) -> None:
    """A domain whose target schema declares a narrator and whose target vocabulary has none: take
    the narrator from v1's plan config (`domains/plan/<domain>.yaml`, `narrator:`) when exactly one
    accepted entry of the class holds that name; otherwise warn with the command that sets it."""
    from artmind.schema_validate import schema_narrator
    from artmind.vocabulary import review
    from artmind.vocabulary.status import narrator_command

    report = plan.report["vocabulary"]
    out: dict[str, str] = report.setdefault("narrator", {})
    src_plan = VaultLayout(plan.source).plan_dir
    for domain in sorted(schemas):
        declared = schema_narrator(schemas[domain])
        if declared is None:
            continue
        try:
            vocab = plan.vocabularies.get(domain) or vmodel.load(domain)
        except vmodel.VocabularyError as exc:
            plan.warnings.append(f"vocabulary: {domain}: {exc}")
            continue
        if vocab.narrator() is not None:
            out[domain] = "already set"
            continue
        name = ""
        path = src_plan / f"{domain}.yaml"
        try:
            raw = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("narrator") if path.is_file() else None
        except (OSError, yaml.YAMLError):
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("name"), str):
            name = " ".join(raw["name"].split())
        cls = declared["entity_class"]
        hits = [e for e in vocab.entries
                if e.entity_class == cls and e.status == "accepted" and name and normalise(name) in e.forms()]
        if len(hits) == 1:
            new, line = review.accept(vocab, hits[0].id, narrator=True)
            plan.vocabularies[domain] = new
            out[domain] = f"set: {hits[0].id} {hits[0].name}"
        else:
            out[domain] = "missing"
            why = "v1 names no narrator" if not name else (
                f"{len(hits)} accepted {cls} entries match {name!r}" if hits else f"no accepted {cls} entry matches {name!r}")
            plan.warnings.append(f"vocabulary: {domain}: its schema declares a narrator and none is set ({why}); "
                                 f"set it: {narrator_command(domain)}")
    if not out:
        report.pop("narrator")


# ── successor ────────────────────────────────────────────────────────────────

def _plan_successor(plan: Plan) -> None:
    model_file = VaultLayout(plan.source).data_model
    record = data_model._read_record(model_file)
    state, version = data_model._file_state(model_file)
    successor = record.get("successor")
    report = {"written": False, "would_write": False, "path": str(plan.target), "v1_data_model": str(model_file)}
    plan.report["successor"] = report
    if state != "ok":
        report["refused"] = f"v1 data_model.yaml is {state}"
    elif version != 1:
        report["refused"] = f"v1 is at data-model version {version}, not 1"
    elif successor and Path(str(successor)).resolve() != plan.target.resolve():
        report["refused"] = f"v1 already names a different successor ({successor}); not overwritten"
    elif successor:
        report["already"] = True
        return
    if report.get("refused"):
        plan.warnings.append(f"successor: {report['refused']}; the successor was not written")
        return
    plan.successor_file = model_file
    report["would_write"] = True


# ── the plan and its effect ──────────────────────────────────────────────────

def plan(target: Path, source: Path) -> Plan:
    target, source = Path(target).resolve(), Path(source).resolve()
    check_vaults(target, source)
    p = Plan(target=target, source=source)
    _plan_documents(p)
    _plan_config(p)
    schemas = _plan_schemas(p)
    _plan_tables(p)
    _plan_vocabulary(p, schemas)
    _plan_narrators(p, schemas)
    _plan_successor(p)
    return p


def effect(p: Plan):
    from artmind.cli_conventions import Change, Effect

    r = p.report
    voc = r["vocabulary"]
    narrated = [f"{d}: narrator {v}" for d, v in (voc.get("narrator") or {}).items() if v.startswith("set")]
    changes = [
        Change("carry_over_documents", r["documents"]["to_copy"], r["documents"]["sample"]),
        Change("carry_over_config", r["config"]["to_copy"] + (1 if r["config"]["manifest"]["merged"] else 0),
               r["config"]["sample"]),
        Change("carry_over_schemas", len(p.schema_writes), r["schemas"]["sample"]),
        Change("carry_over_tables", r["tables"]["to_copy"], r["tables"]["sample"]),
        Change("vocabulary_entry", voc["entries_created"] + voc["entries_merged"] + len(narrated),
               [*voc["sample"], *narrated][:10]),
        Change("carry_over_successor", 1 if p.successor_file else 0,
               [str(p.target)] if p.successor_file else []),
    ]
    summary = (f"Carry {r['documents']['to_copy']} document file(s), {r['config']['to_copy']} config file(s), "
               f"{len(p.schema_writes)} schema(s), {r['tables']['to_copy']} table file(s) and "
               f"{voc['entries_created'] + voc['entries_merged']} vocabulary entr(ies) from {p.source} into {p.target}.")
    return Effect(
        summary=summary, changes=changes, reversible=False,
        undo="delete the target vault and run again; remove `successor` from the v1 data_model.yaml by hand",
        travels=True,
        records=[".artmind/domains/", ".artmind/domains/vocabulary/", ".artmind/reviews/"],
    )


def payload(p: Plan) -> dict:
    return {"target": str(p.target), "from": str(p.source), **p.report, "warnings": list(p.warnings)}


# ── apply ────────────────────────────────────────────────────────────────────

def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def apply(p: Plan) -> None:
    for pairs in p.copies.values():
        for src, dst in pairs:
            _copy(src, dst)
    for path, data in p.schema_writes:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if p.vault_yaml is not None:
        target = VaultLayout(p.target).vault_yaml
        target.write_text(yaml.safe_dump(p.vault_yaml, sort_keys=False, allow_unicode=True), encoding="utf-8")
    for vocab in p.vocabularies.values():
        vmodel.save(vocab)
    if p.successor_file is not None:
        data_model.set_successor(p.target, model_file=p.successor_file)
        p.report["successor"]["written"] = True

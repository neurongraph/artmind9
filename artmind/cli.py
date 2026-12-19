import fnmatch
import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import json
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

import duckdb
import rich_click as click
import yaml
from loguru import logger

from artmind import graph_query, hints, resolve_key, text2cypher, text2sql, vector_query
from artmind.kg_views import params as views_params
from artmind.kg_views import runner as views_runner
from artmind.kg_views import store as views_store
from artmind.kg_views.model import ViewError
import artmind.update as update_backend
from artmind.graph_snapshot import export_graph, import_graph
from artmind.unified_snapshot import (
    VALID_COMPONENTS,
    create_snapshot,
    analyze_snapshot,
    restore_snapshot_impl,
)
from artmind.harmonizer import harmonize_all, harmonize_schema
from artmind.setup import setup_all
from artmind.embed_sweep import count_passage_gaps, reconcile_passages
from artmind.ingest import (
    SUPPORTED_SUFFIXES,
    _build_file_result_from_db,
    _document_staging_dir,
    collect_ingest_files,
    commit_to_graph,
    embed_entities_backfill,
    extract_kg,
    ingest_file,
    ingest_to_kg,
    is_supported,
    kg_work_was_done,
)
from artmind.kg_pull import pull_kg as pull_kg_fn
from artmind.structured import is_structured_source, view_name
from artmind.structured import registry as structured_registry
from artmind.structured.scd2 import asof_view_sql
from artmind.structured.duckdb_adapter import DuckDBDatasource
from artmind.structured.pipeline import ingest_structured_file, refresh_table
from artmind.structured.text_export import export_structured_text, import_structured_text
from artmind.structured_snapshot import export_structured, import_structured
from artmind.jobs import (
    _create_job,
    _fetch_active_jobs,
    _fetch_chunks,
    _job_file_sha256,
    _fetch_completed_jobs,
    _get_job_results,
    _get_job_status,
    _list_jobs,
    _retry_job,
)
from artmind.refine_graph import refine_graph
from paths import (
    DOMAIN_SCHEMAS_DIR,
    INGEST_LOG_FILE,
    LOGS_DIR,
    REFINE_DIR,
    WORKER_LOG,
    WORKER_PID_FILE,
)
from utils.functions import load_env, resolve_llm_model
from artmind.traces.span import TracedDbGroup, TracedGroup, observe_output
from artmind.reviews.dossier import STAGES, STATUSES
from artmind import data_model as _data_model
from artmind.cli_conventions import (
    LIST_KEY, Change, Effect, _command_path, aliased_option, compact_option, dry_run_option, envelope, exit_on_store_failure,
    shape_option, unbuilt_dry_run_option, with_effect,
)


def _setup_logger(log_file: Path = INGEST_LOG_FILE) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(
        log_file,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} [{level:<7}] {message}",
        level="DEBUG",
        rotation="10 MB",
        retention=5,
    )
    logger.add(
        sys.stderr,
        format="{time:YYYY-MM-DD HH:mm:ss} [{level:<7}] {message}",
        level="INFO",
    )


_UNKNOWN_DOMAIN_META = "artmind.unknown_domain_warnings"


def _parse_domains(values: "tuple[str, ...]") -> list[str]:
    """Flatten repeatable/comma-split --domain values into a deduped list.

    A name no schema, table or graph data sits under is flagged, not rejected:
    the warning rides out on the command's JSON (`_echo_json`) and on stderr, so
    an empty result for an invented domain does not pass for "no data"."""
    from artmind.domain_guard import unknown_domain_warnings
    from artmind.graph_query import normalize_domains

    domains = normalize_domains(list(values))
    ctx = click.get_current_context(silent=True)
    if ctx is not None:
        warnings = unknown_domain_warnings(domains)
        # On the root context's meta, so a fresh invocation (the serve daemon runs
        # many in one process) never inherits an earlier command's warning.
        ctx.find_root().meta[_UNKNOWN_DOMAIN_META] = warnings
        for warning in warnings:
            click.echo(f"artmind: {warning}", err=True)
    return domains


_SURVEY_TOP_DOCS_DEFAULT = 50          # --shape brief
_SURVEY_TOP_DOCS_DEFAULT_FULL = 10     # --shape full (reverts 1294fbd, spec 2026-11-05 §6)
_SURVEY_TOP_DOCS_MIN = 1
_SURVEY_TOP_DOCS_MAX = 50

_TOPIC_MAX_DOCS_DEFAULT = 150
_TOPIC_MAX_DOCS_MIN = 1
_TOPIC_MAX_DOCS_MAX = 300


def _resolve_survey_top_docs(shape: str = "full") -> int:
    """Return the effective ``--topDocs`` default for a shape.

    ``ARTMIND_SURVEY_TOP_DOCS`` overrides the built-in default (50 brief, 10 full).  A
    non-integer or out-of-range value raises ``click.ClickException`` naming
    the variable and the allowed range (1–300).
    """
    raw = os.environ.get("ARTMIND_SURVEY_TOP_DOCS")
    if raw is None:
        return _SURVEY_TOP_DOCS_DEFAULT if shape == "brief" else _SURVEY_TOP_DOCS_DEFAULT_FULL
    try:
        value = int(raw)
    except ValueError:
        raise click.ClickException(
            f"ARTMIND_SURVEY_TOP_DOCS must be an integer between "
            f"{_SURVEY_TOP_DOCS_MIN} and {_SURVEY_TOP_DOCS_MAX}, got {raw!r}"
        )
    if not _SURVEY_TOP_DOCS_MIN <= value <= _SURVEY_TOP_DOCS_MAX:
        raise click.ClickException(
            f"ARTMIND_SURVEY_TOP_DOCS must be between "
            f"{_SURVEY_TOP_DOCS_MIN} and {_SURVEY_TOP_DOCS_MAX}, got {value}"
        )
    return value


def _resolve_topic_max_docs() -> int:
    """Return the effective ``--maxDocs`` default for ``topic build``.

    ``ARTMIND_TOPIC_MAX_DOCS`` overrides the built-in default of 150.  A
    non-integer or out-of-range value raises ``click.ClickException`` naming
    the variable and the allowed range (1–300).
    """
    raw = os.environ.get("ARTMIND_TOPIC_MAX_DOCS")
    if raw is None:
        return _TOPIC_MAX_DOCS_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        raise click.ClickException(
            f"ARTMIND_TOPIC_MAX_DOCS must be an integer between "
            f"{_TOPIC_MAX_DOCS_MIN} and {_TOPIC_MAX_DOCS_MAX}, got {raw!r}"
        )
    if not _TOPIC_MAX_DOCS_MIN <= value <= _TOPIC_MAX_DOCS_MAX:
        raise click.ClickException(
            f"ARTMIND_TOPIC_MAX_DOCS must be between "
            f"{_TOPIC_MAX_DOCS_MIN} and {_TOPIC_MAX_DOCS_MAX}, got {value}"
        )
    return value


def _parse_repeatable(values: "tuple[str, ...]") -> list[str]:
    """Flatten repeatable/comma-split option values into a deduped list,
    mirroring `_parse_domains`'s own convention for --domain, but without its
    "at least one" requirement -- callers here (--childOf/--parentOf/
    --nodeClass, and the exact-id lists --idList/--entityIdList/--entityId)
    are optional. Never use it for names: a name may contain a comma."""
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        for part in value.split(","):
            item = part.strip()
            if item and item not in seen:
                seen.add(item)
                out.append(item)
    return out


def _registry_file_result(document_name: str, domain: str | None) -> dict | None:
    """`_build_file_result_from_db` for a command: a name that fits several
    registered documents becomes a CLI error listing them."""
    from artmind.ingest import AmbiguousDocumentName

    try:
        return _build_file_result_from_db(document_name, domain)
    except AmbiguousDocumentName as e:
        raise click.ClickException(str(e)) from e


def _registry_miss_message(document_name: str, domain: str) -> str:
    """`not found in registry`, plus the way out when the note is staged here
    but was ingested on another machine: the registry is per machine, staging
    travels with the vault (spec 2026-10-18-extraction-loss-guard-design.md §3.4)."""
    import paths

    message = f"Document '{document_name}' not found in registry for domain '{domain}'"
    stem = Path(document_name).stem
    # The bare-stem folder (a document from before keys), else a keyed
    # `<stem>~<hex>` folder whose document.json names this file.
    wanted = Path(document_name).name.lower()
    domain_dir = paths.KG_DIR / domain
    from artmind.atomic_dir import is_scratch

    found: list[tuple[dict, Path]] = []
    for candidate in [domain_dir / stem, *sorted(glob.glob(f"{glob.escape(str(domain_dir / stem))}~*"))]:
        candidate = Path(candidate)
        if is_scratch(candidate):
            continue
        try:
            record = json.loads((candidate / "document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        names = {Path(str(record[k])).name.lower() for k in ("name", "source_path", "path") if record.get(k)}
        if candidate.name == stem or wanted in names or Path(wanted).stem in {Path(n).stem for n in names}:
            found.append((record, candidate))
    if not found:
        return message
    if len(found) == 1:
        staged, folder = found[0]
        path = staged.get("path") or document_name
        return (
            f"{message}.\nIt is staged ({folder}) but not in this machine's registry -- it was "
            f"probably ingested on another machine. Re-extract it here with:\n"
            f'  artmind ingest sync "{path}" --reextract'
        )
    # Several sources share the name: naming one would be a guess.
    lines = "\n".join(
        f'  {folder}: artmind ingest sync "{staged.get("path") or document_name}" --reextract'
        for staged, folder in found
    )
    return (
        f"{message}.\n{len(found)} documents of that name are staged but not in this machine's "
        f"registry -- they were probably ingested on another machine. Re-extract the one you mean "
        f"with:\n{lines}"
    )


def _parse_tables(values: "tuple[str, ...]") -> list[str]:
    """Flatten repeatable/comma-split --table values into a deduped list,
    mirroring `_parse_domains`'s own convention for --domain."""
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        for part in value.split(","):
            name = part.strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    return out


# ── worker helpers ────────────────────────────────────────────────────────────


def _ensure_worker_running() -> None:
    from artmind.worker_pid import live_pid

    if live_pid(WORKER_PID_FILE) is not None:
        return  # live worker found (a stale pid file is simply overwritten by the new worker)
    # Legacy (pre-item-1) pid file location, before it moved beside
    # state.json under ARTMIND_HOME -- a worker started before that fix,
    # still running old code, would still hold this one. Drop this
    # fallback after one release.
    import paths
    if live_pid(paths.DATA_DIR / "worker.pid") is not None:
        return

    # Locate the worker from the installed package (sibling of this module) —
    # never relative to the pid file, which lives in the data dir.
    worker_script = Path(__file__).resolve().parent / "worker.py"
    WORKER_LOG.parent.mkdir(parents=True, exist_ok=True)

    # Pin the worker to THIS vault. Without cwd= it inherits the parent's
    # working directory, which is the right vault when you run `ingest async`
    # from inside one and the wrong one when you run it from outside with
    # ARTMIND_VAULT set.
    from paths import ARTMIND_VAULT_DIR, child_env

    worker_env = child_env()
    if ARTMIND_VAULT_DIR is not None:
        worker_env["ARTMIND_VAULT"] = str(ARTMIND_VAULT_DIR)
    subprocess.Popen(
        [sys.executable, str(worker_script)],
        stdout=open(WORKER_LOG, "a"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=worker_env,
    )
    logger.info("Worker started in background")


# ── domain helpers ─────────────────────────────────────────────────────────────


def _load_domain_schema(domain_name: str) -> dict:
    domain_file = DOMAIN_SCHEMAS_DIR / f"{domain_name}_schema.yaml"
    if not domain_file.exists():
        raise click.ClickException(f"Domain schema not found: {domain_file}")
    with open(domain_file) as f:
        return yaml.safe_load(f)


def _get_available_domains() -> list[str]:
    """Return all domain names from schema files, always including 'general'."""
    from artmind import schema_yaml

    domains = []
    if DOMAIN_SCHEMAS_DIR.exists():
        for df in sorted(DOMAIN_SCHEMAS_DIR.glob("*_schema.yaml")):
            try:
                data = schema_yaml.load(df)
                name = data.get("name")
                if name and name not in domains:
                    domains.append(name)
            except Exception:
                pass
    if "general" not in domains:
        domains.append("general")
    return domains


def _narrator_message(missing: dict) -> str:
    from artmind.vocabulary.status import missing_message

    return missing_message(missing)


def _narrator_gate(domains, *, dry_run: bool) -> list[dict]:
    """Domains whose schema declares a narrator and that have none. A real run refuses before any
    file is processed (a vault-manifest narrator is set first); a dry run reports. An unreadable
    vocabulary is a ClickException."""
    from artmind.vocabulary import model, status

    try:
        missing = status.missing_for(domains, repair=not dry_run)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    if missing and not dry_run:
        raise click.ClickException("; ".join(_narrator_message(m) for m in missing))
    return missing


def _prompt_for_domain() -> str:
    """Show available domains and prompt user to select one."""
    domains = _get_available_domains()
    click.echo("Available domains:", err=True)
    for d in domains:
        click.echo(f"  - {d}", err=True)
    return click.prompt(
        "Domain",
        default="general",
        type=click.Choice(domains, case_sensitive=False),
        show_choices=False,
        err=True,
    )


# ── CLI root ───────────────────────────────────────────────────────────────────

click.rich_click.TEXT_MARKUP = "rich"
click.rich_click.SHOW_ARGUMENTS = True
click.rich_click.GROUP_ARGUMENTS_OPTIONS = True
click.rich_click.STYLE_ERRORS_SUGGESTION = "magenta italic"
click.rich_click.MAX_WIDTH = 100

click.rich_click.COMMAND_GROUPS = {
    "artmind": [
        {"name": "Domains", "commands": ["domains"]},
        {"name": "Ingestion", "commands": ["ingest", "preprocess", "extraction", "index-lite"]},
        {"name": "Structured store", "commands": ["db", "mart"]},
        {"name": "Query", "commands": ["query", "catalogue", "retrieval", "benchmark", "views", "insights", "topic", "traces", "review"]},
        {"name": "Documents", "commands": ["docs"]},
        {"name": "Projection", "commands": ["projection"]},
        {"name": "Curation", "commands": ["sameas", "vocabulary"]},
        {"name": "Updates", "commands": ["update"]},
        {"name": "Sessions", "commands": ["session", "snapshot"]},
        {"name": "Maintenance", "commands": ["migrate"]},
        {"name": "Setup & tools", "commands": ["vault", "setup", "init", "skills", "serve", "chat-ui", "admin-ui"]},
    ],
    "artmind ingest": [
        {
            "name": "Sync & jobs",
            "commands": [
                "sync", "async", "pending", "jobs", "jobs-active", "jobs-completed",
                "job-status", "job-results", "job-chunks", "retry-job",
            ],
        },
        {
            "name": "Graph building",
            "commands": ["extract-kg", "classify-reingest", "empty-extractions", "date-audit", "write-to-graph", "retime", "backfill-properties", "table2graph", "pull-kg", "embed-entities", "embed-passages", "summarise", "preprocess"],
        },
        {
            "name": "Refinement",
            "commands": [
                "refine-graph",
                "detect-conflicts",
                "resolve-conflict",
                "supersede",
                "unsupersede",
                "supersession-proposals",
                "detect-supersession",
            ],
        },
    ],
    "artmind db": [
        {"name": "Explore", "commands": ["bridge", "list", "schema", "catalogue"]},
        {"name": "Mappings & tuning", "commands": ["mappings", "propose", "grain", "review", "metadata"]},
        {"name": "Query", "commands": ["sql", "timeline"]},
        {"name": "Maintenance", "commands": ["refresh", "connect", "backup", "restore", "export-text", "restore-text"]},
    ],
    "artmind preprocess": [
        {"name": "Recipes", "commands": ["validate", "test", "save", "delete"]},
        {"name": "Names", "commands": ["names"]},
    ],
    "artmind preprocess names": [{"name": "Proposals", "commands": ["list", "approve", "reject"]}],
    "artmind vocabulary": [
        {"name": "Build", "commands": ["propose", "promote"]},
        {"name": "Read", "commands": ["list", "show"]},
        {"name": "Review", "commands": ["accept", "narrator", "merge", "rename", "split", "reject", "batch", "retype"]},
        {"name": "Repair", "commands": ["rekey"]},
    ],
    "artmind mart": [{"name": "Mart", "commands": ["build", "enrich", "status", "review", "calendar"]}],
    "artmind mart review": [{"name": "Review", "commands": ["list", "accept", "reject", "set"]}],
    "artmind mart calendar": [{"name": "Calendar", "commands": ["set"]}],
    "artmind db metadata": [
        {"name": "text2sql metadata", "commands": ["init", "describe", "validate", "regenerate"]},
    ],
    "artmind catalogue": [
        {"name": "Cache", "commands": ["refresh"]},
    ],
    "artmind extraction": [
        {"name": "Extraction check", "commands": ["drops", "check"]},
    ],
    "artmind benchmark": [
        {"name": "Benchmark runs", "commands": ["run", "list"]},
    ],
    "artmind retrieval": [
        {"name": "Retrieval eval", "commands": ["labels", "eval"]},
    ],
    "artmind insights": [
        {"name": "Snapshots", "commands": ["refresh", "list", "show", "runs", "profile"]},
        {"name": "Curation & config", "commands": ["same-as", "config"]},
    ],
    "artmind topic": [
        {"name": "Topic pages", "commands": ["build", "refresh", "list", "show", "delete"]},
        {"name": "Topic plans", "commands": ["plan"]},
    ],
    "artmind query topics": [
        {"name": "Topic plans", "commands": ["plan", "run"]},
    ],
    "artmind query": [
        {"name": "Graph patterns", "commands": ["graph"]},
        {"name": "Saved views & insights", "commands": ["views", "insights", "topics"]},
        {
            "name": "Lookups",
            "commands": [
                "orient",
                "domains-overview",
                "catalogue",
                "assets",
                "vector-text",
                "survey",
                "find",
                "page",
                "entity-resolve",
                "chunks",
                "entity-context",
                "entity-history",
                "happenings",
                "document-history",
                "part",
                "text2sql",
                "resolve-key",
            ],
        },
    ],
}


class _RootGroup(click.RichGroup):
    """The root group: an uncaught connection failure to a store exits 3 (spec C6).

    Anything else keeps today's behaviour: ClickException exits 1, a usage error 2, an
    unexpected exception its traceback and 1.
    """

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except Exception as exc:
            exit_on_store_failure(exc, ctx)
            raise


@click.group(cls=_RootGroup)
@click.version_option(
    package_name="artmind9", prog_name="artmind", message="%(prog)s %(version)s",
    help="Print the installed artmind version (`artmind X.Y.Z`) and exit.",
)
def cli():
    """Artmind — a knowledge system that synchronizes with your mind."""
    pass


def _echo_json(payload: dict, compact: bool = False) -> None:
    ctx = click.get_current_context(silent=True)
    flagged = ctx.find_root().meta.pop(_UNKNOWN_DOMAIN_META, None) if ctx is not None else None
    behind = ctx.find_root().meta.pop(_data_model.WARNING_META, None) if ctx is not None else None
    if behind:
        flagged = [*(flagged or []), behind]
    if flagged and isinstance(payload, dict):
        existing = payload.get("warnings")
        payload = {**payload, "warnings": [*(existing if isinstance(existing, list) else []), *flagged]}
    payload = envelope(payload, ctx)  # command / warnings / next (cli_conventions, spec C1+C4)
    observe_output_full = payload
    # DuckDB DATE/TIMESTAMP/DECIMAL values arrive here straight off a result set
    # (`db sql`, `query text2sql`) and aren't JSON-serializable. `default=str`
    # renders them rather than crashing the CLI's only output path -- same call
    # this repo already makes for column profiles in `structured/pipeline.py`.
    kwargs = {"ensure_ascii": False, "default": str}
    if compact:
        kwargs["separators"] = (",", ":")
    else:
        kwargs["indent"] = 2
    from artmind import result_store

    try:
        budget = result_store.current_budget()
    except result_store.BudgetError as exc:
        raise click.ClickException(str(exc)) from exc
    declared = LIST_KEY.get(_command_path(ctx)) if ctx is not None else None
    out, payload_chars, shown_chars, handle = result_store.fit(
        payload, budget, lambda p: json.dumps(p, **kwargs), declared, LOGS_DIR / "results")
    # query-trace span evidence (from the full payload); a no-op outside a traced query
    observe_output(observe_output_full, payload_chars=payload_chars, shown_chars=shown_chars, handle=handle)
    click.echo(json.dumps(out, **kwargs))


def _require_ingest_extra() -> None:
    """Fail with a friendly hint if the optional `[ingest]` extra is missing.

    Document ingestion needs langchain-text-splitters (chunking) and, for
    non-markdown sources, the docling binary — all shipped only in the
    `artmind9[ingest]` extra. A core-only install still lists these commands in
    `--help`, so guard the callbacks that actually chunk rather than leaking a
    bare ModuleNotFoundError.
    """
    import importlib.util

    if importlib.util.find_spec("langchain_text_splitters") is None:
        raise click.ClickException(
            "This command needs the optional 'ingest' extra. Install it with: "
            "uv tool install 'artmind9[ingest]'"
        )


@cli.command()
@click.option("--host", default="127.0.0.1", show_default=True, help="Interface to bind.")
@click.option(
    "--port",
    default=None,
    type=int,
    help="Port to bind. Defaults to $ARTMIND_SERVE_PORT or 8377.",
)
def serve(host: str, port: int | None) -> None:
    """Run the warm query server; `artmind query` calls are proxied to it."""
    import uvicorn

    from artmind._entry import DEFAULT_PORT
    from artmind.server import create_app
    from paths import ARTMIND_VAULT_DIR

    if port is None:
        port = int(os.environ.get("ARTMIND_SERVE_PORT", DEFAULT_PORT))
    _serve_registry_check(vault_dir=ARTMIND_VAULT_DIR, port=port)
    click.echo(f"artmind serve listening on http://{host}:{port}")
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


def _serve_registry_check(*, vault_dir: Path | None, port: int) -> None:
    """Registry spec R6/R7, before serve binds: one warning for a vault with no registry
    entry (serve still runs, exactly as before), and a loud failure when its port is
    already taken -- naming the entry, what answers there, and the fix. Never writes."""
    from artmind import vault_registry as vr

    if vault_dir is None:
        return
    entry = vr.find(vault_dir)
    if entry is None:
        click.echo(f"artmind: this vault is not in the machine registry; run `artmind init` "
                   f"in {vault_dir} to register it (and give it its own port).", err=True)
    if not vr.port_in_use(port):
        return
    health = vr.probe_health(port)
    holder = (f"an artmind serve for {health.get('vault') or 'no vault'}" if health
              else "an unknown process")
    who = f"registry entry '{entry.name}'" if entry else "this vault (not registered)"
    raise click.ClickException(
        f"port {port} ({who}) is already in use by {holder}. Stop it, or move this vault: "
        f"`artmind vault register --port N --vault {shlex.quote(str(vault_dir))}`.")


@cli.command("chat-ui")
@click.option("--host", default="127.0.0.1", show_default=True, help="Interface to bind.")
@click.option("--port", default=8378, show_default=True, type=int, help="Port to bind.")
@aliased_option(
    "--acpCmd", "--acp-cmd",
    param="acp_cmd",
    default=None,
    help="ACP agent command for the 'opencode (ACP)' backend "
    "[default: $ARTMIND_ACP_AGENT_CMD or 'opencode acp'].",
)
@click.option(
    "--model",
    default=None,
    help="Model for the 'claude-sdk' backend, e.g. claude-sonnet-5 "
    "[default: $ARTMIND_SDK_MODEL, or the claude CLI's own default].",
)
@aliased_option(
    "--baseUrl", "--base-url",
    param="base_url",
    default=None,
    help="Custom endpoint for the 'claude-sdk' backend's claude CLI "
    "[default: $ARTMIND_SDK_BASE_URL, or the CLI's normal login]. Pass "
    "--baseUrl \"\" to force the CLI's normal login for this run even if "
    "$ARTMIND_SDK_BASE_URL is set.",
)
def chat_ui(
    host: str, port: int, acp_cmd: str | None, model: str | None, base_url: str | None
) -> None:
    """Launch the artmind chat web UI (Claude Agent SDK or an ACP agent)."""
    from artmind.webui.app import run_chat_ui
    from artmind.webui.backends import set_acp_agent_cmd, set_sdk_base_url, set_sdk_model

    set_acp_agent_cmd(acp_cmd)
    set_sdk_model(model)
    set_sdk_base_url(base_url)
    click.echo(f"artmind chat UI on http://{host}:{port}")
    run_chat_ui(host=host, port=port)


@cli.command("admin-ui")
@click.option("--host", default="127.0.0.1", show_default=True, help="Interface to bind.")
@click.option("--port", default=None, type=int,
              help="Port to bind. Defaults to $ARTMIND_ADMIN_UI_PORT (the vault's allocated port, "
                   "written by `artmind init`), else 8379.")
@aliased_option(
    "--acpCmd", "--acp-cmd",
    param="acp_cmd",
    default=None,
    help="ACP agent command for the 'opencode (ACP)' backend "
    "[default: $ARTMIND_ACP_AGENT_CMD or 'opencode acp'].",
)
@click.option(
    "--model",
    default=None,
    help="Model for the 'claude-sdk' backend, e.g. claude-sonnet-5 "
    "[default: $ARTMIND_SDK_MODEL, or the claude CLI's own default].",
)
@aliased_option(
    "--baseUrl", "--base-url",
    param="base_url",
    default=None,
    help="Custom endpoint for the 'claude-sdk' backend's claude CLI "
    "[default: $ARTMIND_SDK_BASE_URL, or the CLI's normal login]. Pass "
    "--baseUrl \"\" to force the CLI's normal login for this run even if "
    "$ARTMIND_SDK_BASE_URL is set.",
)
def admin_ui(
    host: str, port: int | None, acp_cmd: str | None, model: str | None, base_url: str | None
) -> None:
    """Launch the artmind admin web UI (Claude Agent SDK or an ACP agent)."""
    from artmind.vault_registry import ADMIN_UI_DEFAULT, ADMIN_UI_PORT_ENV
    from artmind.webui.app import run_admin_ui
    from artmind.webui.backends import set_acp_agent_cmd, set_sdk_base_url, set_sdk_model

    if port is None:
        try:
            port = int(os.environ.get(ADMIN_UI_PORT_ENV) or ADMIN_UI_DEFAULT)
        except ValueError:
            raise click.ClickException(f"{ADMIN_UI_PORT_ENV} is not a port number: {os.environ[ADMIN_UI_PORT_ENV]!r}")

    set_acp_agent_cmd(acp_cmd)
    set_sdk_model(model)
    set_sdk_base_url(base_url)
    click.echo(f"artmind admin UI on http://{host}:{port}")
    run_admin_ui(host=host, port=port)


# ── artmind domains ────────────────────────────────────────────────────────────


@cli.group()
def domains():
    """Manage domain schemas."""
    pass


@domains.command("list")
@compact_option
def list_domains(compact: bool):
    """List all available domain schemas, showing hierarchy."""
    all_domains = sorted(_get_available_domains())
    parents = [d for d in all_domains if '.' not in d]
    children = [d for d in all_domains if '.' in d]

    shown = set()
    for parent in parents:
        click.echo(parent, err=True)
        shown.add(parent)
        for child in children:
            if child.startswith(parent + '.'):
                click.echo(f"  {child}", err=True)
                shown.add(child)

    for child in children:
        if child not in shown:
            click.echo(child, err=True)
    _echo_json({"domains": all_domains, "rows_total": len(all_domains), "truncated": False}, compact)


@domains.command("add")
@compact_option
@click.argument("domain_file", type=click.Path(exists=True))
@unbuilt_dry_run_option
def add_domain(compact: bool, domain_file: str):
    """Add a domain schema from a YAML file."""
    source = Path(domain_file)
    with open(source) as f:
        data = yaml.safe_load(f)
    domain_name = data.get("name")
    if not domain_name:
        raise click.ClickException("Domain YAML must contain a 'name' field")
    dest = DOMAIN_SCHEMAS_DIR / f"{domain_name}_schema.yaml"
    shutil.copy(source, dest)
    click.echo(f"Domain '{domain_name}' added to {dest}", err=True)
    _echo_json({"domain": domain_name, "path": str(dest)}, compact)


@domains.command("delete")
@compact_option
@click.argument("domain_name")
@unbuilt_dry_run_option
def delete_domain(compact: bool, domain_name: str):
    """Delete a domain schema."""
    domain_file = DOMAIN_SCHEMAS_DIR / f"{domain_name}_schema.yaml"
    if not domain_file.exists():
        raise click.ClickException(f"Domain schema not found: {domain_file}")
    domain_file.unlink()
    click.echo(f"Domain '{domain_name}' deleted", err=True)
    _echo_json({"domain": domain_name, "path": str(domain_file), "deleted": True}, compact)


def _echo_domain_prompt(domain_name: str, prompt: str, compact: bool) -> None:
    """A prompt command: the text on stderr as before, the same text in `prompt` on stdout."""
    click.echo(prompt, err=True)
    _echo_json({"domain": domain_name, "prompt": prompt}, compact)


@domains.command("properties-prompt")
@compact_option
@click.argument("domain_name")
def get_properties(compact: bool, domain_name: str):
    """The prompt used to extract properties for the set of entities from a document chunk (assembled at runtime)"""
    from artmind.prompt_builder import assemble_properties_prompt

    data = _load_domain_schema(domain_name)
    _echo_domain_prompt(domain_name, assemble_properties_prompt(data), compact)


def _contract_issues_for(domain: str | None, warnings: dict) -> dict[str, list[dict]]:
    """{schema: [{code, text}]} for the schemas `domains validate` just warned about, from
    `contract_issues` (one call per schema)."""
    import yaml

    from artmind.schema_validate import contract_issues, schema_parse_error

    out: dict[str, list[dict]] = {}
    files = ([DOMAIN_SCHEMAS_DIR / f"{domain}_schema.yaml"] if domain
             else sorted(DOMAIN_SCHEMAS_DIR.glob("*_schema.yaml")))
    for path in files:
        if not path.is_file() or schema_parse_error(path):
            continue
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        name = domain or data.get("name", path.name.removesuffix("_schema.yaml"))
        issues = [{"code": c, "text": t} for c, t in contract_issues(data, name)]
        if issues:
            out[name] = issues
    return out


@domains.command("validate")
@click.option("--domain", default=None, help="Validate one schema by name. Default: all schemas.")
@compact_option
def domains_validate(domain: str | None, compact: bool):
    """Check schemas against the meta-schema contract in domains/meta.yaml.

    Fails loudly: a class missing `kind`, an entity_types list (pre-redesign
    format), or a reserved `_`-prefixed name are all reported here rather than
    surfacing later as a confusing extraction failure. A file that is not valid
    YAML is reported with its file name, line and column. A relationship named like
    one of artmind's own edges (`supersedes`, `relates_to`, ...) is a WARN: it
    is never written, so the schema should use another name. A `preprocess:` binding
    to a missing or invalid recipe, or to one whose `applies_to` lacks the source
    type, is an ERROR (JSON `preprocess_bindings`). A schema that breaks the schema-led
    contract (spec 2026-12-10 §11.5: identity, roles, closed types, ...) is an ERROR too, listed under
    `violations` and, with its code, under `contract_warnings` (`contract_count`); ingest refuses
    such a schema (docs/schema-port-guide.md). `extraction: open` is an error; `extraction: linking`
    is a WARN to remove the key.
    """
    from artmind.schema_validate import (
        load_meta, meta_template_warnings, property_reference_report, schema_warnings,
        validate_all, validate_schema, warn_all,
    )

    if domain:
        from artmind.schema_validate import schema_parse_error

        domain_file = DOMAIN_SCHEMAS_DIR / f"{domain}_schema.yaml"
        if not domain_file.exists():
            raise click.ClickException(f"Domain schema not found: {domain_file}")
        parse_error = schema_parse_error(domain_file)
        if parse_error:
            violations, warnings = {domain: [parse_error]}, {}
        else:
            data = _load_domain_schema(domain)
            errors = validate_schema(data, load_meta(), schema_name=domain)
            violations = {domain: errors} if errors else {}
            warnings = {domain: schema_warnings(data, domain)}
    else:
        violations = validate_all()
        warnings = warn_all()

    # Warnings are not failures (shipped schemas declare a few), but each is an
    # edge the write path will drop.
    # The contract issues are the bulk (about 470 on the packaged schemas), so they print last
    # under one line and travel structured, with their codes (plan P8a Task 2).
    for found in warnings.values():
        for w in found:
            click.echo(f"WARN   {w}", err=True)
    # The contract issues are errors (they are in `violations` and print as ERROR lines below);
    # they also travel structured, with their codes, under `contract_warnings` / `contract_count`.
    contract = _contract_issues_for(domain, warnings)
    contract_total = sum(len(v) for v in contract.values())

    # `warnings` is the envelope's own key, so the schema warnings keep their
    # per-domain shape under `schema_warnings`.
    from artmind.mart import validate as mart_validate

    mart_report = mart_validate.validate_all()
    if domain:
        mart_report = {k: v for k, v in mart_report.items() if k == domain}
    for name, rep in mart_report.items():
        for w in rep["warnings"]:
            click.echo(f"WARN   mart/{name}: {w}", err=True)
    mart_failed = {name: rep for name, rep in mart_report.items() if rep["errors"]}

    # Keys a mart declaration, insights config or saved view reads that the schema
    # does not declare (spec 2026-11-15 §2.6). Here only, never in `setup`.
    # A schema already in `violations` is skipped; both sides use `schema_key`, the
    # name `validate_all` keys a file by. The domain checked is the file's own name.
    from artmind.schema_validate import family_schema, schema_key

    if domain:
        names = [] if domain in violations else [domain]
    else:
        names = [p.name.removesuffix("_schema.yaml") for p in sorted(DOMAIN_SCHEMAS_DIR.glob("*_schema.yaml"))
                 if schema_key(p) not in violations]
    refs = {}
    for name in names:
        try:
            schema = family_schema(name, schemas_dir=DOMAIN_SCHEMAS_DIR)
        except Exception:
            continue  # reported by validate_all
        rep = property_reference_report(name, schema)
        if rep["errors"] or rep["warnings"]:
            refs[name] = rep
    meta_warnings = meta_template_warnings()
    for w in meta_warnings:
        click.echo(f"WARN   {w}", err=True)
    for rep in refs.values():
        for w in rep["warnings"]:
            click.echo(f"WARN   {w}", err=True)
    refs_failed = {name: rep for name, rep in refs.items() if rep["errors"]}

    # A `preprocess:` binding's recipe (spec 2026-12-05 §4.3). Here only, never in `setup`, so a
    # vault pulled before its recipe folder still sets up.
    from artmind.schema_validate import preprocess_binding_report

    bindings = {}
    for name in names:
        rep = preprocess_binding_report(name)
        if rep["errors"] or rep["warnings"]:
            bindings[name] = rep
    for rep in bindings.values():
        for w in rep["warnings"]:
            click.echo(f"WARN   {w}", err=True)
    bindings_failed = {name: rep for name, rep in bindings.items() if rep["errors"]}

    result = {
        "ok": not violations and not mart_failed and not refs_failed and not bindings_failed,
        "violations": {name: list(errors) for name, errors in violations.items()},
        "schema_warnings": {name: list(found) for name, found in warnings.items() if found},
        "contract_warnings": contract,
        "contract_count": contract_total,
        "mart": mart_report,
        "property_references": refs,
        "meta_warnings": meta_warnings,
        "preprocess_bindings": bindings,
    }
    if not violations and not mart_failed and not refs_failed and not bindings_failed:
        click.echo("All schemas valid.", err=True)
        _echo_json(result, compact)
        return
    for name, errors in violations.items():
        for e in errors:
            click.echo(f"ERROR  {e}", err=True)
    for name, rep in mart_failed.items():
        for e in rep["errors"]:
            click.echo(f"ERROR  mart/{name}: {e}", err=True)
    for name, rep in refs_failed.items():
        for e in rep["errors"]:
            click.echo(f"ERROR  {e}", err=True)
    for name, rep in bindings_failed.items():
        for e in rep["errors"]:
            click.echo(f"ERROR  {e}", err=True)
    _echo_json(result, compact)
    parts = [f"{n} {what}" for n, what in (
        (len(violations), "schema(s)"), (len(mart_failed), "mart declaration(s)"),
        (len(refs_failed), "domain(s) with undeclared property references"),
        (len(bindings_failed), "domain(s) with a broken preprocess binding")) if n]
    raise click.ClickException(f"{', '.join(parts)} failed validation")


@domains.command("property-audit")
@click.option("--domain", required=True, help="Domain whose staged observations to audit")
@click.option("--graph", "with_graph", is_flag=True, help="Also count open projection conflicts per key (reads Neo4j)")
@compact_option
def domains_property_audit(domain: str, with_graph: bool, compact: bool) -> None:
    """Propose keep, drop or required for each property key of a domain's classes.

    Read-only, no LLM: reads the staging (observations and chunk text) of the domain and its
    children, their schemas, the mart declaration, insights config, saved views and topic
    plans. Lists key names, counts and shares, never values. A key is `declared` when the schema
    of the domain each observation was extracted under declares it (a child's own schema, not the
    root's), as retime judges it. After editing the schema, `artmind ingest retime --domain D
    --dryRun` shows what a trim would drop; for a family root, run it once per child domain
    (`--domain root.child`) and once for the root's own folder.
    """
    from artmind import ingest as _ingest
    from artmind import property_audit
    from artmind.schema_validate import family_schema, schema_parse_error
    from artmind.temporal import load_schema

    schema_file = DOMAIN_SCHEMAS_DIR / f"{domain}_schema.yaml"
    if not schema_file.exists():
        raise click.ClickException(f"Domain schema not found: {schema_file}")
    for f in [schema_file, *sorted(DOMAIN_SCHEMAS_DIR.glob(f"{domain}.*_schema.yaml"))]:
        if (parse_error := schema_parse_error(f)):
            raise click.ClickException(parse_error)
    schema = family_schema(domain, schemas_dir=DOMAIN_SCHEMAS_DIR)
    report = property_audit.audit(
        domain, schema, kg_dir=_ingest.KG_DIR,
        depended_on=property_audit.depended_on_keys(domain, schema),
        conflicts=property_audit.graph_conflicts(domain) if with_graph else None,
        leaf_schema=lambda name: load_schema(name, schemas_dir=DOMAIN_SCHEMAS_DIR),
    )
    report["next"] = "artmind domains validate"
    _echo_json(report, compact)


@domains.command("harmonize")
@click.option("--domain", default=None, help="Child domain to harmonize (e.g. fiction.thriller). Default: all children.")
@dry_run_option("Show what would change without writing.")
@compact_option
def domains_harmonize(domain: str | None, dry_run: bool, compact: bool):
    """Sync child domain schemas against their parent's entity types.

    Copies any entity, property, and relationship blocks that exist in the
    parent but are missing from the child. Never removes child-specific extras.
    """
    if domain:
        if '.' not in domain:
            raise click.ClickException(f"'{domain}' has no parent (no '.' in name). Only child domains can be harmonized.")
        results = [harmonize_schema(domain, dry_run=dry_run)]
    else:
        results = harmonize_all(dry_run=dry_run)

    if not results:
        click.echo("No child schemas found.", err=True)

    for r in results:
        if r.status == 'error':
            click.echo(f"{r.domain}  ERROR: {r.error}", err=True)
        elif r.status == 'in_sync':
            click.echo(f"{r.domain}  already in sync", err=True)
        elif r.status == 'dry_run':
            click.echo(f"{r.domain}  would add entity types: {r.added}", err=True)
        else:
            click.echo(f"{r.domain}  added entity types: {r.added}", err=True)
    _echo_json({
        "dry_run": dry_run,
        "results": [{"domain": r.domain, "status": r.status, "added": list(r.added), "error": r.error or None}
                    for r in results],
    }, compact)


# ── artmind ingest ─────────────────────────────────────────────────────────────


@cli.group()
def ingest():
    """Manage document ingestion (sync, async, pending, status, results,...), table -> graph projection (table2graph; table2graph --pending lists the tables waiting), summary backfill (summarise [--domain] [--match] [--dryRun]), property backfill (backfill-properties --domain D --entityClass C --property P [--undo RUN_ID | --retryCommit RUN_ID] [--dryRun]), re-dating from the current schema (retime), and a read-only date audit (date-audit --domain D: how each class is dated). Writes take --dryRun: `sync --dryRun` lists files by tier with an LLM-call estimate; every dry run returns an `effect` block."""
    pass


def _manifest_for_ingest(path: Path, files: "list[Path]") -> "tuple[object | None, list[Path]]":
    """Load the vault manifest and drop files no mapping covers.

    Filtering applies to a directory WALK only -- naming a file is an explicit
    request and is always honoured, mapped or not. Returns the manifest (None
    outside a vault) alongside the files to actually ingest.

    Thin CLI-flavoured wrapper around `artmind.manifest.filter_for_ingest`
    (shared with the admin console's `/api/ingest`) that translates a
    `ManifestError` into the `click.ClickException` this surface expects.
    """
    from artmind.manifest import ManifestError, filter_for_ingest
    from paths import ARTMIND_VAULT_DIR

    try:
        vault_manifest, kept, skipped = filter_for_ingest(ARTMIND_VAULT_DIR, path, files)
    except ManifestError as e:
        # Ingesting into the wrong domains because a mapping was mistyped is
        # worse than refusing to start.
        raise click.ClickException(str(e))

    if skipped:
        logger.info(
            "Skipped {} file(s) no mapping covers "
            "(.artmind/vault.yaml, ingest.mappings)", skipped,
        )
    return vault_manifest, kept


def _validate_manifest_domains(vault_manifest) -> None:
    """CLI translation of `manifest.validate_domains` (see it for the rule).

    A thin wrapper on purpose: the admin console enforces the same rule and
    translates the same error into an HTTP 400, so there is one implementation
    rather than one per entry point.
    """
    from artmind.manifest import ManifestError, validate_domains

    try:
        validate_domains(vault_manifest, _get_available_domains())
    except ManifestError as e:
        raise click.ClickException(str(e))


def _check_named_file_supported(path: Path) -> None:
    """Naming a file is an explicit request. If artmind cannot ingest its
    type at all, say so now -- otherwise it falls through to docling and
    produces a generic conversion failure that never names the real cause."""
    if path.is_file() and not is_supported(path):
        raise click.ClickException(
            f"Cannot ingest '{path.name}': artmind does not support "
            f"'{path.suffix}' files. Supported types: "
            f"{', '.join(sorted(SUPPORTED_SUFFIXES))}."
        )


_REEXTRACT_HELP = (
    "Re-run the LLM extraction of notes and converted documents (pdf, docx, pptx, ...) that have"
    " not changed, under the schema as it stands now -- for after a schema/prompt change"
    " (`init --force`), which an unchanged file otherwise ignores (a note takes the metadata-only"
    " fast path, a binary is a no-op). Nothing is edited or converted again (a document is"
    " re-extracted from the markdown already stored; a .docx is converted again, which adds"
    " Word comments missing from an older conversion) and the version stays unless that"
    " conversion changed the body; the graph contribution is replaced as for a content change. Narrow what it re-extracts with --match"
    " or a folder FILE_PATH: it is an LLM call per chunk. Tables and ad-hoc files ignore it."
)
_MATCH_HELP = (
    "Only ingest files whose path relative to FILE_PATH (or whose name) matches this glob,"
    " e.g. 'Journal/2026-*.md'. Repeatable. Applies to a directory FILE_PATH."
)


def _filter_match(files: "list[Path]", base: Path, patterns: "tuple[str, ...]") -> "list[Path]":
    """Keep the files `--match` names: any pattern matching the path relative to
    `base` (posix) or the bare file name. No patterns keeps everything. Matching
    nothing is an error -- a mistyped glob must not read as "nothing to do"."""
    if not patterns:
        return files
    import fnmatch

    root = base if base.is_dir() else base.parent

    def _hit(f: Path) -> bool:
        try:
            rel = f.relative_to(root).as_posix()
        except ValueError:
            rel = f.as_posix()
        return any(fnmatch.fnmatchcase(rel, p) or fnmatch.fnmatchcase(f.name, p) for p in patterns)

    kept = [f for f in files if _hit(f)]
    if not kept:
        raise click.ClickException(f"--match {', '.join(patterns)}: no file under {base} matches")
    return kept


@ingest.command("sync")
@click.argument("file_path", type=click.Path(exists=True))
@click.option(
    "--domain", default=None,
    help="Domain to assign. Vault-native markdown: a fallback only — a file's own"
    " '_domain' frontmatter wins when present (docs/document-identity.md). Prompted"
    " when ingesting a single file with neither. Required for structured/binary files.",
)
@click.option(
    "--setDomain", "set_domain", default=None,
    help="Force this domain onto every vault-native file ingested, overriding its"
    " own '_domain' frontmatter, and force re-extraction under the new schema.",
)
@click.option("--reextract", is_flag=True, help=_REEXTRACT_HELP)
@click.option("--match", "match", multiple=True, help=_MATCH_HELP)
@click.option("--fork", is_flag=True, help="On an _artmind_id collision (two live files, one id), mint a fresh id for the newcomer instead of refusing.")
@click.option("--adopt", is_flag=True, help="On an _artmind_id collision, transfer identity to the newcomer instead of refusing (the old claimant is left as-is).")
@click.option("--force", is_flag=True, help="Structured (csv/xlsx) files only: ingest even if identical content is already registered.")
@aliased_option("--stageOnly", "--stage-only", param="stage_only", is_flag=True, help="Extract KG JSON but do not write to the graph (leaves it staged for a later commit)")
@click.option(
    "--refreshMode", "refresh_mode",
    type=click.Choice(["replace", "temporal"]), default=None,
    help="Structured (csv/xlsx) files only: replace overwrites the table on re-ingest;"
    " temporal keeps full SCD-2 history (requires --businessKey). Default: the table's"
    " recorded mode if it already exists, else replace. Ignored for KG documents.",
)
@click.option(
    "--tableName", "table_name", default=None,
    help="Structured (csv/xlsx) single file only: the table to load into, instead of one"
    " named after the file. Use one name for every export of the same report — into a"
    " temporal table, each export then lands as a new SCD-2 version.",
)
@click.option(
    "--businessKey", "business_key", default=None,
    help="Structured files only: business-key column(s) identifying the same logical row across"
    " refreshes, comma-splittable (e.g. 'id' or 'id,region'). Required with --refreshMode temporal.",
)
@click.option(
    "--effectiveDateColumn", "effective_date_column", default=None,
    help="Structured files only: column supplying each row's effective date for temporal refresh"
    " (falls back to the ingest date when omitted or null on a row).",
)
@dry_run_option(
    "List the files this sync would ingest by tier (content / metadata / unchanged) with an upper-bound"
    " LLM call estimate; converts, stamps, registers and extracts nothing."
)
@compact_option
def ingest_sync(
    file_path: str,
    domain: str | None,
    set_domain: str | None,
    reextract: bool,
    match: tuple[str, ...],
    fork: bool,
    adopt: bool,
    force: bool,
    stage_only: bool,
    refresh_mode: str | None,
    table_name: str | None,
    business_key: str | None,
    effective_date_column: str | None,
    dry_run: bool,
    compact: bool,
):
    """Ingest a file or directory synchronously (blocking)."""
    _require_ingest_extra()
    _setup_logger()
    env = load_env()
    image_model = env.get("ARTMIND_IMAGE_MODEL", "gemma4:e4b")
    text_model = resolve_llm_model(env)
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
    chunk_size = int(env.get("ARTMIND_KG_CHUNK_SIZE", "6000"))

    path = Path(file_path)
    _check_named_file_supported(path)
    if table_name and not (path.is_file() and is_structured_source(path)):
        # One name for a directory's worth of files would load each over the
        # last, in walk order rather than export order.
        raise click.ClickException("--tableName applies to a single csv/xlsx file, not a directory or a document")
    files = collect_ingest_files(path)

    # The manifest does two jobs (docs/vault.md): it says which domain governs
    # a path, and whether the path is ingested at all. Filtering applies to a
    # directory WALK only -- naming a file is an explicit request and is
    # always honoured, mapped or not.
    vault_manifest, files = _manifest_for_ingest(path, files)
    files = _filter_match(files, path, match)

    from paths import ARTMIND_VAULT_DIR

    def _mapped_domain(f: Path) -> str | None:
        if vault_manifest is None:
            return None
        return vault_manifest.domain_for_path(f, ARTMIND_VAULT_DIR)

    # A single file with no domain source at all is worth an interactive
    # prompt; a directory batch is not (frontmatter is expected to carry
    # `_domain` per-file — see docs/document-identity.md). A folder mapping is
    # also a domain source: a manifest saying "notes/** -> personal_journal"
    # should not force a prompt just because the walk happened to filter down
    # to one file.
    if domain is None and set_domain is None and len(files) == 1 and not is_structured_source(files[0]):
        from artmind.ingest import _parse_md_frontmatter

        frontmatter_domain = None
        if files[0].suffix.lower() == ".md":
            meta, _ = _parse_md_frontmatter(files[0].read_text(encoding="utf-8"))
            frontmatter_domain = meta.get("_domain")
        if not frontmatter_domain and not _mapped_domain(files[0]):
            domain = _prompt_for_domain()
    if domain is not None and domain not in _get_available_domains():
        raise click.ClickException(
            f"Unknown domain '{domain}'. Run 'artmind domains list' to see available domains."
        )

    _validate_manifest_domains(vault_manifest)

    from artmind import ingest_plan

    def _planned_domain(f: Path) -> str | None:
        if is_structured_source(f):
            return set_domain or _mapped_domain(f) or domain
        return _mapped_domain(f) or domain

    plan = ingest_plan.plan_sync(
        files, domain_for=_planned_domain, set_domain=set_domain, fork=fork, adopt=adopt,
        reextract=reextract, chunk_size=chunk_size, root=ARTMIND_VAULT_DIR,
    )
    effect = ingest_plan.effect_for(plan, model=text_model, stage_only=stage_only, reextract=reextract)
    narrator_missing = _narrator_gate(
        {p["domain"] for p in plan["files"] if p["tier"] != "unchanged" and p.get("domain")}, dry_run=dry_run)
    if dry_run:
        by_tier = {t: [p for p in plan["files"] if p["tier"] == t] for t in ingest_plan.TIERS}
        dry_warnings = [_narrator_message(m) for m in narrator_missing] + ingest_plan.audio_warnings(plan)
        _echo_json(with_effect({
            "files": len(files),
            "tiers": {t: len(v) for t, v in by_tier.items()},
            "plan": plan["files"],
            "errors": plan["errors"],
            "stage_only": stage_only,
            **({"warnings": dry_warnings} if dry_warnings else {}),
            **({"next": narrator_missing[0]["command"]} if narrator_missing else {}),
        }, effect, dry_run=True), compact)
        return

    logger.info(
        "═══ Sync ingest: {} file(s) | domain={} | image_model={} | text_model={} | embed={} | chunk_size={}",
        len(files),
        domain or "(from frontmatter)",
        image_model,
        text_model,
        embed_model,
        chunk_size,
    )
    for name in (f.name for f in files):
        logger.debug("  File: {}", name)
    t_batch = time.monotonic()
    ok_count, fail_count = 0, 0
    failed_files: list[str] = []
    # One file rebuilds incrementally; a directory defers to one full rebuild.
    defer_rebuild = len(files) > 1 and not stage_only
    deferred_domains: set[str] = set()
    committed_domains: set[str] = set()  # committed with their own incremental rebuild
    proposed_by_domain: dict[str, int] = {}  # linking domains this run staged names for
    image_totals: dict[str, int] = {}  # counts only, from notes with embedded images
    for f in files:
        try:
            if is_structured_source(f):
                # Same precedence as a document, minus frontmatter (a csv/xlsx
                # has none): --setDomain > the folder mapping > --domain as
                # the fallback -- matching worker.py's _domain_for.
                structured_domain = set_domain or _mapped_domain(f) or domain
                if structured_domain is None:
                    fail_count += 1
                    failed_files.append(f.name)
                    logger.error(
                        "{}: no domain for this structured file -- map its folder in "
                        ".artmind/vault.yaml (ingest.mappings) or pass --domain",
                        f.name,
                    )
                    continue
                res = ingest_structured_file(
                    f,
                    structured_domain,
                    table=table_name,
                    force=force,
                    refresh_mode=refresh_mode,
                    business_key=business_key,
                    effective_date_column=effective_date_column,
                )
                ok_count += 1 if res.get("status") == "ok" else 0
                continue
            # `ingest.py` computes `set_domain or prior_domain or domain`, so
            # passing the mapped domain here lands the mapping in exactly the
            # right precedence slot: --setDomain > the file's own _domain >
            # the folder mapping > --domain as the fallback.
            result = ingest_file(
                f, image_model, _mapped_domain(f) or domain, chunk_size=chunk_size,
                set_domain=set_domain, fork=fork, adopt=adopt, reextract=reextract,
            )
            for k, v in (result.get("images") or {}).items():
                if isinstance(v, int):
                    image_totals[k] = image_totals.get(k, 0) + v
            if result.get("status") == "ok":
                # artmind never commits (spec 2026-09-26, D1): the frontmatter
                # write stays on disk for Obsidian Git to commit.
                effective_domain = result.get("domain", domain)
                # A directory batch DEFERS the projection to one full rebuild
                # at the end. Rebuilding incrementally per document would
                # recompute the same aggregates once per contributing file —
                # and, worse, would run the embed sweep against descriptions
                # that the next file is about to change.
                kg_ok = ingest_to_kg(
                    result, effective_domain, text_model, embed_model, chunk_size,
                    stage_only=stage_only, defer_rebuild=defer_rebuild,
                )
                # kg_ok is True for a short-circuited no_op/metadata_only file
                # just as much as for one that did real extraction -- only the
                # latter leaves anything for a deferred rebuild to pick up.
                if kg_ok and defer_rebuild and kg_work_was_done(result):
                    deferred_domains.add(effective_domain)
                elif kg_ok and not stage_only and kg_work_was_done(result):
                    committed_domains.add(effective_domain)
                if kg_ok:
                    proposed_by_domain[effective_domain] = (
                        proposed_by_domain.get(effective_domain, 0) + int(result.get("proposed_names") or 0))
                if kg_ok:
                    ok_count += 1
                else:
                    fail_count += 1
                    failed_files.append(f.name)
                    logger.error("KG ingestion failed for {}", f.name)
            else:
                fail_count += 1
                failed_files.append(f.name)
                logger.error("Ingestion failed for {}: {}", f.name, result.get("error"))
        except Exception as e:
            fail_count += 1
            failed_files.append(f.name)
            logger.error("Unexpected error processing {}: {}", f, e)

    promote_warnings: list[str] = []
    if committed_domains - deferred_domains:
        from artmind.vocabulary import promote as _promote_now

        for committed in sorted(committed_domains - deferred_domains):  # no later rebuild: its own, if it rekeyed
            promote_warnings.extend(_promote_now.run_hook(committed, rebuild=True))
    if deferred_domains:
        from artmind.ingest import rebuild_projection

        logger.info(
            "═══ Deferred projection rebuild over {} domain(s)", len(deferred_domains)
        )
        from artmind.vocabulary import promote as _promote

        for deferred_domain in sorted(deferred_domains):
            promote_warnings.extend(_promote.run_hook(deferred_domain))  # rekeys; this loop rebuilds once
            summary = rebuild_projection(deferred_domain)
            logger.info("Projection rebuilt for {}: {}", deferred_domain, summary)

    vocabulary_report, vocabulary_next, empty_warnings = _vocabulary_report(proposed_by_domain)
    promote_warnings.extend(empty_warnings)

    elapsed = time.monotonic() - t_batch
    logger.info(
        "═══ Sync ingest complete in {:.1f}s — ok={}, failed={}",
        elapsed,
        ok_count,
        fail_count,
        )
    _echo_json({
        "files": len(files), "ok": ok_count, "failed": fail_count, "failed_files": failed_files,
        "elapsed_seconds": round(elapsed, 1), "stage_only": stage_only,
        "projection_rebuilt": sorted(deferred_domains), "effect": effect.to_json(),
        "warnings": promote_warnings,
        **({"vocabulary": vocabulary_report} if vocabulary_report else {}),
        **({"images": image_totals} if image_totals.get("embeds") else {}),
        **({"next": vocabulary_next} if vocabulary_next else {}),
    }, compact)


def _vocabulary_report(proposed_by_domain: dict[str, int]) -> tuple[dict, str | None, list[str]]:
    """`ingest sync`'s `vocabulary` block: per linking domain the run touched, the pending entries
    (after promotion) and the document-scoped names it proposed; plus the `next` that lists them.
    A domain with documents and no accepted entry carries `empty: true`, a warning and, when
    nothing is pending to review, `next` = the `vocabulary propose` dry run. Counts only. Never
    raises: a domain whose schema or vocabulary cannot be read is left out."""
    from artmind.vocabulary import model as vocab_model
    from artmind.vocabulary import status as vocab_status

    report: dict[str, dict] = {}
    next_step = None
    empty_next = None
    warnings: list[str] = []
    for domain in sorted(proposed_by_domain):
        try:
            pending = sum(1 for e in vocab_model.load_for(domain).entries if e.status == "pending")
        except Exception as e:
            logger.warning("{}: vocabulary report skipped: {}", domain, e)
            continue
        report[domain] = {"pending": pending, "proposed_names": proposed_by_domain[domain]}
        st = vocab_status.safe_status(domain)
        if st and st["empty"]:
            report[domain]["empty"] = True
            warnings.append(vocab_status.warning_text(st))
            if empty_next is None:
                empty_next = vocab_status.propose_command(domain)
        elif pending and next_step is None:
            next_step = f"artmind vocabulary list --domain {domain} --status pending"
    return report, next_step or empty_next, warnings


@ingest.command("async")
@click.argument("file_paths", type=click.Path(), nargs=-1)
@click.option(
    "--domain", default=None,
    help="Domain to assign. Vault-native markdown: a fallback only — a file's own"
    " '_domain' frontmatter or a vault.yaml mapping wins when present. Prompted"
    " when ingesting a single file with none of those. Required for a single"
    " structured/binary file with no mapping.",
)
@click.option("--force", is_flag=True, help="Ingest even if identical content is already registered")
@click.option("--reextract", is_flag=True, help=_REEXTRACT_HELP)
@click.option("--match", "match", multiple=True, help=_MATCH_HELP)
@aliased_option("--stageOnly", "--stage-only", param="stage_only", is_flag=True, help="Extract KG JSON but do not write to the graph (leaves it staged for a later commit)")
@click.option(
    "--pending", "pending", is_flag=True,
    help="Instead of FILE_PATH: enqueue exactly the files `ingest pending` lists (new or"
    " changed mapped files in this vault), as one job. Prints {\"job_id\": null,"
    " \"file_count\": 0} when nothing is pending.",
)
@compact_option
@unbuilt_dry_run_option
def ingest_async(
    file_paths: tuple[str, ...], domain: str | None, force: bool, reextract: bool, match: tuple[str, ...],
    stage_only: bool, pending: bool, compact: bool,
):
    """Submit files and/or directories for background ingestion; returns job_id immediately.

    Several FILE_PATHs go in as ONE job (a file named twice, or inside a named
    directory, is queued once). The worker processes a job's files one at a
    time, in order; extraction fans out across a file's chunks
    (ARTMIND_INGEST_MAX_WORKERS), not across files.

    With --pending (and no FILE_PATH), submits the vault's pending files
    instead: exactly what `artmind ingest pending` lists.
    """
    _require_ingest_extra()
    _setup_logger()
    if pending:
        if file_paths:
            raise click.ClickException("--pending takes no FILE_PATH: it submits the vault's pending files")
        if match:
            raise click.ClickException("--match filters FILE_PATH's files; --pending takes none")
        _submit_pending(
            domain=domain, force=force, stage_only=stage_only, reextract=reextract, compact=compact,
        )
        return
    if not file_paths:
        raise click.ClickException("Give a FILE_PATH to ingest, or --pending for the vault's pending files")
    missing = [p for p in file_paths if not Path(p).exists()]
    if missing:
        raise click.ClickException(f"Path does not exist: {', '.join(missing)}. Nothing was queued.")

    files: list[Path] = []
    vault_manifest = None
    seen: set[Path] = set()
    for named in file_paths:
        path = Path(named)
        _check_named_file_supported(path)
        found = collect_ingest_files(path)
        vault_manifest, found = _manifest_for_ingest(path, found)
        for f in _filter_match(found, path, match):
            if f.resolve() not in seen:
                seen.add(f.resolve())
                files.append(f)
    path = Path(file_paths[0])  # the "no files found" message below names the first

    from paths import ARTMIND_VAULT_DIR

    def _mapped_domain(f: Path) -> str | None:
        if vault_manifest is None:
            return None
        return vault_manifest.domain_for_path(f, ARTMIND_VAULT_DIR)

    # Mirrors ingest_sync's rule exactly (cli.py, ingest_sync above): a single
    # file with no domain source at all is worth an interactive prompt; a
    # directory batch is not, since a folder mapping or per-file frontmatter is
    # expected to resolve it. worker.py's _domain_for re-derives this the same
    # way once the job actually runs, so `domain` staying None here is exactly
    # as safe as it already is for `ingest sync` -- previously this prompted
    # unconditionally, ignoring vault.yaml entirely even when every file in the
    # batch was already fully mapped.
    if domain is None and len(files) == 1 and not is_structured_source(files[0]):
        from artmind.ingest import _parse_md_frontmatter

        frontmatter_domain = None
        if files[0].suffix.lower() == ".md":
            meta, _ = _parse_md_frontmatter(files[0].read_text(encoding="utf-8"))
            frontmatter_domain = meta.get("_domain")
        if not frontmatter_domain and not _mapped_domain(files[0]):
            domain = _prompt_for_domain()
    elif (
        domain is None and len(files) == 1 and is_structured_source(files[0])
        and not _mapped_domain(files[0])
    ):
        domain = _prompt_for_domain()
    if domain is not None and domain not in _get_available_domains():
        raise click.ClickException(
            f"Unknown domain '{domain}'. Run 'artmind domains list' to see available domains."
        )

    _validate_manifest_domains(vault_manifest)
    if not files:
        raise click.ClickException(f"No files found in {', '.join(file_paths)}")

    _narrator_gate({d for d in [domain, *(_mapped_domain(f) for f in files)] if d}, dry_run=False)
    batch_files = [str(f.resolve()) for f in files]
    _submit_job(
        batch_files, domain=domain, force=force, stage_only=stage_only, reextract=reextract,
        compact=compact,
    )


def _submit_job(
    batch_files: list[str], *, domain: str | None, force: bool, stage_only: bool,
    compact: bool, reextract: bool = False,
) -> None:
    """Create the job, make sure a worker runs it, print it -- `ingest
    async`'s one output shape, with or without --pending."""
    job_id = _create_job(
        batch_files, domain=domain, force=force, stage_only=stage_only, reextract=reextract,
    )
    _ensure_worker_running()

    _echo_json({
        "job_id": job_id,
        "domain": domain,
        "file_count": len(batch_files),
        "submitted_at": datetime.now().isoformat(),
        "message": f"Job submitted with {len(batch_files)} file(s)",
    }, compact)


def _submit_pending(
    *, domain: str | None, force: bool, stage_only: bool, compact: bool, reextract: bool = False,
) -> None:
    """`ingest async --pending` (spec 2026-09-30 §6 X3): one job for exactly
    `ingest pending`'s list. `--domain` is only the fallback for a file no
    mapping covers, as for any directory submission."""
    from artmind.ingest_pending import pending_files
    from artmind.manifest import load as load_manifest

    vault_dir = _vault_or_raise()
    if domain is not None and domain not in _get_available_domains():
        raise click.ClickException(
            f"Unknown domain '{domain}'. Run 'artmind domains list' to see available domains."
        )
    files = pending_files(vault_dir, _pending_report(vault_dir))
    if not files:
        _echo_json({"job_id": None, "file_count": 0}, compact)
        return
    _validate_manifest_domains(load_manifest(vault_dir))
    _submit_job(
        [str(f) for f in files], domain=domain, force=force, stage_only=stage_only,
        reextract=reextract, compact=compact,
    )


def _vault_or_raise() -> Path:
    """The vault this command runs in (`paths.ARTMIND_VAULT_DIR`, as every
    ingest command resolves it), or a ClickException outside one."""
    from paths import ARTMIND_VAULT_DIR

    if ARTMIND_VAULT_DIR is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )
    return ARTMIND_VAULT_DIR


def _pending_report(vault_dir: Path) -> dict:
    """`ingest_pending.pending`, with a broken manifest as a ClickException."""
    from artmind.ingest_pending import pending
    from artmind.manifest import ManifestError

    try:
        return pending(vault_dir)
    except ManifestError as e:
        raise click.ClickException(str(e))


@ingest.command("pending")
@compact_option
def ingest_pending_cmd(compact: bool):
    """List the mapped files an ingest would do work on: new, or changed since their last ingest. Read-only, no LLM.

    Walks the vault exactly as `ingest async <vault>` does (mapped folders
    only; no dot-folders, no _Inbox) and applies the ingest's own rules to
    each file: a note is listed when its body changed since the extraction
    staged in its document.json (or its `_domain` changed), a binary when its
    bytes differ from the ones last converted, a table (csv/xlsx) when its
    bytes differ from the ones registered. A note that only moved is not
    listed -- re-ingesting it extracts nothing. Prints `{notes, binaries,
    tables, errors}`: each entry a vault-relative `path` and a `reason`
    (`new` / `changed`); `errors` names mapped files the ingest would refuse
    as they stand. `ingest async --pending` enqueues exactly this list.
    """
    _setup_logger()
    _echo_json(_pending_report(_vault_or_raise()), compact)


@ingest.command("empty-extractions")
@click.option("--domain", "domain", multiple=True,
              help="Only these domains or domain families (repeatable; comma-splittable). Default: all")
@click.option("--minChars", "min_chars", type=int, default=200, show_default=True,
              help="Ignore notes whose staged chunk text is shorter than this")
@compact_option
def ingest_empty_extractions(domain: tuple, min_chars: int, compact: bool) -> None:
    """List staged notes whose extraction is empty although their text is not. Read-only: no Neo4j, no LLM.

    A re-extraction that came back empty used to replace a note's facts
    silently. Prints `{notes, scanned}`: each note's vault-relative `path`,
    `domain`, staged `chars` and `chunks`. Re-extract one with
    `artmind ingest sync "<path>" --reextract`.
    """
    import paths
    from artmind.staging_audit import empty_extractions

    _echo_json(empty_extractions(paths.KG_DIR, domains=_parse_repeatable(domain) or None,
                                 min_chars=min_chars), compact)


@ingest.command("date-audit")
@click.option("--domain", required=True, help="Domain whose staged facts to audit")
@compact_option
def ingest_date_audit(domain: str, compact: bool) -> None:
    """Per class: share of facts dated by their own property, precision mix, ranges, unparsed dates.

    \b
    Read-only: staging only, no LLM, no Neo4j. Counts only; no value is printed.
    One row per class with a temporal: property: observations, dated_by_property,
    share, precision, ranges, unparsed. When a value is unparsed, `next` is the
    `ingest retime` dry run.
    """
    from artmind import date_audit

    _echo_json(date_audit.audit_domain(domain), compact)


@ingest.command("jobs")
@click.option("--status", default=None, help="Filter by status (queued/processing/completed/failed)")
@compact_option
def ingest_jobs(status: str | None, compact: bool):
    """List recent ingestion jobs."""
    jobs = _list_jobs(status_filter=status)
    _echo_json(jobs, compact)


@ingest.command("job-status")
@click.argument("job_id")
@compact_option
def ingest_job_status(job_id: str, compact: bool):
    """Show status and per-file progress for a job."""
    result = _get_job_status(job_id)
    if result is None:
        raise click.ClickException(f"Job '{job_id}' not found")
    _echo_json(result, compact)


@ingest.command("job-results")
@click.argument("job_id")
@compact_option
def ingest_job_results(job_id: str, compact: bool):
    """Show detailed per-file results for a completed job."""
    result = _get_job_results(job_id)
    if result is None:
        raise click.ClickException(f"Job '{job_id}' not found")
    _echo_json(result, compact)


@ingest.command("retry-job")
@click.argument("job_id")
@aliased_option("--includeSkipped", "--include-skipped", param="include_skipped", is_flag=True, help="Also re-queue files that were skipped as duplicates")
@compact_option
@unbuilt_dry_run_option
def ingest_retry_job(job_id: str, include_skipped: bool, compact: bool):
    """Re-queue failed files in a job for reprocessing.

    Removes failed files from the document registry and resets the job to queued
    so the worker picks it up again. Use --includeSkipped to also force
    re-processing of files that were skipped as duplicates.

    A stalled job (`processing`, but its worker is gone) is re-queued as well,
    including the file its worker died on. A job a live worker is still
    running is refused.
    """
    try:
        result = _retry_job(job_id, include_skipped=include_skipped)
    except ValueError as e:
        raise click.ClickException(str(e))
    requeued = result["retried"] > 0 or result["stalled"]
    if requeued:
        _ensure_worker_running()
    if compact:
        _echo_json({**result, "requeued": requeued}, compact)
        return
    if not requeued:
        click.echo(f"No files to retry in job '{job_id}'")
    else:
        label = "stalled job re-queued" if result["stalled"] else "re-queued"
        click.echo(f"Job '{job_id}' {label} ({result['domain']}): {result['retried']} file(s) reset, {result['deregistered']} removed from registry")
        for f in result["files"]:
            click.echo(f"  {f}")
        click.echo("Worker started.")


@ingest.command("jobs-active")
@compact_option
def ingest_jobs_active(compact: bool):
    """List queued/processing jobs with full per-file rows."""
    _echo_json(_fetch_active_jobs(), compact)


@ingest.command("jobs-completed")
@click.option("--limit", default=100, help="Max jobs to return")
@compact_option
def ingest_jobs_completed(limit: int, compact: bool):
    """List completed/failed jobs with a per-file summary."""
    _echo_json(_fetch_completed_jobs(limit=limit), compact)


@ingest.command("job-chunks")
@click.argument("job_id")
@click.argument("document")
@compact_option
def ingest_job_chunks(job_id: str, document: str, compact: bool):
    """Show per-chunk extraction status (entities/properties/relationships) for one document in a job."""
    job = _get_job_status(job_id)
    if job is None:
        raise click.ClickException(f"Job '{job_id}' not found")
    # Not job["domain"]: a manifest-driven batch resolves each file's domain
    # individually (docs/vault.md), so the job's own stored domain is only
    # ever a fallback and rarely names the domain THIS document landed under.
    sha = _job_file_sha256(job_id, document)
    if sha is None:
        file_result = _registry_file_result(document, None)
        if file_result is None:
            raise click.ClickException(f"Document '{document}' not found in registry")
        sha = file_result["sha256"]
    # job["domain"] is a best-effort guess for per-chunk counts only (a miss
    # just means no counts, see _chunk_counts) -- not the lookup above, which
    # must not filter on it (see the comment there).
    _echo_json(_fetch_chunks(sha, domain=job["domain"], doc_stem=Path(document).stem), compact)


@ingest.command("embed-entities")
@click.option("--domain", required=True, help="Domain to backfill")
@compact_option
@unbuilt_dry_run_option
def ingest_embed_entities(domain: str, compact: bool) -> None:
    """Backfill vector embeddings for entities missing one (powers query entity-resolve)."""
    _echo_json(embed_entities_backfill(domain), compact)


@ingest.command("embed-passages")
@click.option("--domain", default=None, help="Only this domain (exact name)")
@compact_option
@unbuilt_dry_run_option
def ingest_embed_passages(domain: str | None, compact: bool) -> None:
    """Build missing or outdated passages and embed every passage, summary and chat whose vector is missing or stale.

    Committed KG staging carries no vectors (docs/vault.md, "Embeddings"); a fresh
    clone, a passage-size change or an embedding-model/prefix change all roll out
    through this sweep. Resumable: interrupt it and re-run.
    """
    _setup_logger()
    from artmind.graph_query import neo4j_session
    with neo4j_session() as session:
        result = reconcile_passages(session, domain=domain)
    _echo_json(result, compact)


@ingest.command("summarise")
@click.option("--domain", default=None, help="Only this domain (exact name); default every staged domain")
@click.option("--match", default=None, help="Only staging folders whose name matches this glob")
@dry_run_option("Report documents and LLM calls; write nothing")
@click.option("--maxWorkers", "max_workers", type=int, default=None, help="Concurrent summary calls per document")
@compact_option
def ingest_summarise(domain: str | None, match: str | None, dry_run: bool, max_workers: int | None,
                     compact: bool) -> None:
    """Build missing or outdated chunk and document summaries for staged documents, then commit them.

    Every chunk's text goes to the configured LLM provider once (cached by text, prompt
    version and model). `--dryRun` first: it prints the call count. Resumable.
    """
    _setup_logger()
    from artmind.ingest import summarise_staged

    _echo_json(summarise_staged(domain=domain, match=match, dry_run=dry_run, max_workers=max_workers), compact)


@ingest.command("preprocess")
@click.option("--domain", "domain", multiple=True,
              help="Only documents of this domain and its children (repeatable; comma-splittable). Default: all.")
@click.option("--match", "match", multiple=True,
              help="Only sources whose recorded vault path matches this glob (repeatable).")
@click.option("--stageOnly", "stage_only", is_flag=True, help="Stage the re-extraction; write nothing to the graph")
@dry_run_option("List the documents, recipes and an upper-bound LLM call count; prepare, write and call nothing")
@compact_option
def ingest_preprocess(domain: tuple, match: tuple, stage_only: bool, dry_run: bool, compact: bool) -> None:
    """Prepare converted documents again from their raw text (spec 2026-12-05 §8.2).

    Runs each document's bound preprocess recipe, with the current name corrections, over the
    raw converter output kept as `<key>_chunks/raw.md` (or, for a document never preprocessed, its
    stored text), with no conversion. A body that changes is stored and extracted again, and its
    version bumps. A document whose domain binds no recipe, or whose raw text is gone, is
    reported under `skipped`. The text goes to the configured provider (`--dryRun` first).
    Refuses while the ingest worker runs.
    """
    _require_ingest_extra()
    _setup_logger()
    from artmind.preprocess.model import RecipeError
    from artmind.preprocess.reprepare import reprepare

    try:
        payload = reprepare(_parse_domains(domain) or None, match, stage_only=stage_only, dry_run=dry_run)
    except (RecipeError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(payload, compact)


@ingest.command("extract-kg")
@click.argument("document_name")
@click.option("--domain", required=True, help="Domain the document belongs to")
@click.option("--maxWorkers", "max_workers", type=int, default=None,
              help="Chunk-level concurrency (default: 4 for openrouter, 1 for ollama; "
                   "or ARTMIND_INGEST_MAX_WORKERS)")
@compact_option
def ingest_extract_kg(document_name: str, domain: str, max_workers: int | None, compact: bool) -> None:
    """Re-run or resume KG extraction for a document (skips already-ok chunks).

    DOCUMENT_NAME is the registered filename (e.g. myfile.pdf).
    Extraction results are merged into doc-level JSON files ready for write_to_graph.
    """
    _require_ingest_extra()
    _setup_logger()
    env = load_env()
    text_model = resolve_llm_model(env)
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")

    file_result = _registry_file_result(document_name, domain)
    if file_result is None:
        raise click.ClickException(_registry_miss_message(document_name, domain))
    if file_result["chunk_count"] == 0:
        raise click.ClickException(
            f"No chunks found at {file_result['chunks_dir']} — "
            "run 'ingest sync' first to split and register the document"
        )

    _narrator_gate({domain}, dry_run=False)
    logger.info("extract_kg: {} (domain={}) — {} chunk(s)", document_name, domain, file_result["chunk_count"])
    doc_kg_dir = extract_kg(file_result, domain, text_model, embed_model, max_workers=max_workers)
    if doc_kg_dir:
        logger.info("extract_kg complete — merged JSON in {}", doc_kg_dir)
        _echo_json({"document": document_name, "domain": domain, "chunks": file_result["chunk_count"],
                    "staging_dir": str(doc_kg_dir),
                    "next": f"artmind ingest write-to-graph {document_name} --domain {domain}"}, compact)
    else:
        raise click.ClickException(file_result.get("kg_error") or "extract_kg failed — check logs for details")


@ingest.command("classify-reingest")
@click.argument("markdown_path", type=click.Path(exists=True))
@click.option("--domain", required=True, help="Target domain for this re-ingest")
@click.option("--logicalId", "logical_id", required=True, help="Logical id of the prior document (from `docs list`)")
@click.option("--priorDomain", "prior_domain", default=None, help="Prior domain if different from --domain (forces 'domain' tier)")
@click.option(
    "--reextract", is_flag=True,
    help="Classify as `ingest sync|async --reextract` would: an unchanged body is `content`, not `metadata_only`.",
)
@compact_option
def ingest_classify_reingest(
    markdown_path: str,
    domain: str,
    logical_id: str,
    prior_domain: str | None,
    reextract: bool,
    compact: bool,
) -> None:
    """Classify a hypothetical re-ingest without touching the graph (A4, ADR 0006 (f)).

    Reports one of four tiers:
    - metadata_only: body is byte-identical to the prior version; a re-ingest
      would take the fast path (Cypher SET, no LLM extraction, no supersede).
    - content: body differs; a re-ingest would run the full pipeline (A1d).
    - domain: --priorDomain differs from --domain; forces re-extraction.
    - initial: no prior document with this logical id.

    With --reextract, an unchanged body reports `content` instead of
    `metadata_only`: `ingest sync|async --reextract` would run extraction.
    """
    from artmind.delta import classify_reingest
    result = classify_reingest(
        Path(markdown_path),
        domain=domain,
        logical_id=logical_id,
        prior_domain=prior_domain,
        reextract=reextract,
    )
    _echo_json(
        {
            "tier": result.tier,
            "doc_id": result.doc_id,
            "version": result.version,
            "reason": result.reason,
            "metadata": result.metadata,
        },
        compact,
    )


def _run_passage_sweep() -> None:
    """Run the post-write passage sweep (build missing passages, embed stale vectors).

    Committed KG staging carries no vectors by design (docs/vault.md,
    "Embeddings"), so a fresh restore always needs this once. Prints a
    heads-up first — a fresh clone can be minutes of local work, and silence
    looks like a hang — but only when there's actual work to do.
    """
    from artmind.graph_query import neo4j_session

    with neo4j_session() as session:
        remaining = count_passage_gaps(session)
        if remaining:
            click.echo(
                f"\nEmbedding {remaining:,} passage(s) — committed KG staging carries no vectors "
                "by design (docs/vault.md). Local model, no API cost.\n"
            )
        result = reconcile_passages(session)
    logger.info(
        "Embed sweep after write-to-graph: {} embedded, {} still missing a vector",
        result["embedded"], result["remaining"],
    )


@ingest.command("retime")
@click.option("--domain", required=True, help="Domain whose staged documents to re-date")
@dry_run_option("Report what would change; write nothing")
@click.option("--redoProperties", "redo_properties", is_flag=True,
              help="Also re-ask the date properties of every class with a temporal: property, with the "
                   "document's date in the prompt (LLM: one call per staged chunk holding such a class; "
                   "entity names are kept, other keys and classes untouched). Runs on backfill-properties.")
@click.option("--limit", type=int, default=None, help="Only the first N documents (try a few first)")
@click.option("--document", "documents", multiple=True,
              help="Only this document (e.g. 2026-01-07.md); repeatable, comma-separated")
@compact_option
def ingest_retime(
    domain: str, dry_run: bool, redo_properties: bool, limit: int | None, documents: tuple, compact: bool,
) -> None:
    """Re-derive the valid time of a domain's already-staged documents.

    \b
    A document's date is resolved once, at extraction, and frozen into its
    staging folder -- so a schema change that would date it differently (a new
    temporal.document_patterns entry, say) reaches nothing already ingested.
    This recomputes document.json's _valid_from/_valid_time_source and every
    observation's _valid_from/_doc_valid_from from the current schema, with no
    LLM call, commits the changed folders and rebuilds the projection once.
    It also drops property keys the observation's class does not declare;
    their values are kept under logs/retime-dropped/.

    \b
    --redoProperties additionally re-asks, from the staged chunk text, the
    temporal: properties (such as date_or_time) of every class that declares
    one, so they resolve against the document's date (temporal.relative_anchor).
    It is `ingest backfill-properties` over those classes in one pass: each
    changed observations.json is kept under logs/backfill-stash/, and a key the
    model does not answer keeps its value. Try it with --limit first.
    """
    _setup_logger()
    from artmind.retime import retime_domain

    env = load_env()
    if redo_properties and not dry_run:
        _require_ingest_extra()
    try:
        report = retime_domain(
            domain,
            dry_run=dry_run,
            redo_properties=redo_properties,
            limit=limit,
            documents=[d.strip() for v in documents for d in v.split(",") if d.strip()] or None,
            text_model=resolve_llm_model(env),
            embed_model=env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest"),
        )
    except (FileNotFoundError, ValueError) as e:
        raise click.ClickException(str(e))
    hint = ""
    if report.get("redo_commit_failed") and report.get("redo_run_id"):
        # The redo's documents are recoverable through its backfill run; a re-run of retime is not
        # (staging already holds the new values, so retime sees nothing to change).
        report["next"] = f"artmind ingest backfill-properties --retryCommit {report['redo_run_id']}"
        hint = f"; run `{report['next']}`"
    _echo_json(report, compact)
    if report["commit_failed"]:
        raise click.ClickException(
            f"{len(report['commit_failed'])} document(s) failed to commit -- see the log{hint}")


@ingest.command("backfill-properties")
@click.option("--domain", default=None, help="Domain whose staged documents to fill")
@click.option("--entityClass", "entity_class", default=None, help="Class whose observations get the properties")
@click.option("--property", "properties", multiple=True,
              help="Declared property to fill; repeatable, comma-separated")
@click.option("--match", default=None, help="Only staging folders whose name matches this glob, e.g. `2026-01-*`")
@click.option("--undo", "undo", default=None, metavar="RUN_ID",
              help="Restore what run RUN_ID wrote (observations.json and chunk-cache files), commit, rebuild")
@click.option("--retryCommit", "retry_commit", default=None, metavar="RUN_ID",
              help="Commit the documents run RUN_ID wrote but failed to commit, then rebuild")
@dry_run_option("Report documents, chunks and LLM calls; ask nothing, write nothing", legacy=False)
@compact_option
def ingest_backfill_properties(domain, entity_class, properties, match, undo, retry_commit, dry_run, compact) -> None:
    """Fill a class's newly declared properties from the stored chunks.

    \b
    LLM: one call per chunk with an observation of the class; each such chunk's text is sent to the
    configured provider once (cached; a re-run resumes). Entities, names, relationships and summaries
    are not re-run. Only the named keys of observations that get a value change (their valid time is
    re-derived); a document where nothing is filled is not written. Changed documents are committed
    and the projection is rebuilt once. Each run keeps its pre-run files under
    logs/backfill-stash/RUN_ID/: --undo RUN_ID puts them back, --retryCommit RUN_ID commits what a
    failed commit left staged. Refuses while the ingest worker is running.
    """
    _setup_logger()
    from artmind import backfill

    if undo and retry_commit:
        raise click.UsageError("--undo and --retryCommit are separate runs; give one")
    try:
        if undo or retry_commit:
            if domain or entity_class or properties or match:
                raise click.UsageError("--undo/--retryCommit take only a RUN_ID (and --dryRun)")
            report = (backfill.undo_run(undo, dry_run=dry_run) if undo
                      else backfill.retry_commits(retry_commit, dry_run=dry_run))
        else:
            if not (domain and entity_class):
                raise click.UsageError("--domain and --entityClass are required (or --undo / --retryCommit RUN_ID)")
            props = [p.strip() for v in properties for p in v.split(",") if p.strip()]
            if not props:
                raise click.UsageError("name at least one --property")
            env = load_env()
            report = backfill.backfill_domain(domain, targets={entity_class: props},
                                              model=resolve_llm_model(env), match=match, dry_run=dry_run)
            if report["failed_chunks"]:
                report["next"] = shlex.join(["artmind", "ingest", "backfill-properties", "--domain", domain,
                                             "--entityClass", entity_class, "--property", ",".join(props),
                                             *(["--match", match] if match else [])])
    except (FileNotFoundError, ValueError) as e:
        raise click.ClickException(str(e))
    run_id = report.get("run_id")
    if report["commit_failed"] and run_id:
        report["next"] = f"artmind ingest backfill-properties --retryCommit {run_id}"
    _echo_json(report, compact)
    if report["commit_failed"]:
        hint = f"; run `artmind ingest backfill-properties --retryCommit {run_id}`" if run_id else ""
        raise click.ClickException(f"{len(report['commit_failed'])} document(s) failed to commit -- see the log{hint}")


@ingest.command("write-to-graph")
@click.argument("document_name", required=False, default=None)
@click.option("--domain", default=None, help="Domain the document belongs to (required for single-document mode)")
@click.option("--folder", type=click.Path(exists=True), default=None, help="Path to folder whose sub-folders are document KG directories")
@click.option("--noEmbed", "no_embed", is_flag=True,
              help="Skip the chunk-embedding sweep. Chunks written without a vector are "
                   "invisible to semantic search until `ingest embed-passages` runs.")
@compact_option
@unbuilt_dry_run_option
def ingest_write_to_graph(document_name: str | None, domain: str | None, folder: str | None, no_embed: bool,
                          compact: bool) -> None:
    """Write already-extracted KG JSON to Neo4j (re-run after fixing Neo4j issues).

    \b
    Two modes:
      Single document:  artmind ingest write-to-graph DOCUMENT_NAME --domain DOMAIN
      Batch from folder: artmind ingest write-to-graph --folder PATH [--domain DOMAIN]

    In single-document mode DOCUMENT_NAME is the registered filename (e.g. myfile.pdf).
    In folder mode each immediate sub-folder of PATH that contains a document.json is
    written to Neo4j. If --domain is omitted in folder mode, the domain is inferred
    from the parent directory name (i.e. PATH is expected to be data/kg/<domain>).

    Runs the chunk-embedding sweep afterwards by default; pass --noEmbed to skip it
    and run `ingest embed-passages` separately later.
    """
    _setup_logger()
    from artmind.atomic_dir import is_scratch
    from paths import KG_DIR

    if folder and document_name:
        raise click.ClickException("Provide either DOCUMENT_NAME or --folder, not both")
    if not folder and not document_name:
        raise click.ClickException("Provide DOCUMENT_NAME or --folder")

    # ── single-document mode ──────────────────────────────────────────────
    if document_name:
        if not domain:
            raise click.ClickException("--domain is required when specifying a single document")
        file_result = _registry_file_result(document_name, domain)
        if file_result is None:
            raise click.ClickException(_registry_miss_message(document_name, domain))

        registered_path = Path(file_result["registered_path"])
        doc_kg_dir = _document_staging_dir(domain, registered_path, file_result.get("artmind_id") or "")
        if not (doc_kg_dir / "document.json").exists():
            raise click.ClickException(
                f"Merged KG JSON not found in {doc_kg_dir} — run 'ingest extract_kg' first"
            )

        logger.info("write_to_graph: {} (domain={}) from {}", document_name, domain, doc_kg_dir)
        ok = commit_to_graph(doc_kg_dir, domain)
        if ok:
            logger.info("write_to_graph complete")
        else:
            raise click.ClickException("write_to_graph failed — check logs for Neo4j errors")
        if not no_embed:
            _run_passage_sweep()
        _echo_json({"mode": "document", "domain": domain, "document": document_name, "written": 1, "failed": 0,
                    "embedded": not no_embed}, compact)
        return

    # ── folder (batch) mode ───────────────────────────────────────────────
    folder_path = Path(folder)
    if not folder_path.is_dir():
        raise click.ClickException(f"{folder} is not a directory")

    resolved_domain = domain or folder_path.name
    doc_dirs = sorted(
        d for d in folder_path.iterdir()
        if d.is_dir() and not is_scratch(d) and (d / "document.json").exists()
    )
    if not doc_dirs:
        # Fall back to recursive search. A `.artmind-tmp`/`.artmind-old`
        # atomic-write scratch sibling (artmind/atomic_dir.py) can appear
        # anywhere in the relative path, not just as the doc dir itself.
        doc_dirs = sorted(
            p.parent for p in folder_path.rglob("document.json")
            if not any(is_scratch(Path(part)) for part in p.parent.relative_to(folder_path).parts)
        )
        if not doc_dirs:
            raise click.ClickException(f"No document sub-folders with document.json found in {folder_path}")

        click.echo(f"\nNo document.json found in immediate sub-folders. Found {len(doc_dirs)} document(s) recursively:\n", err=True)
        for d in doc_dirs:
            click.echo(f"  {d.relative_to(folder_path)}", err=True)
        click.echo(err=True)
        if not click.confirm(f"Write all {len(doc_dirs)} document(s) to graph (domain={resolved_domain})?", err=True):
            raise click.Abort()

    logger.info(
        "write_to_graph (batch): {} document(s) in {} (domain={})",
        len(doc_dirs), folder_path, resolved_domain,
    )

    ok_count, fail_count = 0, 0
    failed_names: list[str] = []
    for doc_kg_dir in doc_dirs:
        logger.info("  writing {} …", doc_kg_dir.name)
        try:
            if commit_to_graph(doc_kg_dir, resolved_domain):
                ok_count += 1
            else:
                fail_count += 1
                failed_names.append(doc_kg_dir.name)
                logger.error("  FAILED: {}", doc_kg_dir.name)
        except Exception as e:
            fail_count += 1
            failed_names.append(doc_kg_dir.name)
            logger.error("  FAILED: {} — {}", doc_kg_dir.name, e)

    logger.info(
        "write_to_graph batch complete: {}/{} succeeded, {} failed",
        ok_count, len(doc_dirs), fail_count,
    )
    if not no_embed and ok_count:
        _run_passage_sweep()
    _echo_json({"mode": "folder", "domain": resolved_domain, "documents": len(doc_dirs), "written": ok_count,
                "failed": fail_count, "failed_documents": failed_names, "embedded": bool(not no_embed and ok_count)},
               compact)
    if fail_count:
        raise click.ClickException(f"{fail_count} document(s) failed — check logs for details")


@ingest.command("table2graph")
@click.argument("tables", nargs=-1, required=False)
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@click.option(
    "--mapping", "mapping_path", default=None, type=click.Path(exists=True, dir_okay=False),
    help="Table mapping YAML to use for every TABLE. Default: the one mapping under"
    " domains/table_mappings/ whose `table:` pattern matches each table.",
)
@click.option("--asOf", "as_of", default=None, help="Temporal (SCD-2) tables only: project just the row versions in force on this ISO date. Default: every version.")
@dry_run_option("Validate the mapping and report what would be built; write nothing.")
@click.option("--noEmbed", "no_embed", is_flag=True, help="Skip the post-commit entity/chunk embedding sweeps (run `ingest embed-entities` / `embed-passages` later).")
@click.option(
    "--pending", "pending", is_flag=True,
    help="Instead of projecting: list every registered table a mapping matches whose projection is"
    " missing, older than the table's last refresh, or older than the mapping's last change, as"
    " [{table, domain, mapping, reason}]. Read-only. Takes no TABLE; --domain scopes it.",
)
@compact_option
def ingest_table2graph(
    tables: tuple[str, ...],
    domain: tuple[str, ...],
    mapping_path: str | None,
    as_of: str | None,
    dry_run: bool,
    no_embed: bool,
    pending: bool,
    compact: bool,
) -> None:
    """Build graph entities and relationships from structured TABLE(s) — no LLM.

    Each row is projected through a declarative table mapping (see the
    artmind-create-schema skill): which schema classes a row yields, how their
    names and properties derive from columns, and which relationships connect
    them. The table becomes a Document and each contributing row a DocChunk,
    so provenance and re-runs behave exactly like a document ingest: running
    it again replaces what the previous run wrote. Use --dryRun first.

    --pending lists the tables waiting for a projection instead (`reason`:
    `missing`, `table_refreshed`, `mapping_changed`, or `ambiguous` when two
    mappings match). It compares the registry and the mapping with this
    machine's staged projection (kg/<domain>/table__<table>/document.json).
    """
    _setup_logger()
    from artmind import table2graph
    from artmind.temporal import load_schema

    if pending:
        if tables or mapping_path or as_of or dry_run:
            raise click.ClickException("--pending takes no TABLE, --mapping, --asOf or --dryRun")
        try:
            rows = structured_registry.list_tables(_parse_domains(domain) if domain else None)
            _echo_json(table2graph.pending_projections(rows), compact)
        except table2graph.MappingError as e:
            raise click.ClickException(str(e))
        return
    if not tables:
        raise click.ClickException("Give one or more TABLEs to project, or --pending to list the tables waiting")

    explicit = None
    if mapping_path:
        try:
            explicit = table2graph.load_mapping(Path(mapping_path))
        except table2graph.MappingError as e:
            raise click.ClickException(str(e))
    if as_of:
        if re.fullmatch(r"\d{4}(-\d{2})?", as_of.strip()):
            raise click.ClickException("--asOf needs a full ISO date (YYYY-MM-DD) or 'today'")
        try:
            as_of = graph_query.resolve_as_of(as_of)
        except ValueError as e:
            raise click.ClickException(str(e))
        if len(as_of) != 10:
            raise click.ClickException("--asOf needs a full ISO date (YYYY-MM-DD) or 'today'")

    reports = []
    rows = []
    for table_name in tables:
        row = _resolve_table_row(table_name, domain, allow_mapping_stem=True)
        try:
            if explicit is not None:
                mapping = explicit
            else:
                found = table2graph.find_mappings(row["table_name"], row["domain"])
                if not found:
                    raise click.ClickException(
                        f"no table mapping matches '{row['table_name']}' (domain {row['domain']}) —"
                        " add one under domains/table_mappings/ or pass --mapping"
                    )
                if len(found) > 1:
                    raise click.ClickException(
                        f"{len(found)} table mappings match '{row['table_name']}': "
                        + ", ".join(str(m.path) for m in found) + " — narrow their `table:` patterns"
                    )
                mapping = found[0]
            schema = load_schema(row["domain"])
            if not schema:
                raise click.ClickException(f"no schema for domain '{row['domain']}'")
            report = table2graph.table_to_graph(
                row, mapping, schema=schema, as_of=as_of, dry_run=dry_run, embed=not no_embed,
            )
        except table2graph.MappingError as e:
            raise click.ClickException(str(e))
        reports.append(report)
        rows.append(row)
    _echo_json(
        with_effect({"command": "ingest table2graph", "tables": reports},
                    table2graph.effect_for(rows, reports), dry_run=dry_run),
        compact,
    )


@ingest.command("pull-kg")
@click.option("--repo", required=True, help="Git-cloneable URL (SSH or HTTPS) of the external repository")
@aliased_option("--repoPath", "--repo-path", param="repo_path", required=True, help="Path within the repo to the folder containing document sub-folders")
@click.option("--domain", required=True, help="Target domain name")
@compact_option
@unbuilt_dry_run_option
def ingest_pull_kg(repo: str, repo_path: str, domain: str, compact: bool) -> None:
    """Pull KG JSON from an external GitHub repo into the local KG directory.

    \b
    Uses sparse git checkout to fetch only the specified sub-path.
    Each immediate sub-folder containing a document.json is copied into data/kg/<domain>/.
    Aborts if any sub-folder already exists locally (resolve conflicts manually first).

    Example:
      artmind ingest pull-kg \\
        --repo git@github.com:acme/kg-store.git \\
        --repoPath data/kg/sales_collateral \\
        --domain sales_collateral
    """
    _setup_logger()
    try:
        result = pull_kg_fn(repo, repo_path, domain)
    except RuntimeError as e:
        raise click.ClickException(str(e))
    logger.info(
        "pull-kg complete: {} document(s) pulled into domain '{}'",
        result["pulled_count"], result["domain"],
    )
    _echo_json(result if isinstance(result, dict) else {"result": result}, compact)


@ingest.command("refine-graph")
@click.option("--domain", default=None, help="Restrict to entities in this domain (default: all domains)")
@click.option(
    "--filter",
    "name_filter",
    default=None,
    help="Filter entities by name (comma-separated for multiple). Default: all entities in domain",
)
@click.option(
    "--model",
    default=None,
    help="LLM model for merge decisions (default: ARTMIND_KG_LLM_MODEL env var)",
)
@click.option(
    "--threshold",
    type=float,
    default=0.7,
    show_default=True,
    help="String similarity threshold for clustering (0–1)",
)
@dry_run_option("Compute and write proposals only; do NOT apply merges to Neo4j")
@click.option(
    "--output",
    "output_file",
    default=None,
    type=click.Path(),
    help="Write proposals JSON to this file (default: data/refine/proposed_merges.json)",
)
@aliased_option(
    "--fromFile", "--from-file",
    param="from_file",
    default=None,
    type=click.Path(exists=True),
    help="Skip computation — load proposals from a previous dry-run JSON file and apply them",
)
@aliased_option(
    "--allowCrossDomainMerge", "--allow-cross-domain-merge",
    param="allow_cross_domain_merge",
    is_flag=True,
    default=False,
    help=(
        "Allow merging same-named entities across domains (default: skip and report them). "
        "Only applies when computing proposals via clustering; has no effect with --fromFile, "
        "which applies proposals already vetted at dry-run time."
    ),
)
@click.option(
    "--documentName", "document_name", default=None,
    help=(
        "Cluster only the names ONE document's chunks gave things (matched by name, path or id,"
        " as `query document-history` does) -- for a single amendment that extraction split into"
        " one entity per chunk. Works with --dryRun; the report counts the merges that join names"
        " one document asserted both of."
    ),
)
@compact_option
def ingest_refine_graph(
    domain: str | None,
    name_filter: str | None,
    model: str | None,
    threshold: float,
    dry_run: bool,
    output_file: str | None,
    from_file: str | None,
    allow_cross_domain_merge: bool,
    document_name: str | None,
    compact: bool,
) -> None:
    """Find similar entity names, propose same-as groups for a human to approve.

    Writes to the same review queue `sameas propose`/`ingest detect-conflicts`
    feed — nothing here mutates the graph directly; `sameas approve` is what
    actually merges.

    \b
    Workflow:
      1. Dry-run:  artmind ingest refine-graph --dryRun --output merges.json
      2. Review merges.json and edit if needed
      3. Propose:  artmind ingest refine-graph --fromFile merges.json
      4. Approve:  artmind sameas list / artmind sameas approve <id>
    """
    _setup_logger()
    env = load_env()
    resolved_model = resolve_llm_model(env, model)

    out_path: Path | None = None
    if from_file is None:
        if output_file:
            out_path = Path(output_file)
        else:
            REFINE_DIR.mkdir(parents=True, exist_ok=True)
            out_path = REFINE_DIR / "proposed_merges.json"
    elif output_file:
        out_path = Path(output_file)

    from_path = Path(from_file) if from_file else None

    report = refine_graph(
        domain=domain,
        name_filter=name_filter,
        model=resolved_model,
        similarity_threshold=threshold,
        dry_run=dry_run,
        output_file=out_path,
        from_file=from_path,
        allow_cross_domain_merge=allow_cross_domain_merge,
        document_name=document_name,
    )

    proposed = report.get("proposed_merges", {})
    stats = report.get("stats", {})

    if from_path or not dry_run:
        click.echo(
            f"Proposals written — proposed={stats.get('proposed',0)} "
            f"skipped={stats.get('skipped',0)} "
            f"skipped_cross_class={stats.get('skipped_cross_class',0)} "
            f"skipped_ambiguous={stats.get('skipped_ambiguous',0)}. "
            "Review with `artmind sameas list`, then `artmind sameas approve <id>`.",
            err=True,
        )
    else:
        within = report.get("within_document_merges")
        click.echo(
            f"Dry-run complete — {len(proposed)} merge(s) proposed"
            + (f", {within} within one document" if within is not None else ""),
            err=True,
        )
        if out_path:
            click.echo(f"Proposals written to: {out_path}", err=True)
            click.echo(f"To apply: artmind ingest refine-graph --fromFile {out_path}", err=True)

    skipped = report.get("skipped_cross_domain", {})
    if skipped:
        click.echo(
            f"Skipped {len(skipped)} cross-domain merge cluster(s) (use --allowCrossDomainMerge to merge): {skipped}",
            err=True,
        )
    _echo_json({
        "dry_run": bool(dry_run and not from_path),
        "proposed": len(proposed),
        "within_document_merges": report.get("within_document_merges"),
        "stats": stats,
        "skipped_cross_domain": skipped,
        "output_file": str(out_path) if out_path else None,
        "next": (f"artmind ingest refine-graph --fromFile {out_path}" if (dry_run and not from_path and out_path)
                 else "artmind sameas list" if (from_path or not dry_run) else None),
    }, compact)


@ingest.command("detect-conflicts")
@click.option("--domain", "domain", required=True, multiple=True, help="Target domain(s) (repeatable; 1=intra-domain, 2+=cross-domain)")
@click.option("--nameFilter", "name_filter", default=None, help="Restrict to entities whose name contains this")
@click.option("--simThreshold", "sim_threshold", type=float, default=0.75, show_default=True, help="Min cosine similarity for a candidate")
@click.option("--maxPairs", "max_pairs", type=int, default=200, show_default=True, help="Hard cap on candidate pairs (bounds LLM cost)")
@click.option("--maxChunksPerSide", "max_chunks", type=int, default=2, show_default=True, help="Evidence chunks per side")
@click.option("--model", default=None, help="Adjudication LLM model (default: env)")
@dry_run_option("Compute proposals + write --output; do NOT materialize")
@click.option("--output", "output_file", default=None, type=click.Path(), help="Write proposals JSON here")
@aliased_option("--fromFile", "--from-file", param="from_file", default=None, type=click.Path(exists=True), help="Materialize proposals from a prior dry-run file")
@compact_option
def ingest_detect_conflicts(
    domain: tuple,
    name_filter: str | None,
    sim_threshold: float,
    max_pairs: int,
    max_chunks: int,
    model: str | None,
    dry_run: bool,
    output_file: str | None,
    from_file: str | None,
    compact: bool,
) -> None:
    """Detect non-destructive conflicts between entities across domains.

    \b
    Precondition: run intra-domain `refine-graph` (no --allowCrossDomainMerge)
    on each target domain first, so pairing operates on deduplicated entities.
    Workflow:
      1. artmind ingest detect-conflicts --domain A --domain B --dryRun --output conflicts.json
      2. Review conflicts.json
      3. artmind ingest detect-conflicts --domain A --domain B --fromFile conflicts.json
    """
    _setup_logger()
    from artmind.conflicts import detect_conflicts
    env = load_env()
    resolved_model = resolve_llm_model(env, model)
    domains = _parse_domains(domain)
    report = detect_conflicts(
        domains=domains, name_filter=name_filter, sim_threshold=sim_threshold,
        max_pairs=max_pairs, max_chunks_per_side=max_chunks, model=resolved_model,
        dry_run=dry_run, output_file=Path(output_file) if output_file else None,
        from_file=Path(from_file) if from_file else None,
    )
    _echo_json(report, compact)


@ingest.command("resolve-conflict")
@click.argument("conflict_id")
@click.option("--status", type=click.Choice(["resolved", "dismissed"]), required=True, help="How this conflict was closed")
@click.option("--reason", default=None, help="Why — recorded on the Conflict node for audit")
@dry_run_option("Look the conflict up and report the `effect`; write no record and no status")
@compact_option
def ingest_resolve_conflict(conflict_id: str, status: str, reason: str | None, dry_run: bool, compact: bool) -> None:
    """Close a materialized conflict as resolved or dismissed.

    Detection never closes conflicts on its own — two authorities disagreeing is
    a human judgment call. Use `query graph conflicts --status all` to see closed
    ones afterwards.
    """
    _setup_logger()
    from artmind.conflicts import resolve_conflict
    try:
        result = resolve_conflict(conflict_id, status, reason=reason, dry_run=dry_run)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@ingest.command("unsupersede")
@click.option("--domain", "domain", multiple=True, help="Domain(s) of the documents (repeatable, comma-splittable; the two may sit in different domains)")
@click.option("--newer", "newer_name", default=None, help="Name of the document that was asserted newer")
@click.option("--older", "older_name", default=None, help="Name of the document that was asserted superseded")
@click.option("--id", "record_id", default=None, help="Supersession record id (from `ingest supersession-proposals list --applied`); undoes it whatever the documents' domains. Exclusive with --newer/--older")
@click.option("--scope", type=click.Choice(["document", "section", "clause"]), default="document", show_default=True)
@dry_run_option("Resolve both documents and report the effect; remove no record, edge or retirement")
@compact_option
def ingest_unsupersede(
    domain: tuple, newer_name: str | None, older_name: str | None, record_id: str | None, scope: str,
    dry_run: bool, compact: bool,
) -> None:
    """Remove a supersession assertion (the inverse of `ingest supersede`).

    Deletes the SUPERSEDES edge and its vault file
    (.artmind/data/curation/supersessions/), recomputes the older document's
    _valid_to / superseded_by from the edges that remain, and restores the older
    document when no other supersession points at it. Use it to correct an edge
    written the wrong way round, then assert the right one with `ingest supersede`.
    Name the documents with `--domain D[,D2] --newer N --older O`, or pass the
    record's `--id` (documents in different domains need no `--domain`).
    """
    _setup_logger()
    from artmind import curation_records, supersession_records
    from artmind.graph_query import neo4j_session
    from artmind.temporal import unapply_supersession, unsupersede_effect

    if record_id:
        if newer_name or older_name or domain:
            raise click.UsageError("--id cannot be combined with --domain, --newer or --older.")
        try:
            record = curation_records.read_record(supersession_records.NAME, record_id)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        if record is None or not record.get("newer_doc_id") or not record.get("older_doc_id"):
            # No record file (an edge written before records, or another machine's): the graph edge names both.
            with neo4j_session() as session:
                edge = session.run(
                    "MATCH (n)-[s:SUPERSEDES {record_id: $id}]->(o) WHERE (n:Document OR n:DocumentHistory) "
                    "RETURN n.id AS newer, o.id AS older, s.scope AS scope LIMIT 1", id=record_id,
                ).single()
            if not edge:
                raise click.ClickException(f"No supersession record or edge {record_id!r}.")
            record = {"newer_doc_id": edge["newer"], "older_doc_id": edge["older"], "scope": edge.get("scope")}
        newer_id, older_id = record["newer_doc_id"], record["older_doc_id"]
        scope = record.get("scope") or scope
    else:
        if not (newer_name and older_name and domain):
            raise click.UsageError("Pass --domain with --newer and --older, or --id RECORD_ID.")
        domains = _parse_domains(domain)
        with neo4j_session() as session:
            rows = session.run(
                "MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d._domain IN $domains AND d.name IN [$n,$o] "
                "RETURN d.name AS name, d.id AS id, d._domain AS domain",
                domains=domains, n=newer_name, o=older_name,
            ).data()
        by_name: dict[str, list[dict]] = {}
        for r in rows:
            by_name.setdefault(r["name"], []).append(r)
        missing = [n for n in (newer_name, older_name) if n not in by_name]
        if missing:
            raise click.ClickException(
                f"Could not resolve document(s) {missing} in domain(s) {', '.join(domains)} (found: {list(by_name)})"
            )
        ambiguous = {n: [(r["id"], r.get("domain")) for r in docs] for n, docs in by_name.items() if len(docs) > 1}
        if ambiguous:
            raise click.ClickException(
                f"Ambiguous document name(s) in domain(s) {', '.join(domains)} -- multiple Document nodes share the same "
                f"name (id, domain): {ambiguous}. Narrow --domain or pass --id."
            )
        newer_id, older_id = by_name[newer_name][0]["id"], by_name[older_name][0]["id"]
    effect = unsupersede_effect(newer_id, older_id, scope)
    if dry_run:
        result = {"newer": newer_id, "older": older_id, "scope": scope, "effect": effect, "dry_run": True}
    else:
        result = {**unapply_supersession(newer_id, older_id, scope), "effect": effect}
    _echo_json(result, compact)


@ingest.command("supersede")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s) of the documents (repeatable, comma-splittable; the two may sit in different domains)")
@click.option("--newer", "newer_name", required=True, help="Newer document name")
@click.option("--older", "older_name", required=True, help="Superseded document name")
@click.option("--scope", type=click.Choice(["document", "section", "clause"]), default="document", show_default=True)
@click.option("--effective", default=None, help="ISO date the supersession takes effect")
@dry_run_option("Resolve both documents and report the effect; write no record, edge or retirement")
@compact_option
def ingest_supersede(
    domain: tuple, newer_name: str, older_name: str, scope: str, effective: str | None, dry_run: bool, compact: bool,
) -> None:
    """Manually assert that one document supersedes another (sets SUPERSEDES + valid_to).

    The assertion is also a vault file (.artmind/data/curation/supersessions/),
    so `vault sync` applies it on every other machine; the older document is
    retired, which is its own vault file too.
    """
    if scope != "document":
        raise click.ClickException(
            f"--scope {scope} is not yet supported. Sub-document supersession needs "
            "section/clause units the graph does not model, and applying it today "
            "would retire the whole document while leaving its chunks live. "
            "Use --scope document."
        )
    _setup_logger()
    from artmind.temporal import apply_supersession
    from artmind.graph_query import neo4j_session
    domains = _parse_domains(domain)
    with neo4j_session() as session:
        rows = session.run(
            "MATCH (d:Document) WHERE d._domain IN $domains AND d.name IN [$n,$o] RETURN d.name AS name, d.id AS id",
            domains=domains, n=newer_name, o=older_name,
        ).data()
    by_name: dict[str, list[str]] = {}
    for r in rows:
        by_name.setdefault(r["name"], []).append(r["id"])
    missing = [n for n in (newer_name, older_name) if n not in by_name]
    if missing:
        raise click.ClickException(
            f"Could not resolve document(s) {missing} in domain(s) {", ".join(domains)} (found: {list(by_name)})"
        )
    ambiguous = {n: ids for n, ids in by_name.items() if len(ids) > 1}
    if ambiguous:
        raise click.ClickException(
            f"Ambiguous document name(s) in domain(s) {", ".join(domains)} — multiple Document nodes share "
            f"the same name (e.g. from re-ingesting an edited file): {ambiguous}. "
            "Resolve manually before superseding."
        )
    from artmind.temporal import supersession_effect

    newer_id, older_id = by_name[newer_name][0], by_name[older_name][0]
    effect = supersession_effect(newer_id, older_id, scope, effective)
    if dry_run:
        result = {"newer": newer_id, "older": older_id, "scope": scope, "effective": effective,
                  "effect": effect, "dry_run": True}
    else:
        result = {**apply_supersession(newer_id, older_id, scope, effective), "effect": effect}
    _echo_json(result, compact)


@ingest.group("supersession-proposals")
def ingest_supersession_proposals() -> None:
    """Review the supersessions the conflict adjudicator proposed.

    A `superseded` verdict from `ingest detect-conflicts` is never applied on its
    own (it would retire a document from search on a model's judgement): it is
    written here as a proposal. `accept` applies it, `reject` closes it.
    `list --applied` shows supersessions an earlier version applied by itself.
    """


@ingest_supersession_proposals.command("list")
@click.option("--domain", "domain", multiple=True, help="Only proposals touching these domains (repeatable, comma-splittable)")
@click.option("--status", type=click.Choice(["open", "accepted", "rejected", "all"]), default="open", show_default=True)
@click.option("--applied", is_flag=True, help="List supersessions the adjudicator applied by itself (detected_by adjudicator), each with its undo command")
@compact_option
def ingest_supersession_proposals_list(domain: tuple, status: str, applied: bool, compact: bool) -> None:
    """List supersession proposals (read-only)."""
    _setup_logger()
    from artmind import supersession_proposals

    from artmind.graph_query import normalize_domains

    domains = normalize_domains(list(domain)) if domain else []
    if applied:
        rows = supersession_proposals.list_applied(domains)
        nxt = rows[0]["undo"] if rows else None
        _echo_json({"applied": rows, "rows_total": len(rows), "truncated": False, "next": nxt}, compact)
        return
    rows = supersession_proposals.list_proposals(status, domains)
    nxt = (f"artmind ingest supersession-proposals accept {rows[0]['id']}" if rows and status == "open" else None)
    _echo_json({"proposals": rows, "rows_total": len(rows), "truncated": False, "next": nxt}, compact)


@ingest_supersession_proposals.command("accept")
@click.argument("proposal_id")
@click.option("--newer", "newer", default=None, help="Name of the document that replaces the other (required when the proposal's direction is undecided)")
@dry_run_option("Report the effect of the supersession; write no record, edge or retirement")
@compact_option
def ingest_supersession_proposals_accept(proposal_id: str, newer: str | None, dry_run: bool, compact: bool) -> None:
    """Apply a proposed supersession (as `ingest supersede` would) and mark it accepted."""
    _setup_logger()
    from artmind import supersession_proposals

    try:
        result = supersession_proposals.accept(proposal_id, newer, dry_run=dry_run)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@ingest_supersession_proposals.command("reject")
@click.argument("proposal_id")
@dry_run_option("Report the effect; write nothing")
@compact_option
def ingest_supersession_proposals_reject(proposal_id: str, dry_run: bool, compact: bool) -> None:
    """Reject a proposed supersession; nothing is superseded and it is not proposed again."""
    _setup_logger()
    from artmind import supersession_proposals

    try:
        result = supersession_proposals.reject(proposal_id, dry_run=dry_run)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@ingest.command("detect-supersession")
@click.option("--domain", required=True, help="Domain to scan for supersession declarations (notices, metadata rows, and — when the schema enables supersede_on_title_family — title-family version chains)")
@dry_run_option("Report matches without writing")
@compact_option
def ingest_detect_supersession(domain: str, dry_run: bool, compact: bool) -> None:
    """Scan documents for supersession declarations and apply SUPERSEDES edges.

    Recognizes prose "## Supersession Notice" sections, metadata-table
    "| Supersedes | [[doc]] |" rows, and — when the domain schema sets
    temporal.defaults.supersede_on_title_family — inferred version chains among
    same-title-family documents ordered by valid_from.
    """
    _setup_logger()
    from artmind.temporal import detect_supersession
    _echo_json(detect_supersession(domain, dry_run=dry_run), compact)


# ── artmind query ──────────────────────────────────────────────────────────────


@cli.group(cls=TracedDbGroup)
def db():
    """Manage and read the structured (SQL) store: bridge/list/schema/sql/timeline/grain/propose/mappings/review/catalogue/refresh/connect/backup/restore/export-text/restore-text.

    `db bridge` is the routing entry point — it answers whether a structured
    store exists for a domain, which tables are about which entity classes, and
    which columns' values are worth searching the graph for.

    Classification is propose → review → confirm: `db propose` (re-)runs the
    grain/bridge/mapping steps, `db review` lists whatever they proposed that
    a human hasn't ruled on yet, and `db grain --set` / `db mappings ...
    confirm` / `db bridge confirm` record those rulings.
    """
    pass


@db.group("metadata")
def db_metadata() -> None:
    """text2sql metadata for a domain (sql-browser's sidecar format, spec 2026-11-07):
    `domains/metadata/<domain>.meta.yaml`, user-authored and committed. Needs `sql-browser`."""


@db_metadata.command("init")
@click.option("--domain", "domain", required=True, help="Domain whose structured tables to describe")
@click.option("--llmDraft", "llm_draft", is_flag=True, help="Have the LLM draft table descriptions (sends table samples to the provider)")
@dry_run_option("Show the file and tables that would be scaffolded; write nothing, call nothing")
@compact_option
def db_metadata_init(domain, llm_draft, dry_run, compact):
    """Scaffold the domain's metadata file from its tables (refuses to overwrite one)."""
    from artmind import sql_browser
    from artmind.cli_conventions import Change, Effect, with_effect

    tables = structured_registry.list_tables(_parse_domains((domain,)))
    target = sql_browser.metadata_path(domain)
    result = {"domain": domain, "path": str(target), "tables": [t["table_name"] for t in tables],
              "exists": target.is_file()}
    effect = Effect(summary=f"Write {target.name} describing {len(tables)} table(s).",
                    changes=[Change("table_change", 1, [target.name])], llm_calls=len(tables) if llm_draft else 0,
                    reversible=True, undo=f"delete {target}", travels=True, records=[str(target)])
    if not dry_run:
        if target.is_file():
            raise click.ClickException(f"{target} exists; edit it, or delete it to scaffold again")
        try:
            result.update(sql_browser.metadata_command("init", domain, tables, load_env(), llm_draft=llm_draft,
                                                       model=resolve_llm_model(load_env())))
        except sql_browser.SqlBrowserError as exc:
            raise click.ClickException(str(exc)) from exc
    _echo_json(with_effect(result, effect, dry_run=dry_run), compact)


@db_metadata.command("describe")
@click.option("--domain", "domain", required=True)
@click.option("--table", "table", required=True, help="Registered table name")
@click.option("--column", "column", default=None, help="Describe this column; omit to describe the table")
@click.option("--text", "text", required=True, help="The description (empty removes it)")
@dry_run_option("Show the description that would change; write nothing")
@compact_option
def db_metadata_describe(domain, table, column, text, dry_run, compact):
    """Set one table's or column's description in the domain's metadata file (no LLM, no sql-browser)."""
    from artmind import table_metadata
    from artmind.cli_conventions import Change, Effect, with_effect

    _resolve_table_row(table, _parse_domains((domain,)))
    what = f"{table}.{column}" if column else table
    result = table_metadata.describe(domain, table, text, column, dry_run=True)
    effect = Effect(summary=f"Set the description of {what} in {Path(result['path']).name}." if result["changed"]
                    else f"The description of {what} is already that; nothing to write.",
                    changes=[Change("table_change", 1 if result["changed"] else 0, [what])],
                    reversible=True, undo=f"restore the previous text: {result['before']!r}" if result["before"]
                    else "describe it again with empty --text", travels=True, records=[result["path"]])
    if not dry_run:
        try:
            result = table_metadata.describe(domain, table, text, column)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
    _echo_json(with_effect({"domain": domain, **result}, effect, dry_run=dry_run), compact)


@db_metadata.command("validate")
@click.option("--domain", "domain", required=True)
@compact_option
def db_metadata_validate(domain, compact):
    """Check the domain's metadata file against its tables (read-only)."""
    from artmind import sql_browser

    tables = structured_registry.list_tables(_parse_domains((domain,)))
    try:
        result = sql_browser.metadata_command("validate", domain, tables, load_env())
    except sql_browser.SqlBrowserError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": domain, **result}, compact)


@db_metadata.command("regenerate")
@click.option("--domain", "domain", required=True)
@unbuilt_dry_run_option
@compact_option
def db_metadata_regenerate(domain, dry_run, compact):
    """Regenerate the structured blocks from the file's `prose:` (LLM call; edits the file in place)."""
    from artmind import sql_browser

    tables = structured_registry.list_tables(_parse_domains((domain,)))
    try:
        result = sql_browser.metadata_command("regenerate", domain, tables, load_env(),
                                              model=resolve_llm_model(load_env()))
    except sql_browser.SqlBrowserError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": domain, **result}, compact)


@db.command("list")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope (repeatable; comma-splittable). Omit for all.")
@compact_option
def db_list(domain, compact):
    """List registered structured tables, optionally domain-scoped."""
    domains = _parse_domains(domain) if domain else None
    _echo_json({"tables": structured_registry.list_tables(domains)}, compact)


@db.command("schema")
@click.argument("table", required=False)
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope (repeatable; comma-splittable). Omit for all.")
@compact_option
def db_schema(table, domain, compact):
    """Show columns/types (+ profiles/mappings once populated) — the context an LLM needs to write SQL."""
    domains = _parse_domains(domain) if domain else None
    tables = structured_registry.list_tables(domains)
    if table:
        tables = [t for t in tables if t["table_name"] == table]
        if not tables:
            raise click.ClickException(f"table '{table}' not found")
    result = []
    for t in tables:
        columns = structured_registry.get_columns(t["id"])
        mappings = structured_registry.list_mappings(t["id"])
        result.append({**t, "columns": columns, "mappings": mappings})
    _echo_json({"tables": result}, compact)


@db.command("sql")
@click.argument("sql")
@compact_option
def db_sql(sql, compact):
    """Run raw read-only SQL against the structured store — no LLM (the independent-query guarantee)."""
    try:
        text2sql.validate_read_only_sql(sql)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    ds = DuckDBDatasource()
    ds.ensure_views(structured_registry.list_tables())
    try:
        rows = ds.run_sql(sql)
    except Exception as exc:
        raise click.ClickException(f"SQL error: {exc}") from exc
    _echo_json({"query_type": "sql", "command": "db sql", "rows": rows}, compact)


@db.command("timeline")
@click.argument("table")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@click.option("--asOf", "as_of", default=None, help="Only rows in force by this date (_valid_from <= asOf; _valid_to is rarely set, so this is a floor, not a point-in-time snapshot). ISO date; omit for the currently-open rows.")
@compact_option
def db_timeline(table, domain, as_of, compact):
    """Point-in-time query over a temporal (SCD-2) table's captured history.

    Only applies to tables ingested with --refreshMode temporal (2.7) — a
    replace-mode table keeps no history to query. Omit --asOf for the rows
    currently open (not yet superseded by a later refresh).
    """
    row = _resolve_table_row(table, domain)
    if row["refresh_mode"] != "temporal":
        raise click.ClickException(
            f"table '{table}' has refresh_mode='{row['refresh_mode']}' — timeline queries only"
            " apply to refresh_mode='temporal' tables (see 'artmind ingest sync --refreshMode temporal')"
        )
    ds = DuckDBDatasource()
    ds.ensure_views(structured_registry.list_tables())
    view = view_name(row["domain"], row["table_name"])
    try:
        rows = ds.run_sql(asof_view_sql(view, as_of))
    except Exception as exc:
        raise click.ClickException(f"SQL error: {exc}") from exc
    _echo_json(
        {"table": table, "domain": row["domain"], "as_of": as_of, "rows": rows}, compact
    )


class _PeeledArgument(click.Argument):
    """An Argument whose value is consumed by the group, not by Click's parser.

    ``consume_value`` normally reads only from the parser's ``opts``, so an
    Argument excluded from the parser (see ``_TableFirstGroup.make_parser``)
    always looks absent — which forced it to be declared ``required=False``
    even though it is mandatory. That lie propagated: both ``--help`` and the
    admin-ui CLI guide rendered ``[TABLE]`` with "no required args", while
    omitting it actually errors.

    Reading the value the group already peeled into ``ctx.params`` lets the
    Argument be declared honestly as ``required=True``.
    """

    def consume_value(self, ctx: click.Context, opts):
        if self.name in ctx.params:
            return ctx.params[self.name], click.core.ParameterSource.COMMANDLINE
        return super().consume_value(ctx, opts)


class _TableFirstGroup(click.RichGroup):
    """Group whose first positional token is always TABLE.

    Click's MultiCommand disables interspersed-argument parsing (it has to, to
    know where a subcommand name begins), which means a Group's own
    ``@click.argument`` can't have trailing Options when no subcommand follows —
    any token after the argument gets misread as an attempted (nonexistent)
    subcommand, producing a confusing "Missing argument" error. Peeling TABLE off
    manually here, before Click's own parser runs, sidesteps that limitation and
    lets ``db mappings TABLE --acceptProposed`` / ``db mappings TABLE set ...``
    both parse correctly.

    The group still declares a real ``table`` Argument — see ``db_mappings``
    below — so ``--help``/usage rendering knows about it (``get_params`` picks
    it up). ``make_parser`` below excludes it from the actual token-consuming
    parser, since real parsing is handled entirely by ``parse_args``'s manual
    peel; leaving it in would let it re-swallow whatever token comes right
    after TABLE (e.g. a subcommand name). It is a ``_PeeledArgument`` so that
    exclusion doesn't force it to be mis-declared as optional.
    """

    def make_parser(self, ctx: click.Context):
        original_params = self.params
        self.params = [p for p in original_params if p.name != "table"]
        try:
            return super().make_parser(ctx)
        finally:
            self.params = original_params

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        # Only "--help" is wired anywhere in this CLI (no help_option_names
        # override), so that's the only alias recognized here too.
        if args and args[0] != "--help":
            if args[0].startswith("-"):
                raise click.UsageError("Missing argument 'TABLE'.", ctx=ctx)
            table, *rest = args
            ctx.params["table"] = table
            args = rest
        elif not args:
            raise click.UsageError("Missing argument 'TABLE'.", ctx=ctx)
        return super().parse_args(ctx, args)


def _resolve_table_row(table_name: str, domain: "tuple[str, ...]", *, allow_mapping_stem: bool = False) -> dict:
    """Resolve TABLE to a single registry row, mirroring db_schema's --domain handling.

    When `allow_mapping_stem=True` and no table is registered under exactly
    `table_name`, falls back to treating `table_name` as a mapping filename
    stem: loads `domains/table_mappings/<table_name>.yaml` and finds every
    registered table that mapping's `table:` patterns cover. Multiple dated
    variants in the same domain resolve to the latest by `ingested_at`.
    Cross-domain ambiguity still requires `--domain`.
    """
    domains = _parse_domains(domain) if domain else None
    matches = [t for t in structured_registry.list_tables(domains) if t["table_name"] == table_name]
    if not matches and allow_mapping_stem:
        from paths import TABLE_MAPPINGS_DIR
        from artmind import table2graph as _t2g
        stem_path = TABLE_MAPPINGS_DIR / f"{table_name}.yaml"
        if stem_path.exists():
            try:
                stem_mapping = _t2g.load_mapping(stem_path)
                all_tables = structured_registry.list_tables(domains)
                matches = [t for t in all_tables if stem_mapping.matches(t["table_name"], t.get("domain"))]
            except _t2g.MappingError:
                pass
    if not matches:
        raise click.ClickException(f"table '{table_name}' not found")
    if len(matches) > 1:
        unique_domains = {t["domain"] for t in matches}
        if len(unique_domains) > 1:
            raise click.ClickException(
                f"table '{table_name}' is ambiguous across domains {sorted(unique_domains)} — narrow with --domain"
            )
        # Same domain, multiple dated variants: pick the latest by ingested_at.
        matches = [sorted(matches, key=lambda t: t.get("ingested_at") or "", reverse=True)[0]]
    return matches[0]


def _resolve_table_id(table_name: str, domain: "tuple[str, ...]") -> int:
    """Resolve TABLE to a single table_id, mirroring db_schema's --domain handling."""
    return _resolve_table_row(table_name, domain)["id"]


def _reexport_table_meta(table_id: int) -> None:
    """After a registry-only curation change (grain, bridge columns,
    column->entityClass mappings, re-proposed classifications), rewrite that
    table's `.meta.json` so the change travels with Obsidian Git's next
    commit (spec 2026-09-26 §15 A10). Best-effort, exactly like an ingest's
    own export: the registry write already happened and must not fail."""
    from artmind.structured.pipeline import _export_text_best_effort

    row = structured_registry.get_table_by_id(table_id)
    if row is not None:
        _export_text_best_effort(row["domain"], [row["table_name"]], meta_only=True)


def _ctx_table_id(ctx: click.Context) -> int:
    """Resolve (once, then cache) the TABLE that ``_TableFirstGroup`` peeled off.

    Deliberately lazy. Click runs a group's callback *before* it parses the
    subcommand, so resolving in ``db_mappings`` itself meant a bad table
    short-circuited everything downstream — including
    ``db mappings SOME_TABLE clear --help``, which printed "table not found"
    rather than the help the user asked for. Resolving at point of use keeps
    ``--help`` free of database lookups while still failing loudly whenever a
    subcommand actually needs the table.

    ``ctx.obj`` is the parent group's dict (Click hands children the same
    object), so the cache is shared across the invocation.
    """
    if "table_id" not in ctx.obj:
        ctx.obj["table_id"] = _resolve_table_id(ctx.obj["table"], ctx.obj["domain"])
    return ctx.obj["table_id"]


@db.group("mappings", cls=_TableFirstGroup, invoke_without_command=True)
@click.argument("table", cls=_PeeledArgument, required=True, expose_value=False)
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@click.option("--acceptProposed", "accept_proposed", is_flag=True, help="Confirm all proposed mappings (bulk/non-interactive)")
@compact_option
@click.pass_context
def db_mappings(ctx, table, domain, accept_proposed, compact):
    """List proposed vs confirmed mappings for TABLE (default action)."""
    # Resolution is deferred to _ctx_table_id -- see its docstring.
    ctx.obj = {"table": table, "domain": domain}
    if ctx.invoked_subcommand is not None:
        return
    if accept_proposed:
        _data_model.require_current("db mappings --acceptProposed")
    table_id = _ctx_table_id(ctx)
    if accept_proposed:
        for m in structured_registry.list_mappings(table_id):
            if not m["confirmed"]:
                structured_registry.set_mapping_confirmed(
                    table_id, m["column"], m["entity_class"], True
                )
        _reexport_table_meta(table_id)
    _echo_json({"table": table, "mappings": structured_registry.list_mappings(table_id)}, compact)


@db_mappings.command("set")
@click.option("--column", required=True)
@click.option("--entityClass", "entity_class", required=True)
@click.option("--confidence", type=float, default=1.0)
@compact_option
@click.pass_context
@unbuilt_dry_run_option
def db_mappings_set(ctx, column, entity_class, confidence, compact):
    """Upsert a confirmed column-to-entityClass mapping."""
    table_id = _ctx_table_id(ctx)
    structured_registry.upsert_mapping(table_id, column, entity_class, confidence, confirmed=True)
    _reexport_table_meta(table_id)
    _echo_json(
        {"table": ctx.obj["table"], "mappings": structured_registry.list_mappings(table_id)}, compact
    )


@db_mappings.command("confirm")
@click.option("--column", required=True)
@click.option("--entityClass", "entity_class", required=True)
@compact_option
@click.pass_context
@unbuilt_dry_run_option
def db_mappings_confirm(ctx, column, entity_class, compact):
    """Flip an existing proposed mapping to confirmed.

    Unlike ``clear`` (below), a no-match here is an error rather than a silent
    no-op: this command asserts a specific state transition on a specific row
    the caller believes already exists (typically from a proposal an operator
    is reviewing), so a typo'd --column/--entityClass should fail loudly rather
    than let the caller believe they confirmed something they didn't.
    """
    table_id = _ctx_table_id(ctx)
    rowcount = structured_registry.set_mapping_confirmed(table_id, column, entity_class, True)
    if rowcount == 0:
        raise click.ClickException(
            f"no mapping found for column '{column}' / entityClass '{entity_class}'"
        )
    _reexport_table_meta(table_id)
    _echo_json(
        {"table": ctx.obj["table"], "mappings": structured_registry.list_mappings(table_id)}, compact
    )


@db_mappings.command("clear")
@click.option("--column", default=None, help="Clear only this column's mappings (omit to clear all of the table's mappings)")
@compact_option
@click.pass_context
@unbuilt_dry_run_option
def db_mappings_clear(ctx, column, compact):
    """Remove mapping(s) for TABLE — one column, or all if --column omitted.

    Deliberately idempotent: a --column with no matching mappings is not an
    error (delete-if-present, like ``rm -f``), unlike ``confirm`` above, which
    asserts a specific row exists. Clearing is inherently "make sure this
    column has no mappings" rather than "act on this exact row", so a no-op is
    the correct, unsurprising result.
    """
    table_id = _ctx_table_id(ctx)
    structured_registry.clear_mappings(table_id, column)
    _reexport_table_meta(table_id)
    _echo_json(
        {"table": ctx.obj["table"], "mappings": structured_registry.list_mappings(table_id)}, compact
    )


@db.group("bridge", invoke_without_command=True)
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope (repeatable; comma-splittable). Omit for all.")
@click.option("--entityClass", "entity_class", default=None, help="Only tables whose class scope contains this class.")
@compact_option
@click.pass_context
def db_bridge(ctx, domain, entity_class, compact):
    """Read the structured↔graph bridge: class scope, bridge columns, grain.

    One call answers the three routing questions: does a structured store exist
    for this area, which tables are about the classes in the question, and which
    of their columns hold values worth searching the graph for.

    `entity_class` is the routing key — it is many-to-many with tables, which a
    single dotted `--domain` never could be. `bridge_columns` are the fusion
    step: feed those cell values to `query vector-text`/`entity-resolve`.

    Reading is domain-scoped (this default action); confirming is per column, so
    the `confirm`/`clear` subcommands take an explicit --table.
    """
    if ctx.invoked_subcommand is not None:
        return
    domains = _parse_domains(domain) if domain else None
    _echo_json(
        {
            "query_type": "structured",
            "command": "db bridge",
            "tables": structured_registry.routing_surface(domains, entity_class),
        },
        compact,
    )


@db_bridge.command("confirm")
@click.option("--table", "table", required=True, help="Table the column belongs to.")
@click.option("--column", required=True, help="Column whose bridge role is being confirmed.")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@compact_option
@unbuilt_dry_run_option
def db_bridge_confirm(table, column, domain, compact):
    """Mark a proposed bridge column as operator-confirmed.

    The counterpart to `db mappings ... confirm`. Like it, a no-match is an
    error rather than a silent no-op: this asserts a transition on a row the
    caller believes exists, so a typo should fail loudly.
    """
    row = _resolve_table_row(table, domain)
    rowcount = structured_registry.set_column_role_confirmed(row["id"], column, True)
    if rowcount == 0:
        raise click.ClickException(
            f"no bridge column '{column}' on table '{table}' — run 'db grain {table}'"
            " to see which columns have a bridge role proposed"
        )
    _reexport_table_meta(row["id"])
    _echo_json(
        {
            "table": row["table_name"],
            "domain": row["domain"],
            "bridgeColumns": structured_registry.list_column_roles(row["id"]),
        },
        compact,
    )


@db_bridge.command("clear")
@click.option("--table", "table", required=True, help="Table the column belongs to.")
@click.option("--column", default=None, help="Clear only this column's bridge role (omit to clear all of the table's).")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@compact_option
@unbuilt_dry_run_option
def db_bridge_clear(table, column, domain, compact):
    """Remove bridge role(s) — one column, or all of TABLE's if --column omitted.

    Idempotent by design, matching `db mappings clear`: "make sure this column
    has no bridge role" is not an assertion that one exists, so a no-op is the
    correct result rather than an error.
    """
    row = _resolve_table_row(table, domain)
    structured_registry.clear_column_roles(row["id"], column)
    _reexport_table_meta(row["id"])
    _echo_json(
        {
            "table": row["table_name"],
            "domain": row["domain"],
            "bridgeColumns": structured_registry.list_column_roles(row["id"]),
        },
        compact,
    )


@db.command("review")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope (repeatable; comma-splittable). Omit for all.")
@compact_option
def db_review(domain, compact):
    """List every table classification still awaiting human adjudication.

    The cross-table companion to `db mappings <table>`: proposals land
    unconfirmed from ingest or `db propose`, and this is how an operator finds
    what is outstanding without walking tables one at a time. A table with
    nothing left to review drops out of the list entirely, so an empty
    `tables` means the domain is fully adjudicated.

    Confirm what it surfaces with `db mappings ... confirm`, `db bridge
    confirm`, and `db grain --set`.
    """
    domains = _parse_domains(domain) if domain else None
    pending = []
    for table in structured_registry.list_tables(domains):
        mappings = [
            {"column": m["column"], "entity_class": m["entity_class"], "confidence": m["confidence"]}
            for m in structured_registry.list_mappings(table["id"])
            if not m["confirmed"]
        ]
        roles = [
            {"column": r["column"], "confidence": r["confidence"]}
            for r in structured_registry.list_column_roles(table["id"])
            if not r["confirmed"]
        ]
        grain_confirmed = bool(table.get("grain_confirmed"))
        if not mappings and not roles and grain_confirmed:
            continue
        pending.append({
            "table": table["table_name"],
            "domain": table["domain"],
            "grain": table.get("grain"),
            "grain_confirmed": grain_confirmed,
            "grain_status": table.get("grain_status"),
            "bridge_status": table.get("bridge_status"),
            "mapping_status": table.get("mapping_status"),
            "mappings": mappings,
            "bridge_columns": roles,
        })
    _echo_json(
        {
            "query_type": "structured",
            "command": "db review",
            "pending_count": len(pending),
            "tables": pending,
        },
        compact,
    )


@db.command("propose")
@click.argument("table")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@click.option("--step", "steps", multiple=True, type=click.Choice(["grain", "bridge", "mapping"]), help="Restrict to specific step(s) (repeatable). Default: all three, each skipped if already 'ok' unless --redo.")
@click.option("--redo", is_flag=True, help="Re-run a step even though its status is already 'ok'.")
@click.option("--model", default=None, help="Override the LLM model used for grain/bridge/mapping proposal.")
@compact_option
@unbuilt_dry_run_option
def db_propose(table, domain, steps, redo, model, compact):
    """Re-run classification for TABLE: grain, bridge columns, and column-to-entityClass mappings.

    Each step tracks its own run status (grain_status/bridge_status/mapping_status)
    on the table row. By default only steps not already 'ok' are attempted, so a
    partial failure at ingest time resumes here automatically — the same role
    `extract-kg` plays for a partially-failed document. `--redo` forces a step to
    run again even though it already succeeded (e.g. after editing the domain
    schema). Confirmed values (grain_confirmed, column_roles/column_mappings
    .confirmed) are never overwritten by a re-proposal.
    """
    from artmind.structured.semantics import propose_table_semantics

    row = _resolve_table_row(table, domain)
    result = propose_table_semantics(
        row["id"], row["domain"], steps=list(steps) or None, redo=redo, model=model
    )
    _reexport_table_meta(row["id"])
    _echo_json(result, compact)


@db.command("grain")
@click.argument("table")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable).")
@click.option("--set", "grain", default=None, type=click.Choice(structured_registry.GRAINS), help="Confirm TABLE's grain. Omit to just show it.")
@compact_option
@unbuilt_dry_run_option
def db_grain(table, domain, grain, compact):
    """Show or confirm what TABLE's rows denote — instance, lookup, or normative.

    Only `normative` changes behaviour: it means a document also asserts this
    content, so the graph wins on disagreement and the table is quarantined from
    answer synthesis. Confirming it requires refresh_mode=temporal.
    """
    row = _resolve_table_row(table, domain)
    if grain is not None:
        try:
            structured_registry.set_grain(row["id"], grain, confirmed=True)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        _reexport_table_meta(row["id"])
        row = structured_registry.get_table_by_id(row["id"])
    _echo_json(
        {
            "table": row["table_name"],
            "domain": row["domain"],
            "grain": row["grain"],
            "grainConfirmed": bool(row["grain_confirmed"]),
            "refreshMode": row["refresh_mode"],
            "bridgeColumns": structured_registry.list_column_roles(row["id"]),
        },
        compact,
    )


@db.command("catalogue")
@click.option("--domain", "domain", required=True, help="Domain to rebuild the catalogue subgraph for (rolls up sub-domains)")
@compact_option
def db_catalogue(domain, compact):
    """Rebuild the Neo4j catalogue subgraph (Table/TableColumn/EntityClass) for a domain from the registry.

    Manual/on-demand — the ingest pipeline already best-effort-projects on
    every write, but confirming a mapping later (`db mappings ... set`/
    `confirm`) doesn't re-ingest, so this is how that later confirmation gets
    reflected in the graph without a re-ingest. Unlike the ingest hook, a
    failure here is surfaced (not swallowed) — the operator explicitly asked
    for this projection to happen.
    """
    from artmind.structured.catalogue import project_catalogue

    try:
        result = project_catalogue(domain)
    except Exception as exc:
        raise click.ClickException(f"catalogue projection failed: {exc}") from exc
    _echo_json({"domain": domain, **result}, compact)


@db.command("refresh")
@click.argument("table")
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope table resolution (repeatable; comma-splittable) — needed only if TABLE is ambiguous across domains.")
@compact_option
@unbuilt_dry_run_option
def db_refresh(table, domain, compact):
    """Re-ingest TABLE from its recorded source_file.

    ``replace``-mode tables are overwritten wholesale (same as a fresh
    ingest); ``temporal``-mode tables are diffed against their existing SCD-2
    history and the parquet is rewritten with the merged full history — prior
    versions of changed/removed rows are preserved, not discarded.
    """
    resolved_domain = _resolve_table_row(table, domain)["domain"]
    try:
        result = refresh_table(table, resolved_domain)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    except duckdb.Error as exc:
        # Defensive backstop: pipeline.py validates the common schema-drift
        # case (column set mismatch) up front and raises ValueError for it
        # (handled above with a clear message); this catches any other
        # DuckDB-level surprise so a temporal refresh never leaks a raw
        # traceback to the CLI.
        raise click.ClickException(f"refresh failed: {exc}") from exc
    _echo_json(result, compact)


@db.command("connect")
@click.argument("dsn")
def db_connect(dsn):
    """Reserve the external-adapter surface (stubbed in v1 — DuckDB only)."""
    raise click.ClickException("external adapters not available in v1 — DuckDB only")


@db.command("backup")
@compact_option
def db_backup(compact):
    """Snapshot the structured store (parquet files + registry rows) to a tar.gz."""
    path = export_structured()
    _echo_json({"path": str(path), "name": path.name}, compact)


@db.command("restore")
@click.argument("path", required=False, type=click.Path(exists=True))
@click.option("--confirm", is_flag=True, help="Required — restoring wipes the current structured store")
@compact_option
@unbuilt_dry_run_option
def db_restore(path, confirm, compact):
    """Wipe and restore the structured store from a snapshot (latest if PATH omitted)."""
    if not confirm:
        raise click.ClickException("pass --confirm — restoring wipes the current structured store")
    try:
        summary = import_structured(Path(path) if path else None)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(summary, compact)


@db.command("export-text")
@click.option("--dir", "dest_dir", type=click.Path(), help="Destination directory (default: the vault's structured_text dir)")
@compact_option
def db_export_text(dest_dir, compact):
    """Export the structured store as CSV + per-table .meta.json — git-commitable, diffable text `db restore-text` rebuilds parquet + registry rows from.

    Unlike `db backup`'s tar.gz, this is meant to live in the vault's git
    history: one reviewable CSV per table, row order stable across re-exports
    of unchanged data so a no-op re-export produces no diff.
    """
    result = export_structured_text(Path(dest_dir) if dest_dir else None)
    _echo_json(result, compact)


@db.command("restore-text")
@click.argument("path", required=False, type=click.Path(exists=True))
@click.option("--confirm", is_flag=True, help="Required — wipes the current structured store")
@click.option(
    "--table", "table", multiple=True,
    help="Table(s) to restore (repeatable; comma-splittable). Default: every table in the export "
    "(today's wholesale behavior, unchanged). Pairable with --domain for disambiguation, like `db refresh`.",
)
@click.option("--domain", "domain", multiple=True, help="Domain(s) to scope --table resolution (repeatable; comma-splittable).")
@compact_option
@unbuilt_dry_run_option
def db_restore_text(path, confirm, table, domain, compact):
    """Wipe and rebuild the structured store from a `db export-text` directory (default: the vault's structured_text dir).

    The parquet + DuckDB catalog are a rebuildable cache (`docs/vault.md`) —
    this is the command a fresh `git clone` of a vault runs to regenerate
    them from the committed CSV + per-table .meta.json. Pass --table to restore only
    specific tables (used internally by `vault sync`'s track B) rather than
    the whole store.
    """
    if not confirm:
        raise click.ClickException("pass --confirm — restoring wipes the current structured store")
    table_keys: list[tuple[str, str]] | None = None
    if table:
        table_keys = []
        for name in _parse_tables(table):
            row = _resolve_table_row(name, domain)
            table_keys.append((row["domain"], row["table_name"]))
    try:
        summary = import_structured_text(Path(path) if path else None, tables=table_keys)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(summary, compact)


@cli.group(cls=TracedGroup)
def query():
    """Query the knowledge graph and vector index, plus the structured store (text2sql, resolve-key).

    After a query succeeds inside a vault that `vault sync` has run in, a
    line on stderr says when the graph or structured store is behind the
    vault's HEAD (never in stdout, so --compact JSON stays clean). Set
    ARTMIND_NO_STALENESS_CHECK=1 to skip it.

    `plan` returns a deterministic route, saved-view match and ready-to-run steps for a question.
    `orient` describes the corpus in two peels: without --domain, one card per domain; with
    --domain, its classes, types, relation shapes, stores, views and assets (facts, no question).
    Groups: `graph` (patterns, metadata, text2cypher, ...), `views` (saved,
    parameterised queries: list / show / run), `insights` (the latest
    unprompted findings: list / show), and `topics` (saved topic plans:
    plan / run). `survey` ranks documents for cross-document questions
    (summaries + passages). `happenings` lists the dated occasions matching a term, by period.
    `catalogue` says what the system knows about a domain
    (classes, relations, documents, stores, time, health) and `assets` what it
    already answers (views, topic plans, insights, summaries). `page` reads the rest of a result
    that ARTMIND_OUTPUT_BUDGET cut (by its handle). `part` returns a clause's passages by
    document and number or path. The rest are lookup commands.

    `survey`, `vector-text`, `chunks` and `entity-context` take `--shape brief|full`
    (default full). Brief rows are short and question-aware (title, date, status, a
    verbatim gist or a passage, sized by ARTMIND_OUTPUT_BUDGET); full rows keep every
    key and gain `title`, `date` and `status` per document.

    Inside the admin console or a benchmark run, every query call is recorded
    as a span of the turn's trace (command, args, rows, evidence ids, LLM
    calls). Read them with `artmind traces`.
    """
    pass


@query.result_callback()
def _warn_if_vault_stale(*_args, **_kwargs) -> None:
    """Spec 2026-09-26 §6 A4: after a `query` command SUCCEEDS, say on stderr
    when this vault's stores are behind HEAD. Advisory only: it never applies
    anything (D4), and any failure to work it out is swallowed -- a query is
    never broken, or made to fail, by its own warning.

    Hooked here, not in `_entry.py`: `_entry` must stay stdlib-only and
    cannot read git history or Neo4j. A result callback runs only after the
    subcommand returned normally -- never for `--help` or a failed query --
    and it runs identically in-process and inside the `serve` daemon, whose
    CliRunner captures stderr and `_entry._proxy` writes it back. (A daemon
    started before this code shipped prints nothing: restart it.)"""
    if os.environ.get("ARTMIND_NO_STALENESS_CHECK"):
        return
    try:
        import paths
        from artmind.vault_sync import query_staleness_warning

        # run_command logs every git call at DEBUG, and query commands leave
        # loguru's default stderr sink in place: keep those lines out.
        logger.disable("utils")
        logger.disable("artmind")
        message = query_staleness_warning(paths.ARTMIND_VAULT_DIR)
    except Exception:
        message = None
    finally:
        # Each enable() is independently guarded so a raise from one can
        # never prevent the other from running -- neither "utils" nor
        # "artmind" logging may be left permanently disabled (a real risk
        # in a long-running `serve` daemon), and no exception from either
        # call may escape this result callback.
        for _name in ("utils", "artmind"):
            try:
                logger.enable(_name)
            except Exception:
                pass
    if message:
        click.echo(message, err=True)


@query.group()
def graph():
    """Execute graph queries (metadata, entity listing, filing listing, pattern1–pattern10, timeline, conflicts, hierarchy, text2cypher)."""
    pass


def _run_graph_pattern(
    pattern: str, domains: list[str], compact: bool, question: str | None, as_of: str | None = None,
    *, next_hint: "Callable[[dict], str | None] | None" = None, **kwargs
) -> None:
    all_next = next_hint
    try:
        result = graph_query.execute_pattern(
            domains=domains, pattern=pattern, question=question, as_of=as_of, **kwargs
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if pattern == "pattern1":
        result["next"] = hints.join_next(result.get("next"), hints.pattern1_empty(result, domains))
    if all_next is not None:
        result["next"] = hints.join_next(all_next(result), result.get("next"))
    _echo_json(result, compact)


@graph.command("metadata")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@compact_option
def graph_metadata_cmd(domain: tuple, compact: bool) -> None:
    """Return graph schema metadata (labels, properties, relationship types)."""
    domains = _parse_domains(domain)
    try:
        result = graph_query.graph_metadata(domains)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@graph.command("structural-metadata")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--maxNames", "max_names", type=int, default=graph_query.STRUCTURAL_METADATA_MAX_NAMES, show_default=True, help="Max Document names returned (sorted first); names_total carries the full count")
@compact_option
def graph_structural_metadata_cmd(domain: tuple, max_names: int, compact: bool) -> None:
    """Return focused structural metadata (Document, DocChunk, UserChat, Entity counts and relationships)."""
    domains = _parse_domains(domain)
    try:
        result = graph_query.structural_metadata(domains, max_names=max_names)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


#: `--type` on the entity listings: an exact type as `orient` lists it, or a family its class declares.
type_filter_option = click.option(
    "--type", "type_", multiple=True,
    help="Only entities of this type, spelled as `orient` lists it, or of a type family the class declares "
         "(repeatable; comma-splittable; several are OR)")


@graph.command("entity-listing")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--nameFilter", "name_filter", default=None, help="Fuzzy match entity names (case-insensitive substring)")
@click.option("--countAll", "count_all", is_flag=True, help="Include total unfiltered entity count in output")
@click.option("--maxNames", "max_names", type=int, default=graph_query.ENTITY_LISTING_MAX_NAMES, show_default=True, help="Max names returned per type group (sorted first); names_total carries the full count")
@click.option("--all", "all_rows", is_flag=True, help="Every name in every type group (ignores --maxNames); `complete` says whether the list is whole")
@click.option("--entityClass", "entity_class", default=None, help="Only this class (e.g. LOCATION)")
@type_filter_option
@compact_option
def graph_entity_listing_cmd(
    domain: tuple, name_filter: str | None, count_all: bool, max_names: int, all_rows: bool,
    entity_class: str | None, type_: tuple, compact: bool
) -> None:
    """Return entity names grouped by label/type; `--type` keeps entities of that type or type family."""
    domains = _parse_domains(domain)
    try:
        result = graph_query.entity_listing(
            domains, name_filter=name_filter, count_all=count_all,
            max_names=None if all_rows else max_names, types=_parse_repeatable(type_), entity_class=entity_class,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if not all_rows:
        result["next"] = hints.join_next(result.get("next"), hints.entity_listing_all(result, domains, name_filter, count_all))
    _echo_json(result, compact)


@graph.command("filing-listing")
@click.option("--domain", "domain", multiple=True, help="Domain to query (repeatable; comma-splittable). Optional.")
@click.option("--project", "project", default=None, help="Filter by project (ADR 0010 filing metadata)")
@click.option("--area", "area", default=None, help="Filter by area (ADR 0010 filing metadata)")
@click.option("--tag", "tag", multiple=True, help="Filter by tag (repeatable; matches ANY listed tag)")
@click.option("--asOf", "as_of", default=None, help="Only docs in force on this date (_valid_from <= asOf < _valid_to; a year or month means its last day). ISO date or 'today'; docs without a real date always shown")
@compact_option
def graph_filing_listing_cmd(domain: tuple, project: str | None, area: str | None, tag: tuple, as_of: str | None, compact: bool) -> None:
    """List Documents filtered by filing taxonomy (project, area, tags, domain)."""
    domains = _parse_domains(domain) if domain else None
    tags = list(tag) if tag else None
    try:
        result = graph_query.filing_listing(
            domains=domains,
            project=project,
            area=area,
            tags=tags,
            as_of=as_of,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@graph.command("pattern1")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityClass", "entity_class", required=True, help="Entity class label (e.g. CHARACTER, LOCATION)")
@click.option("--limit", type=int, default=200, show_default=True, help="Max results")
@type_filter_option
@shape_option
@compact_option
@click.argument("question", required=False)
def graph_pattern1(domain: tuple, entity_class: str, limit: int, type_: tuple, shape: str, compact: bool,
                   question: str | None) -> None:
    """List entities of a class. `--type` keeps one type or type family. `--shape brief`: id, name, class, type, one-line description per row."""
    domains = _parse_domains(domain)
    _run_graph_pattern("pattern1", domains, compact, question, shape=shape, entityClass=entity_class, limit=limit,
                       type=_parse_repeatable(type_))


@graph.command("pattern2")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityNameList", "entity_name_list", multiple=True, help="Entity name (repeatable, substring match)")
@click.option("--entityIdList", "entity_id_list", multiple=True, help="Exact entity id (repeatable; comma-splittable; overrides name list)")
@click.option("--maxDocSources", "max_doc_sources", type=int, default=graph_query.PATTERN_MAX_DOC_SOURCES, show_default=True, help="Max doc_sources returned per entity; doc_sources_total carries the full count")
@click.option("--maxSourceDocuments", "max_source_documents", type=int, default=graph_query.PATTERN_MAX_SOURCE_DOCUMENTS, show_default=True, help="Max source_documents returned per entity; source_documents_total carries the full count")
@shape_option
@compact_option
@click.argument("question", required=False)
def graph_pattern2(
    domain: tuple, entity_name_list: tuple, entity_id_list: tuple,
    max_doc_sources: int, max_source_documents: int, shape: str, compact: bool, question: str | None
) -> None:
    """Info on one or more named entities. `--shape brief`: id, name, class, one-line description, evidence ids."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern2", domains, compact, question, shape=shape,
        entityNameList=entity_name_list, entityIdList=_parse_repeatable(entity_id_list),
        maxDocSources=max_doc_sources, maxSourceDocuments=max_source_documents,
    )


@graph.command("pattern3")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityNameList", "entity_name_list", multiple=True, help="Entity name (repeatable, substring match)")
@click.option("--entityIdList", "entity_id_list", multiple=True, help="Exact entity id (repeatable; comma-splittable; overrides name list)")
@click.option("--maxConnections", "max_connections", type=int, default=graph_query.PATTERN_MAX_CONNECTIONS, show_default=True, help="Max connections returned per entity; connections_total carries the full count")
@click.option("--maxDocSources", "max_doc_sources", type=int, default=graph_query.PATTERN_MAX_DOC_SOURCES, show_default=True, help="Max doc_sources returned per entity; doc_sources_total carries the full count")
@click.option("--maxSourceDocuments", "max_source_documents", type=int, default=graph_query.PATTERN_MAX_SOURCE_DOCUMENTS, show_default=True, help="Max source_documents returned per entity; source_documents_total carries the full count")
@compact_option
@click.argument("question", required=False)
def graph_pattern3(
    domain: tuple, entity_name_list: tuple, entity_id_list: tuple,
    max_connections: int, max_doc_sources: int, max_source_documents: int,
    compact: bool, question: str | None
) -> None:
    """Entity + lightweight relationship summary."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern3", domains, compact, question,
        entityNameList=entity_name_list, entityIdList=_parse_repeatable(entity_id_list),
        maxConnections=max_connections, maxDocSources=max_doc_sources,
        maxSourceDocuments=max_source_documents,
    )


@graph.command("pattern4")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityClass", "entity_class", required=True, help="Entity class label")
@click.option("--entityName", "entity_name", default=None, help="Entity name (substring match)")
@click.option("--entityId", "entity_id", default=None, help="Exact entity id (overrides --entityName)")
@click.option("--maxConnections", "max_connections", type=int, default=graph_query.PATTERN_MAX_CONNECTIONS, show_default=True, help="Max connections returned; connections_total carries the full count")
@click.option("--maxListItems", "max_list_items", type=int, default=graph_query.PATTERN4_MAX_LIST_ITEMS, show_default=True, help="Max items kept (newest first) of each list property on a connected entity")
@click.option("--maxDocSources", "max_doc_sources", type=int, default=graph_query.PATTERN_MAX_DOC_SOURCES, show_default=True, help="Max doc_sources returned; doc_sources_total carries the full count")
@click.option("--maxSourceDocuments", "max_source_documents", type=int, default=graph_query.PATTERN_MAX_SOURCE_DOCUMENTS, show_default=True, help="Max source_documents returned; source_documents_total carries the full count")
@compact_option
@click.argument("question", required=False)
def graph_pattern4(
    domain: tuple, entity_class: str, entity_name: str | None, entity_id: str | None,
    max_connections: int, max_list_items: int, max_doc_sources: int, max_source_documents: int,
    compact: bool, question: str | None
) -> None:
    """Entity + full neighborhood."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern4", domains, compact, question,
        entityClass=entity_class, entityName=entity_name, entityId=entity_id,
        maxConnections=max_connections, maxListItems=max_list_items,
        maxDocSources=max_doc_sources, maxSourceDocuments=max_source_documents,
    )


@graph.command("pattern5")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityClass1", "entity_class1", required=True, help="Class of first entity")
@click.option("--entityClass2", "entity_class2", required=True, help="Class of second entity")
@click.option("--entityName1", "entity_name1", default=None, help="Name of first entity")
@click.option("--entityName2", "entity_name2", default=None, help="Name of second entity")
@click.option("--entityId1", "entity_id1", default=None, help="Exact id of first entity (overrides --entityName1)")
@click.option("--entityId2", "entity_id2", default=None, help="Exact id of second entity (overrides --entityName2)")
@click.option(
    "--mode",
    type=click.Choice(["shortest", "all"]),
    default="shortest",
    show_default=True,
    help="Path mode",
)
@compact_option
@click.argument("question", required=False)
def graph_pattern5(
    domain: tuple,
    entity_class1: str,
    entity_class2: str,
    entity_name1: str | None,
    entity_name2: str | None,
    entity_id1: str | None,
    entity_id2: str | None,
    mode: str,
    compact: bool,
    question: str | None,
) -> None:
    """Paths between two entities (shortest or all within depth 5)."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern5", domains, compact, question,
        entityClass1=entity_class1,
        entityClass2=entity_class2,
        entityName1=entity_name1,
        entityName2=entity_name2,
        entityId1=entity_id1,
        entityId2=entity_id2,
        mode=mode,
    )


@graph.command("pattern6")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityName1", "entity_name1", default=None, help="Name of first entity")
@click.option("--entityName2", "entity_name2", default=None, help="Name of second entity")
@click.option("--entityId1", "entity_id1", default=None, help="Exact id of first entity (overrides --entityName1)")
@click.option("--entityId2", "entity_id2", default=None, help="Exact id of second entity (overrides --entityName2)")
@compact_option
@click.argument("question", required=False)
def graph_pattern6(
    domain: tuple,
    entity_name1: str | None,
    entity_name2: str | None,
    entity_id1: str | None,
    entity_id2: str | None,
    compact: bool,
    question: str | None,
) -> None:
    """Direct relationships between two entities."""
    domains = _parse_domains(domain)
    try:
        result = graph_query.execute_pattern(
            domains=domains, pattern="pattern6", question=question, as_of=None,
            entityName1=entity_name1, entityName2=entity_name2,
            entityId1=entity_id1, entityId2=entity_id2,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if result.get("rows") == []:
        classes = _exact_entity_classes(domains, [entity_name1, entity_name2])
        result["next"] = hints.join_next(
            result.get("next"),
            hints.pattern6_empty(result, domains, entity_name1, entity_name2, *classes),
        )
    _echo_json(result, compact)


def _exact_entity_classes(domains: list[str], names: list) -> list:
    """The class of the entity each name exactly matches (None when unresolved). Hint only:
    one try around both lookups, so a down graph costs one failure and never raises."""
    classes: list = [None] * len(names)
    try:
        for i, name in enumerate(names):
            if not name:
                continue
            found = vector_query.entity_name_candidates(domains, name, 1)
            for row in found.get("rows") or []:
                if {"exact", "alias"} & set(row.get("matched_by") or []):
                    classes[i] = (row.get("entity") or {}).get("entity_class")
                    break
    except Exception:
        return [None] * len(names)
    return classes
    try:
        found = vector_query.entity_name_candidates(domains, name, 1)
        for row in found.get("rows") or []:
            if {"exact", "alias"} & set(row.get("matched_by") or []):
                return (row.get("entity") or {}).get("entity_class")
    except Exception:
        pass
    return None


@graph.command("pattern7")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--searchTerm", "search_term", required=True, help="Substring match on name or description")
@click.option("--limit", type=click.IntRange(1, graph_query.PATTERN7_MAX_LIMIT), default=10, show_default=True, help="Max results")
@click.option("--all", "all_rows", is_flag=True, help=f"Return up to {graph_query.PATTERN7_MAX_LIMIT} rows (the --limit maximum); `complete` says whether that is every match")
@shape_option
@compact_option
@click.argument("question", required=False)
def graph_pattern7(domain: tuple, search_term: str, limit: int, all_rows: bool, shape: str, compact: bool,
                   question: str | None) -> None:
    """Search entities by name or description fragment. `--shape brief`: id, name, class, one-line description, documents."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern7", domains, compact, question, shape=shape, searchTerm=search_term,
        limit=graph_query.PATTERN7_MAX_LIMIT if all_rows else limit,
        next_hint=(None if all_rows or limit >= graph_query.PATTERN7_MAX_LIMIT
                   else lambda r: hints.pattern7_all(r, domains, search_term, shape, question)),
    )


@graph.command("pattern8")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityClass", "entity_class", required=True, help="Class of entities to return")
@click.option("--entityName", "entity_name", default=None, help="Name of the connected entity")
@click.option("--entityId", "entity_id", default=None, help="Exact id of the connected entity (overrides --entityName)")
@click.option("--limit", type=int, default=graph_query.PATTERN8_DEFAULT_LIMIT, show_default=True, help="Max rows; rows_total carries the full count")
@click.option("--offset", type=int, default=0, show_default=True, help="Skip this many rows before --limit; page past a truncated result with offset += limit")
@click.option("--all", "all_rows", is_flag=True, help=f"Page through every row (steps of --limit, at most {graph_query.ALL_CAP}); `complete` says whether all arrived")
@click.option("--via", type=click.Choice(["links", "mentions"]), default="links", show_default=True,
              help="links: entities with a relation to Y. mentions: entities named in the same notes as Y")
@shape_option
@compact_option
@click.argument("question", required=False)
def graph_pattern8(
    domain: tuple, entity_class: str, entity_name: str | None, entity_id: str | None,
    limit: int, offset: int, all_rows: bool, via: str, shape: str, compact: bool, question: str | None
) -> None:
    """Entities of class X connected to entity Y. `--shape brief`: id, name, class, one-line description, rel_type per row.

    `--via mentions`: entities named in the same notes as the anchor; `linked` says whether a relation exists
    -- unlinked rows need the text to confirm."""
    via_kw = {"via": via} if via == "mentions" else {}
    domains = _parse_domains(domain)
    if all_rows and offset:
        raise click.ClickException("--all pages from the start; drop --offset")
    if all_rows:
        try:
            result = graph_query.execute_pattern8_all(
                domains, question=question, entityClass=entity_class, entityName=entity_name,
                entityId=entity_id, limit=limit, shape=shape, **via_kw,
            )
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        _echo_json(result, compact)
        return
    _run_graph_pattern(
        "pattern8", domains, compact, question, shape=shape,
        entityClass=entity_class, entityName=entity_name, entityId=entity_id, limit=limit, offset=offset, **via_kw,
        next_hint=lambda r: hints.pattern8_all(r, domains, entity_class, entity_name, entity_id, question, shape, via),
    )


@graph.command("pattern9")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityClass", "entity_class", required=True, help="Entity class label")
@click.option("--topN", "top_n", type=int, default=5, show_default=True, help="Number of top entities")
@click.option(
    "--degreeMode",
    "degree_mode",
    type=click.Choice(["relations", "mentions", "all"]),
    default="relations",
    show_default=True,
    help="Degree to rank by: entity-entity relationships, source mentions, or all edges",
)
@compact_option
@click.argument("question", required=False)
def graph_pattern9(
    domain: tuple, entity_class: str, top_n: int, degree_mode: str, compact: bool, question: str | None
) -> None:
    """Top-N entities of a class by connection count."""
    domains = _parse_domains(domain)
    _run_graph_pattern(
        "pattern9", domains, compact, question,
        entityClass=entity_class, topN=top_n, degreeMode=degree_mode,
    )


@graph.command("pattern10")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--documentName", "document_name", required=True, help="Document name (substring match)")
@click.option("--includeHistory", "include_history", is_flag=True, help="Also reach retired/superseded documents and chunks (:DocumentHistory / :DocChunkHistory). Omit for current content only")
@click.option("--asOf", "as_of", default=None, help="Alias of --includeHistory kept for old callers: any value turns history on. It is not a date filter here (--knownAsOf is the point in time this pattern honours)")
@click.option("--knownAsOf", "known_as_of", default=None, help="Read what the graph held at this point in record time: content recorded by then and not yet retired (an ISO date means the end of that local day; a datetime without a zone is local; or 'today'/'now'). Reaches both current and history chunks")
@click.option("--limit", type=int, default=graph_query.PATTERN10_DEFAULT_LIMIT, show_default=True, help="Max chunks; rows_total carries the full count")
@click.option("--offset", type=int, default=0, show_default=True, help="Skip this many chunks (ordered by chunk id) before --limit; page past a truncated result with offset += limit")
@compact_option
@click.argument("question", required=False)
def graph_pattern10(
    domain: tuple, document_name: str, include_history: bool, as_of: str | None, known_as_of: str | None,
    limit: int, offset: int, compact: bool, question: str | None,
) -> None:
    """Retrieve all text chunks for a named document (current only, with history, or as the graph held them at --knownAsOf)."""
    domains = _parse_domains(domain)
    history = include_history or as_of is not None or bool((known_as_of or "").strip())
    try:
        # as_of=None on purpose: resolve_as_of would reject the non-ISO values the old presence flag accepted.
        result = graph_query.execute_pattern(
            domains=domains, pattern="pattern10", question=question, as_of=None,
            documentName=document_name, includeHistory=True if history else None, limit=limit, offset=offset,
            knownAsOf=known_as_of,
        )
        # First page only: an empty page past the end of a current document is not a retired-only match.
        if not history and offset == 0 and not result.get("rows"):
            matches = graph_query.pattern10_history_matches(domains, document_name)
            if matches:
                shown = 5
                result["history_matches"] = matches[:shown]
                result["next"] = (
                    f"add --includeHistory: more than {shown} retired documents match"
                    if len(matches) > shown
                    else f"add --includeHistory: {len(matches)} retired document(s) match"
                )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_of is not None:
        result.setdefault("warnings", []).append(
            "--asOf on pattern10 only switches history on (use --includeHistory); it does not filter by date"
        )
    _echo_json(result, compact)


@graph.command("text2cypher")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@compact_option
@dry_run_option("Show generated Cypher without executing it")
@click.option("--maxRows", "max_rows", type=int, default=text2cypher.TEXT2CYPHER_MAX_ROWS, show_default=True, help="Max rows returned; rows_total carries the full count")
@click.argument("question")
def graph_text2cypher(domain: tuple, compact: bool, dry_run: bool, max_rows: int, question: str) -> None:
    """Generate and execute a Cypher query from a natural-language question (LLM-powered)."""
    domains = _parse_domains(domain)
    try:
        result = text2cypher.execute_text2cypher(
            question=question, domains=domains, dry_run=dry_run, max_rows=max_rows
        )
    except ValueError as exc:
        raise click.ClickException(
            str(exc) + hints.text2_failure("text2cypher", domains, question, dry_run)
        ) from exc
    if not dry_run:
        result["next"] = hints.join_next(result.get("next"), hints.text2cypher_empty(result, domains, question))
    if dry_run:
        max_rows_arg = (
            "" if max_rows == text2cypher.TEXT2CYPHER_MAX_ROWS else f" --maxRows {int(max_rows)}"
        )
        result["next"] = (
            f"artmind query graph text2cypher --domain {shlex.quote(','.join(domains))} "
            f"{shlex.quote(question)}{max_rows_arg} --compact"
        )
    _echo_json(result, compact)


@graph.command("conflicts")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s) (repeatable)")
@click.option("--entityId", "entity_id", multiple=True, help="Filter to conflicts touching this entity id (repeatable; comma-splittable)")
@click.option("--entityName", "entity_name", default=None, help="Filter to conflicts touching an entity whose name contains this")
@click.option("--status", type=click.Choice(["open", "resolved", "dismissed", "all"]), default="open", show_default=True)
@compact_option
def graph_conflicts(domain: tuple, entity_id: tuple, entity_name: str | None, status: str, compact: bool) -> None:
    """List materialized Conflict nodes scoped to the given domains."""
    domains = _parse_domains(domain)
    _echo_json(
        graph_query.list_conflicts(domains, entity_ids=_parse_repeatable(entity_id), entity_name=entity_name, status=status),
        compact,
    )


@graph.command("timeline")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s)")
@click.option("--from", "from_", default=None, help="ISO date: only entities with valid_from on or after this")
@click.option("--to", "to", default=None, help="ISO date: only entities with valid_from on or before this")
@compact_option
def graph_timeline(domain: tuple, from_: str | None, to: str | None, compact: bool) -> None:
    """Every entity of an `identity: occasion` class in these domains, ordered by valid_from (undated last).

    Domain-scoped, not entity-scoped (--entityId is gone) — an entity-scoped
    fact history now lives in `query entity-history`.
    """
    domains = _parse_domains(domain)
    _echo_json(graph_query.timeline(domains, from_=from_, to=to), compact)


@graph.command("hierarchy")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityId", "entity_id", default=None, help="Exact id of the root entity")
@click.option("--entityName", "entity_name", default=None, help="Name of the root entity (must resolve to exactly one; otherwise errors listing candidates)")
@click.option("--entityClass", "entity_class", default=None, help="Narrow --entityName resolution to this class")
@click.option("--childOf", "child_of", multiple=True, help="Rel type(s) where (child)-[rel]->(parent) (repeatable; comma-splittable)")
@click.option("--parentOf", "parent_of", multiple=True, help="Rel type(s) where (parent)-[rel]->(child) (repeatable; comma-splittable)")
@click.option("--direction", type=click.Choice(["down", "up"]), default="down", show_default=True, help="down = descendants, up = ancestors (chain of command)")
@click.option("--maxDepth", "max_depth", type=int, default=graph_query.HIERARCHY_DEFAULT_DEPTH, show_default=True, help=f"1-{graph_query.HIERARCHY_MAX_DEPTH}")
@click.option("--limit", type=int, default=graph_query.HIERARCHY_DEFAULT_LIMIT, show_default=True, help=f"Total node budget, max {graph_query.HIERARCHY_MAX_LIMIT}")
@click.option("--nodeClass", "node_class", multiple=True, help="Classes the walk may enter (repeatable; comma-splittable). Default: any :Entity in the selected domains")
@compact_option
@click.argument("question", required=False)
def graph_hierarchy_cmd(
    domain: tuple,
    entity_id: str | None,
    entity_name: str | None,
    entity_class: str | None,
    child_of: tuple,
    parent_of: tuple,
    direction: str,
    max_depth: int,
    limit: int,
    node_class: tuple,
    compact: bool,
    question: str | None,
) -> None:
    """Bounded transitive walk (descendants or ancestors) along chosen rel types.

    Neither --childOf nor --parentOf given means discovery mode: no traversal,
    just the rel_type vocabulary one hop around the root (edge_candidates),
    so you can see which rel types exist and in which direction before
    picking an edge spec.
    """
    domains = _parse_domains(domain)
    try:
        result = graph_query.hierarchy(
            domains,
            entity_id=entity_id,
            entity_name=entity_name,
            entity_class=entity_class,
            child_of=_parse_repeatable(child_of),
            parent_of=_parse_repeatable(parent_of),
            direction=direction,
            max_depth=max_depth,
            limit=limit,
            node_class=_parse_repeatable(node_class),
            question=question,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    result["next"] = hints.join_next(result.get("next"), hints.hierarchy_empty(result, domains, question))
    _echo_json(result, compact)


@query.command("catalogue")
@click.option("--domain", "domain", multiple=True, required=True, help="Domain (repeatable; comma-splittable; rolls up sub-domains)")
@click.option("--part", "part", multiple=True, help="Only this part (repeatable): classes, relations, shapes, types, documents, versions, names, stores, time, health")
@click.option("--names", "names", is_flag=True, help="List the name index (otherwise only its size)")
@compact_option
def query_catalogue(domain: tuple, part: tuple, names: bool, compact: bool) -> None:
    """What the system knows about a domain: classes, relations, documents, names, stores, time, health.

    Each part carries its `source` (memory, disk, live, absent), the graph `generation` it
    was built at and when. `health` is never built here: `absent` until a server or
    `catalogue refresh` has computed it. Read-only.
    """
    from artmind.catalogue import report

    domains = _parse_domains(domain)
    try:
        result = report.catalogue_payload(domains, _parse_repeatable(part), names)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("assets")
@click.option("--domain", "domain", multiple=True, help="Domain (repeatable; comma-splittable). Omit for every domain with a schema")
@click.option("--kind", "kind", multiple=True, help="Only this kind (repeatable): view, topic, insight, summary_set")
@click.option("--like", "like_text", default=None, help="Rank by meaning against this text; each asset carries a `score`")
@click.option("--stale", "only_stale", is_flag=True, help="Only stale assets")
@click.option("--limit", default=50, show_default=True, type=click.IntRange(1))
@compact_option
def query_assets(domain: tuple, kind: tuple, like_text: str | None, only_stale: bool, limit: int,
                 compact: bool) -> None:
    """What a domain already answers: saved views, topic pages, insight findings and summary coverage.

    One record per asset: `title`, `answers` (what it is about), `stale` and why, and `open`,
    the command that reads it. Check here before building an answer from the raw graph.
    Read-only; `--like` embeds the text with the configured embedder.
    """
    from artmind import assets

    domains = _parse_domains(domain) if domain else _get_available_domains()
    kinds = _parse_repeatable(kind)
    try:
        if like_text:
            ranked = [a for a in assets.like(like_text, domains, kinds, k=10_000) if not only_stale or a[0]["stale"]]
            rows = [{**a, "score": round(score, 4)} for a, score in ranked]
            total = len(rows)
            rows = rows[:limit]
        else:
            rows, total = assets.list_assets(domains, kinds, only_stale, limit)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"assets": rows, "rows_total": total, "truncated": total > len(rows)}, compact)


@query.command("domains-overview")
@compact_option
def query_domains_overview(compact: bool) -> None:
    """Per-domain routing summary: doc names/counts, entity counts, top classes."""
    _echo_json(graph_query.domains_overview(), compact)


@query.command("orient")
@click.option("--domain", "domain", multiple=True,
              help="Open these domains (repeatable; comma-splittable; a family root opens its children)")
@compact_option
def query_orient(domain: tuple, compact: bool) -> None:
    """What the corpus is and how it is organised: facts, not a plan.

    Without --domain (peel 1): the corpus and one card per domain — purpose, unit of
    knowledge, voice, how documents are dated, stores, vocabulary, asset counts.
    With --domain (peel 2): classes with definitions, measured types and dated share,
    relation shapes (CLASS -REL-> CLASS), structured tables, saved views, topic pages,
    insights and superseded documents. It never sees the question. A part that could
    not be read is absent and named in `warnings`; `null` means declared absent. Every
    cut is listed in `cuts` with the command that shows the rest. Read-only.
    """
    from artmind import orient as orient_mod
    from artmind import result_store

    payload = orient_mod.domains(_parse_domains(domain)) if domain else orient_mod.corpus()
    with result_store.budget_override("0"):  # orient fits its own budget (spec 2026-11-09 §5.1)
        _echo_json(payload, compact)


@query.command("vector-text")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--topK", "top_k", type=int, default=5, show_default=True, help="Results to return (1-50)")
@click.option("--context", type=click.Choice(["chunk", "passage"]), default="chunk", show_default=True,
              help="Return each hit's parent chunk text, or only the matching passage")
@click.option("--asOf", "as_of", default=None, help="Only rows valid at this date (_valid_from <= asOf < _valid_to; a year or month means its last day). ISO date or 'today'; rows without a real date always shown")
@shape_option
@compact_option
@click.argument("question")
@click.pass_context
def vector_text(ctx: click.Context, domain: tuple, top_k: int, context: str, as_of: str | None,
                shape: str, compact: bool, question: str) -> None:
    """Hybrid search over passages: vector + keyword (RRF), grouped into parent chunks.

    Every row carries its document's title, date (valid_from) and status
    (current or superseded). `--shape brief` implies `--context passage` (an explicit `--context chunk`
    is ignored, with a warning) and returns
    passage rows ({rank, passage_id, chunk_id, text <= 1,200 characters, relevance,
    doc {id, title, domain, date, status}}); a chunk with two or more matching passages
    adds the second-best as `second_passage` (<= 400 characters).
    """
    domains = _parse_domains(domain)
    try:
        result = vector_query.vector_text_search(domains, question, top_k, as_of=as_of,
                                                 context=context, shape=shape)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if (shape == "brief" and context == "chunk"
            and ctx.get_parameter_source("context") == click.core.ParameterSource.COMMANDLINE):
        result["warnings"] = [*(result.get("warnings") or []),
                              "--shape brief uses --context passage; --context chunk was ignored"]
    result["next"] = hints.join_next(result.get("next"), hints.predecessor_next(result))
    # Stronger matches outside the searched domains come first: the rows above may be the wrong set.
    result["next"] = hints.join_next(hints.outside_scope_next(
        result, "vector-text", question, shape=shape,
        options=f"--topK {top_k}" + (f" --asOf {hints.quote(as_of)}" if as_of else "")), result.get("next"))
    _echo_json(result, compact)


@query.command("page")
@click.option("--from", "start", type=click.IntRange(min=0), default=0, show_default=True,
              help="First row to show (0-based)")
@click.option("--rows", "count", type=click.IntRange(min=1), default=None,
              help="Rows to show (default: as many as fit ARTMIND_OUTPUT_BUDGET, else all remaining)")
@compact_option
@click.argument("handle")
def query_page(start: int, count: int | None, compact: bool, handle: str) -> None:
    """Show more rows of a result that ARTMIND_OUTPUT_BUDGET cut (its `handle` and `next` say how).

    Reads only <run folder>/logs/results/, where the full result was stored for 24 hours.
    """
    from artmind import result_store

    try:
        stored = result_store.load(LOGS_DIR / "results", handle)
    except result_store.BudgetError as exc:
        raise click.ClickException(str(exc)) from exc
    key = result_store.list_key(stored, LIST_KEY.get(str(stored.get("command") or "")))
    if key is None:
        raise click.ClickException(f"stored result {handle} has no list to page")
    rows = stored[key]
    end = len(rows) if count is None else min(len(rows), start + count)
    page = {k: v for k, v in stored.items() if k not in ("truncated", "rows_shown", "handle")}
    page[key] = rows[start:end]
    page["rows_total"] = len(rows)
    page["rows_from"] = start
    page["rows_shown"] = len(page[key])
    page["truncated"] = end < len(rows)
    page["next"] = f"artmind query page {handle} --from {end}" if end < len(rows) else None
    page["warnings"] = []
    # A page is itself budgeted; its own cut carries a new handle.
    _echo_json(page, compact)


@query.command("find")
@click.option("--top", type=click.IntRange(1, 20), default=8, show_default=True, help="Passages returned")
@click.option("--perDoc", "per_doc", type=click.IntRange(1, 5), default=3, show_default=True,
              help="At most this many passages from one document")
@compact_option
@click.argument("handle")
@click.argument("part")
def query_find(top: int, per_doc: int, compact: bool, handle: str, part: str) -> None:
    """One part of the question, searched in every passage of a survey's documents.

    HANDLE is the `handle` of a `query survey --shape brief` result (kept 24 hours); PART is
    one part of the question in the corpus's words (a code, an amount, a role, a deadline).
    Every passage of the survey's listed documents is ranked for the part (meaning and exact
    words; a passage holding the part's code or figure first), whether or not it matched the
    survey's question. Read-only, no LLM. Rows are passages with `matched` terms and `doc`.
    """
    from artmind import find, result_store

    try:
        stored = result_store.load(LOGS_DIR / "results", handle)
    except result_store.BudgetError as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        result = find.find(stored, handle, part, top=top, per_doc=per_doc)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("survey")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--topDocs", "top_docs", type=click.IntRange(1, 50), default=None, show_default=False,
              help="Documents to return (default 50 for --shape brief, 10 for full; overridden by ARTMIND_SURVEY_TOP_DOCS)")
@click.option("--passages", type=click.IntRange(1, 8), default=1, show_default=True,
              help="Best passages shown per document")
@shape_option
@click.option("--passageDocs", "passage_docs", type=click.IntRange(0, 10), default=3, show_default=True,
              help="--shape brief: documents that get their best passage at least (plus any within 0.03 relevance of the top)")
@click.option("--gistDocs", "gist_docs", type=click.IntRange(0, 50), default=10, show_default=True,
              help="--shape brief: documents that get a gist row at least (more while ARTMIND_OUTPUT_BUDGET allows)")
@click.option("--expand", "expand", multiple=True,
              help="Passage rows for these document ids (repeatable; comma-splittable) under the same question, no re-ranking")
@click.option("--by", "by", type=click.Choice(["year", "month"]), default=None,
              help="One group per period of the document date (`periods`, with keyword `hits` over the whole index); ignores --topDocs, max 50 documents")
@click.option("--perPeriod", "per_period", type=click.IntRange(1, 5), default=2, show_default=True,
              help="--by: best documents kept per period")
@click.option("--from", "date_from", default=None, help="YYYY-MM-DD: only documents dated on or after this (all legs, before fusion)")
@click.option("--to", "date_to", default=None, help="YYYY-MM-DD: only documents dated on or before this")
@compact_option
@click.argument("question")
def query_survey(domain: tuple, top_docs: int | None, passages: int, shape: str, passage_docs: int,
                 gist_docs: int, expand: tuple, by: str | None, per_period: int, date_from: str | None,
                 date_to: str | None, compact: bool, question: str) -> None:
    """Documents for a question that spans documents: document summaries, chunk summaries and passages, fused.

    Each document comes with its summary, its best passages and its best chunk summary;
    `coverage` says how many documents have a keyword hit in scope and how many the
    payload shows evidence for. Use vector-text when one passage could answer the question.

    Every document carries `title`, `date` (valid_from) and `status` (current or
    superseded). `--shape brief` lists every document, showing a passage row (best
    passage), a gist row (one verbatim sentence chosen for the question, with
    `gist_source` and `matched` terms) or a line row, by relevance within
    ARTMIND_OUTPUT_BUDGET; `--passageDocs` / `--gistDocs` set the floors.
    `--expand <doc_id,...>` returns passage rows for the named documents.

    Default number of documents returned is 50 for `--shape brief` and 10 for full; set
    ARTMIND_SURVEY_TOP_DOCS (1-50) to change both per vault.  Set ARTMIND_SURVEY_LEG_WEIGHTS (e.g. D=1,C=1,P=1)
    to adjust how the D (document summaries), C (chunk summaries) and P (passages) legs
    are weighted when fusing.
    """
    from artmind import survey

    if top_docs is None:
        top_docs = _resolve_survey_top_docs(shape)
    domains = _parse_domains(domain)
    try:
        result = survey.survey_search(domains, question, top_docs=top_docs, passages=passages,
                                      shape=shape, passage_docs=passage_docs,
                                      gist_docs=gist_docs, expand=_parse_repeatable(expand),
                                      by=by, per_period=per_period, date_from=date_from, date_to=date_to)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    result["next"] = hints.join_next(result.get("next"), hints.predecessor_next(result))
    result["next"] = hints.join_next(hints.outside_scope_next(result, "survey", question, shape=shape),
                                     result.get("next"))
    result["next"] = hints.join_next(result.get("next"), hints.survey_plan_next(result, _plans_in_scope(domains),
                                                                               question))
    if shape == "brief" and not expand and result.get("documents"):
        _store_survey_handle(result)
    _echo_json(result, compact)


def _store_survey_handle(result: dict) -> None:
    """A brief survey's whole payload under a handle, for `query find` (spec 2026-11-12 find §2).

    Stored whether or not `_echo_json` later cuts it; a cut stores its own copy too. A store
    failure leaves the survey as it was, with a warning."""
    from artmind import result_store

    try:
        result["handle"] = result_store.store(
            LOGS_DIR / "results", {**result, "command": "query survey"},
            lambda p: json.dumps(p, ensure_ascii=False, default=str, separators=(",", ":")))
    except OSError as exc:
        result["warnings"] = [*(result.get("warnings") or []), f"no handle for query find: {exc}"]


def _plans_in_scope(domains) -> list:
    """(slug, topic, subjects) of every valid topic plan over `domains`; [] when unreadable."""
    from artmind.topics import plan_store

    try:
        plans, _ = plan_store.list_plans(list(domains))
    except Exception:
        return []
    return [(p.spec.slug, p.spec.topic, list(p.spec.subjects)) for p in plans]


def _identity_schema(domains) -> dict:
    """The queried domains' classes, merged (the first declaration wins), for the identity
    gates (spec 2026-11-15 §5.3)."""
    from artmind.schema_validate import family_schema

    types: dict = {}
    for name in domains:
        for cls, decl in (family_schema(name, schemas_dir=DOMAIN_SCHEMAS_DIR).get("entity_types") or {}).items():
            types.setdefault(cls, decl)
    return {"entity_types": types}


@query.command("entity-resolve")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--topK", "top_k", type=int, default=5, show_default=True)
@compact_option
@click.argument("reference")
def query_entity_resolve(domain: tuple, top_k: int, compact: bool, reference: str) -> None:
    """Resolve a name fragment or description to canonical graph entities (exact name first, then fulltext + vector via RRF)."""
    from artmind import identity

    domains = _parse_domains(domain)
    person = identity.first_person(reference)
    narrator, extra_warnings = identity.narrator_for(domains) if person else (None, [])
    lookup = narrator["name"] if narrator and person == "whole" else reference
    try:
        result = vector_query.entity_resolve(domains, lookup, top_k)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    warnings = list(extra_warnings)
    if narrator:
        result["narrator"] = {"name": narrator["name"], "entity_class": narrator["entity_class"]}
        if person == "whole":
            names = identity.narrator_names(narrator)
            for row in result.get("rows", []):
                if identity.normalise((row.get("entity") or {}).get("name")) in names:
                    row["matched_by"] = [*(row.get("matched_by") or []), "narrator"]
    twins = identity.twin_groups(result.get("rows", []), schema=_identity_schema(domains))
    if twins:
        result["twins"] = twins
        warnings += [identity.twin_warning(g) for g in twins]
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
    _echo_json(result, compact)


@query.command("chunks")
@click.option("--domain", "domain", multiple=True, help="Scope the lookup to this domain (repeatable; comma-splittable). Optional: without it the ids are looked up in every domain and the output's domains come from the chunks")
@click.option("--idList", "id_list", multiple=True, required=True, help="Exact chunk id (repeatable; comma-splittable)")
@click.option("--expand", type=int, default=0, show_default=True, help="Also return up to N adjacent chunks per hit (same document)")
@click.option("--asOf", "as_of", default=None, help="Only rows valid at this date (_valid_from <= asOf < _valid_to; a year or month means its last day). ISO date or 'today'; rows without a real date always shown")
@shape_option
@compact_option
def query_chunks(domain: tuple, id_list: tuple, expand: int, as_of: str | None, shape: str, compact: bool) -> None:
    """Fetch chunk text by exact id (the doc_sources / evidence ids other commands return).

    `--shape brief` rows are {chunk, doc {id, title, domain, date, status}}; full rows
    keep every key and their `document` gains `title`, `date` and `status`.
    """
    domains = _parse_domains(domain) if domain else None
    try:
        result = graph_query.chunks_by_id(domains, _parse_repeatable(id_list), expand=expand, as_of=as_of,
                                          shape=shape)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("entity-context")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityId", "entity_id", required=True, help="Exact entity id (from entity-resolve)")
@click.option("--includeChunks", "include_chunks", type=int, default=5, show_default=True, help="Source chunks returned with full text (rest as ids)")
@click.option("--query", "query_text", default=None, help="The question being answered: ranks chunks and connections by similarity to it")
@click.option("--relType", "rel_types", multiple=True, help="Only return connections of this rel_type (repeatable; comma-splittable). connection_summary still covers all")
@click.option("--maxConnections", "max_connections", type=int, default=graph_query.ENTITY_CONTEXT_MAX_CONNECTIONS, show_default=True, help="Connections returned (connection_summary counts every edge)")
@click.option("--maxListItems", "max_list_items", type=int, default=graph_query.ENTITY_CONTEXT_MAX_LIST_ITEMS, show_default=True, help="Newest items kept per list property (full lengths in truncated_properties)")
@click.argument("question", required=False)
@shape_option
@compact_option
def query_entity_context(
    question: str | None,
    domain: tuple,
    entity_id: str,
    include_chunks: int,
    query_text: str | None,
    rel_types: tuple,
    max_connections: int,
    max_list_items: int,
    shape: str,
    compact: bool,
) -> None:
    """Entity properties + one-hop relationships + source chunk text in one call.

    `--shape brief` shortens the row: source chunks become passage rows ({rank, chunk_id,
    text <= 1,200 characters, doc {...}}), the entity a one-line {id, name, class, description},
    connections id/name/class lines, the connection summary one string per type and direction,
    `more_chunks` and `source_documents` id + title lines; every total is kept. In full shape
    each chunk's `document` gains `title`, `date`, `status`.

    Bounded for hub entities: every edge is counted in connection_summary, but
    only the top --maxConnections are listed. Pass --query with the question to
    rank chunks and connections by relevance, and --relType to drill into one
    kind of relationship. A positional QUESTION does the same as --query (--query wins
    when both are given). A row whose connections, chunks or list properties were cut
    carries `cut` (what was shown of how many) and `hub: true`.
    """
    domains = _parse_domains(domain)
    warnings: list[str] = []
    if question and query_text:
        warnings.append("both --query and a QUESTION were given; using --query")
    elif question:
        query_text = question
    rel_type_list = [t.strip() for value in rel_types for t in value.split(",") if t.strip()]
    try:
        result = graph_query.entity_context(
            domains,
            entity_id,
            include_chunks=include_chunks,
            query=query_text,
            rel_types=rel_type_list,
            max_connections=max_connections,
            max_list_items=max_list_items,
            shape=shape,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    rows = result.get("rows") or []
    for row in rows:
        cut = graph_query.entity_context_cut(row, max_connections)
        if cut:
            row["cut"] = cut
            row["hub"] = True
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
    if len(rows) == 1:
        # Signposts that act on this result come first; the generic shape hint the
        # backend sets ("rerun with --shape full") goes last, so it is not read first.
        extra = hints.join_next(hints.join_next(
            hints.entity_context_cut(rows[0], domains, max_connections),
            hints.entity_context_evidence_cut(rows[0], domains)),
            hints.entity_context_thin(rows[0], domains),
        )
        result["next"] = hints.join_next(extra, result.get("next"))
    _echo_json(result, compact)


@query.command("entity-history")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--entityId", "entity_id", default=None, help="Exact entity id (from entity-resolve / entity-context); finds nothing once the entity has no current observations left")
@click.option("--key", "key", default=None, help="Aggregate key name|CLASS|domain (as entity-resolve and history rows show it); works whether or not the entity still exists")
@click.option("--name", "name", default=None, help="Entity name, matched against the key's normalized name part and the extracted name; works whether or not the entity still exists")
@click.option("--entityClass", "entity_class", default=None, help="With --name: only observations of this entity class")
@click.option("--asOf", "as_of", default=None, help="A point in valid time: facts whose own date window contains this date (_valid_from <= asOf < _valid_to; a year or month means its last day). ISO date or 'today'; facts without a real date always shown")
@click.option("--knownAsOf", "known_as_of", default=None, help="Read what the graph held at this point in record time: content recorded by then and not yet retired (an ISO date means the end of that local day; a datetime without a zone is local; or 'today'/'now'). Each row's status is as of that moment")
@click.option("--property", "property_", default=None, help="Narrow to one property's value at each point instead of the full observation")
@compact_option
def query_entity_history(
    domain: tuple,
    entity_id: str | None,
    key: str | None,
    name: str | None,
    entity_class: str | None,
    as_of: str | None,
    known_as_of: str | None,
    property_: str | None,
    compact: bool,
) -> None:
    """Every observation behind one entity, ordered by fact-level valid time.

    Spans both current and history observations (a retired document's, or
    what a re-ingest no longer states); each row's `status` says which —
    "what was this worth at time T", not "what does the entity say now"
    (that's `entity-context`, which only ever sees current observations).
    Pass exactly one of --entityId, --key or --name. An entity whose every
    observation was demoted (e.g. a misspelled name a corrected note no
    longer states) is gone from the projection: reach it with --key or --name.
    """
    domains = _parse_domains(domain)
    try:
        result = graph_query.entity_history(
            domains, entity_id, as_of=as_of, property=property_,
            key=key, name=name, entity_class=entity_class, known_as_of=known_as_of,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("happenings")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--match", "match", required=True, help="What happened, in the corpus's words (name, alias or type)")
@click.option("--entityClass", "entity_class", default=None, help="Only this occasion class")
@click.option("--from", "from_", default=None, help="On or after this date (YYYY[-MM[-DD]])")
@click.option("--to", "to", default=None,
              help="On or before this date (YYYY[-MM[-DD]]; a year or month means its last day)")
@click.option("--by", type=click.Choice(["year", "month"]), default=None, help="Group rows by period")
@click.option("--with", "with_id", default=None, help="Only happenings linked to this entity id")
@click.option("--limit", type=click.IntRange(1, 1000), default=200, show_default=True)
@click.option("--inferred", is_flag=True, default=False,
              help="Also include inferred happenings and inferred participant/place edges "
                   "(default: stated only)")
@shape_option
@compact_option
def query_happenings(domain: tuple, match: str, entity_class: str | None, from_: str | None, to: str | None,
                     by: str | None, with_id: str | None, limit: int, inferred: bool, shape: str,
                     compact: bool) -> None:
    """Every dated happening (an `identity: occasion` class) matching a term: one row per
    occasion with its date, class, type, participants, places and chunk ids.

    Answers "every year", "how many times", "when did X happen". Matches the term against
    happening names and aliases (and an equal `type`), plus their same-as group. Undated
    happenings sort last and never fall inside a --from/--to window. `coverage` counts
    documents whose text matches; when it exceeds the documents in the rows, `next` names a survey.
    Stated happenings and edges only; `--inferred` adds the inferred ones (each row's `derivation` says which).
    """
    from artmind import brief
    from artmind.temporal import parse_iso

    domains = _parse_domains(domain)
    try:
        start = None
        if from_:
            start = parse_iso(from_) if graph_query._ASOF_RE.match(from_.strip()) else None
            if start is None:
                raise ValueError(f"--from must be an ISO date (YYYY[-MM[-DD]]); got {from_!r}")
        end = graph_query.resolve_as_of(to)
        result = graph_query.happenings(domains, match, entity_class=entity_class, from_=start, to=end,
                                        by=by, with_id=with_id, limit=limit, inferred=inferred)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if shape == "brief":
        result["rows"] = [brief.happening_row(row) for row in result.get("rows") or []]
    _echo_json(result, compact)


@query.command("document-history")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--documentName", "document_name", required=True, help="Document name (case-insensitive; a missing extension is matched when exactly one document fits), vault path, or document id")
@click.option("--knownAsOf", "known_as_of", default=None, help="Read what the graph held at this point in record time: content recorded by then and not yet retired (an ISO date means the end of that local day; a datetime without a zone is local; or 'today'/'now'). Status and retired are as of that moment")
@compact_option
def query_document_history(domain: tuple, document_name: str, known_as_of: str | None, compact: bool) -> None:
    """What a document's ingested versions asserted: current vs history observations.

    A re-ingest demotes facts the new version no longer states to history
    (with the doc_version that last asserted them); `dropped_keys` lists
    those entities. Chunk text is not versioned — earlier text lives only in
    the vault's git history.

    A name missing its extension is matched when exactly one document fits
    (`matched_name` plus a warning); a miss returns `closest` names and a
    `next` command to run with one of them.
    """
    domains = _parse_domains(domain)
    try:
        result = graph_query.document_history(domains, document_name, known_as_of=known_as_of)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("part")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--document", "document", required=True, help="Document name (case-insensitive; a missing extension is matched when exactly one document fits), vault path, or document id")
@click.option("--number", "number", default=None, help="Clause or section number, e.g. 12.3")
@click.option("--path", "path", default=None, help="Section path fragment, e.g. 'Cap on Liability' (case-insensitive)")
@compact_option
def query_part(domain: tuple, document: str, number: str | None, path: str | None, compact: bool) -> None:
    """A clause, section, step or row of one document, by number or path.

    Returns the document's passages in that section as `rows`, in order. Each row's `text` has
    the overlap with the previous one removed, so concatenating the rows' text gives the section.
    `--number 12` returns passages that start in 12 (or in 12.1, 12.3.1 ...) or contain its
    start, so it may include the tail of clause 11. A superseded or retired document is still
    read (`document.status`). A section that
    continues into a later chunk is found by `--path` (it also matches the chunk's header
    path), but `--number` only sees passages that carry the number (until parts, plan P5).
    Passages carry their section from the structure tree; passages cut before
    structure-aware splitting carry none until `artmind ingest embed-passages` re-cuts them.
    A superseded document is flagged (`document.status`) with a `next` for its successor;
    an unknown or ambiguous name returns `closest` / `candidates` and a runnable `next`.
    When the domain extracted parts, `part` names the clause (class, type, family, measures, members,
    `cites` / `cited_by`, `versions`) and the rows hold only its text.
    """
    domains = _parse_domains(domain)
    try:
        result = graph_query.part_passages(domains, document, number=number, path=path)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.command("text2sql")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s) to scope (repeatable; comma-splittable)")
@click.option("--asOf", "as_of", default=None, help="Only rows in force by this date (valid_from <= asOf; valid_to is rarely set, so this is a floor, not a point-in-time snapshot). ISO date or 'today'; rows without temporal history always shown")
@dry_run_option("Generate SQL without executing it")
@compact_option
@click.argument("question")
def query_text2sql(domain: tuple, as_of: str | None, dry_run: bool, compact: bool, question: str) -> None:
    """Natural language to read-only DuckDB SQL against the structured store, then execute it."""
    domains = _parse_domains(domain)
    try:
        result = text2sql.execute_text2sql(question, domains, dry_run=dry_run, as_of=as_of)
    except ValueError as exc:
        raise click.ClickException(
            str(exc) + hints.text2_failure("text2sql", domains, question, dry_run)
        ) from exc
    if not dry_run:
        result["next"] = hints.join_next(result.get("next"), hints.text2sql_empty(result, domains, question))
        mart_next = hints.text2sql_mart(result, domains, question)
        if mart_next:
            result["warnings"] = [*(result.get("warnings") or []), hints.MART_LOWER_BOUND]
            result["next"] = hints.join_next(result.get("next"), mart_next)
    if dry_run:
        as_of_arg = f" --asOf {shlex.quote(as_of)}" if as_of else ""
        result["next"] = (
            f"artmind query text2sql --domain {shlex.quote(','.join(domains))}{as_of_arg} "
            f"{shlex.quote(question)} --compact"
        )
    _echo_json(result, compact)


@query.command("resolve-key")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--column", "column", default=None, help="Scope matching to this column's profiled values (omit to resolve against the graph only)")
@click.option("--table", "table", default=None, help="Table containing --column, if ambiguous across tables (optional)")
@click.option("--topK", "top_k", type=int, default=5, show_default=True)
@compact_option
@click.argument("phrase")
def query_resolve_key(domain: tuple, column: str | None, table: str | None, top_k: int, compact: bool, phrase: str) -> None:
    """Resolve a free-text value to a canonical column value and/or graph entity."""
    domains = _parse_domains(domain)
    try:
        result = resolve_key.resolve_key(phrase, domains, column=column, table=table, top_k=top_k)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    result["next"] = hints.join_next(result.get("next"), hints.resolve_key_empty(result, domains, phrase, top_k))
    _echo_json(result, compact)


# ── artmind query views / artmind views (kg_views) ─────────────────────────────


def _view_summary(loaded: views_store.LoadedView) -> dict:
    spec = loaded.spec
    params = {}
    for name, pspec in spec.params.items():
        entry = {"type": pspec.type, "required": pspec.required, "description": pspec.description}
        if pspec.entity_class:
            entry["entity_class"] = pspec.entity_class
        params[name] = entry
    return {
        "name": spec.name,
        "version": spec.version,
        "domains": list(spec.domains),
        "summary": spec.summary,
        "examples": list(spec.examples),
        "params": params,
        "presentation_format": spec.presentation.format,
    }


@query.group("views")
def query_views() -> None:
    """Saved, parameterised graph queries ("views"): list the catalogue, show one, run one.

    A view is a reviewed read-only Cypher query plus agent guidance, authored with
    `artmind views` and stored with the domain schemas. `list` once per domain per
    conversation; if a view fits the question, `show` it, then `run` it.
    """
    pass


@query_views.command("list")
@click.option("--domain", "domain", multiple=True, help="Only views for this domain family (repeatable; comma-splittable). Default: all views")
@compact_option
def query_views_list(domain: tuple, compact: bool) -> None:
    """The view catalogue: name, summary, example questions, parameters. Invalid views are reported, not hidden."""
    domains = _parse_domains(domain) if domain else None
    loaded, invalid = views_store.list_views(domains)
    _echo_json({"views": [_view_summary(v) for v in loaded], "invalid": invalid}, compact)


@query_views.command("show")
@compact_option
@click.argument("name")
def query_views_show(compact: bool, name: str) -> None:
    """The full view.yaml plus the view's SKILL.md guidance (read it before running the view)."""
    try:
        loaded = views_store.load_view(name)
    except ViewError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"view": loaded.spec.to_dict(), "skill_md": loaded.skill_md}, compact)


@query_views.command("run")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to query (repeatable; comma-splittable)")
@click.option("--param", "params", multiple=True, help="name=value (repeatable). Entity params take a name, or @<_id> to skip resolution; list params are comma-separated")
@click.option("--render", "render", type=click.Choice(["markdown"]), default=None, help="Also return `rendered`: deterministic markdown per the view's presentation")
@compact_option
@click.argument("name")
def query_views_run(domain: tuple, params: tuple, render: str | None, compact: bool, name: str) -> None:
    """Run a saved view. status is ok | needs_disambiguation (ask the user, rerun with @<_id>) | no_match."""
    domains = _parse_domains(domain)
    try:
        loaded = views_store.load_view(name)
        result = views_runner.run_view(
            loaded.spec, domains, views_params.parse_param_args(params), render=render == "markdown"
        )
    except ViewError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@query.group("insights")
def query_insights() -> None:
    """Unprompted findings from the latest insights snapshot: what changed, trends, circles, associations.

    Read-only and fast (no graph query): `list` the top findings for a domain, `show` one with its
    evidence. Ground every named subject with `query entity-context` using its _id. Snapshots are
    written by `artmind insights refresh`; `as_of` says how fresh they are.
    """
    pass


@query_insights.command("list")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@click.option("--detector", default=None, help="Only this detector (e.g. outcome_lift, transitions)")
@click.option("--kind", type=click.Choice(["corpus", "health"]), default=None)
@click.option("--new", "only_new", is_flag=True, help="Only what changed since the previous run")
@click.option("--limit", default=25, show_default=True, type=click.IntRange(1))
@compact_option
def query_insights_list(domain: tuple, detector: str | None, kind: str | None, only_new: bool, limit: int,
                        compact: bool) -> None:
    """Top findings by score, with captions and the subjects' _ids for grounding."""
    from artmind.insights.listing import circle_summary, finding_summary, list_findings

    name = _one_domain(domain)
    run = _latest_insights(name)
    items = list_findings(run, detector=detector, kind=kind, only_new=only_new)
    _echo_json({"domain": name, "as_of": run.as_of, "created_at": run.created_at,
                "circles": [circle_summary(c) for c in run.circles],
                "findings": [finding_summary(f) for f in items[:limit]],
                "rows_total": len(items), "truncated": len(items) > limit}, compact)


@query_insights.command("show")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@shape_option
@compact_option
@click.argument("key")
def query_insights_show(domain: tuple, shape: str, compact: bool, key: str) -> None:
    """One finding with its full stats and card (the evidence behind a caption).

    `--shape brief`: key, detector, kind, score, title, subject ids, scalar stats and counts of
    the stats/card lists (no narration, samples or card body).
    """
    name = _one_domain(domain)
    run = _latest_insights(name)
    match = next((f for f in run.findings if f.key == key), None)
    if match is None:
        raise click.ClickException(f"no finding {key!r} in the latest {name} snapshot")
    if shape == "brief":
        from artmind import brief

        _echo_json({"domain": name, "as_of": run.as_of, "created_at": run.created_at,
                    "finding": brief.finding_row(match.to_dict()),
                    "next": f"the full stats and card: artmind query insights show --domain {name} {key} --shape full"},
                   compact)
        return
    _echo_json({"domain": name, "as_of": run.as_of, "created_at": run.created_at, "finding": match.to_dict()}, compact)


def read_session_for_topics():
    """The read session `query topics` checks staleness with (patched in tests)."""
    from artmind.graph_query import read_session

    return read_session()


def _topic_pages(out: "Path | None"):
    from artmind.topics import store

    try:
        directory = store.topics_dir(out)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    return directory, store.list_pages(directory)


def _page_reasons(pages) -> dict:
    from artmind.topics import stale

    if not pages:
        return {}
    with read_session_for_topics() as session:
        return stale.staleness(pages, session)


@query.group("topics")
def query_topics() -> None:
    """Saved topic plans (read-only, no LLM): `plan` shows one (or `--list`), `run` runs it live.

    A topic plan is a reviewed retrieval program for an overview or trend question: its
    subjects, its slices (per year or month, per child domain) and how many documents each
    cell reads. `run` runs one survey per cell and returns brief rows grouped by cell; each
    row is ordinary survey evidence, cited as such. Plans are built with `artmind topic build`.
    """
    pass


def _plan_error(exc) -> "click.ClickException":
    return click.ClickException(str(exc))


@query_topics.command("plan")
@click.option("--list", "list_all", is_flag=True, help="Every plan in scope (slug, topic, subjects, freshness)")
@click.option("--domain", "domain", multiple=True, help="--list: only plans over this domain (repeatable; comma-splittable)")
@compact_option
@click.argument("slug", required=False)
def query_topics_plan(list_all: bool, domain: tuple, compact: bool, slug: "str | None") -> None:
    """One topic plan: plan.yaml, its SKILL.md, its `freshness` and, per cell, `matching` at build vs now.

    `freshness.status` is fresh (no domain generation moved since the build), stale (new
    matching documents, changed or retired sources, a grown cell, or an edited plan) or
    unknown (graph unreachable). No LLM."""
    from artmind.topics import plan_store
    from artmind.topics import run as topic_run
    from artmind.topics.plan import PlanError

    if bool(slug) == bool(list_all):
        raise click.UsageError("give SLUG or --list")
    if list_all:
        plans, invalid = plan_store.list_plans(_parse_domains(domain) if domain else None)
        _echo_json(topic_run.list_payload(plans, invalid), compact)
        return
    try:
        _echo_json(topic_run.plan_payload(plan_store.load_plan(slug)), compact)
    except PlanError as exc:
        raise _plan_error(exc) from exc


@query_topics.command("run")
@click.option("--subject", "subject", type=int, default=None, help="Only this subject (1-based, as `plan` lists them)")
@click.option("--cell", "cell", default=None, help="Only cells of this period (e.g. 2023) or domain, or one cell label")
@click.option("--shape", type=click.Choice(["brief", "full"]), default="full", show_default=True,
              help="brief: one passage per document, cut; full: up to 3 passages and the summary")
@compact_option
@click.argument("slug")
def query_topics_run(subject: "int | None", cell: "str | None", shape: str, compact: bool, slug: str) -> None:
    """Run a topic plan's surveys live: one per cell, each row naming its cell (no LLM).

    `cells` lists every cell with `matching` (keyword-matching documents), `take` and
    `taken`; a cell with more matches than it shows is `partial`. A document found by
    several cells is shown under its first and listed (`seen_in`) under the others. Rows
    come by rank across cells (every cell's best first), so a cut over ARTMIND_OUTPUT_BUDGET
    keeps the top of every cell; `artmind query page <handle>` reads on.
    """
    from artmind.topics import plan_store
    from artmind.topics import run as topic_run
    from artmind.topics.plan import PlanError

    try:
        result = topic_run.run_plan(plan_store.load_plan(slug), subject=subject, cell=cell, shape=shape)
    except (PlanError, ValueError) as exc:
        raise _plan_error(exc) from exc
    _echo_json(result, compact)


def _stale_page_summary(page, reasons: list) -> dict:
    from artmind.topics import stale

    return stale.page_summary(page, reasons)


@cli.group("views")
def views_group() -> None:
    """Author saved graph views: validate, test against the live graph, save, delete.

    Drafts are plain folders holding view.yaml + SKILL.md (use `--path`). Read and run
    saved views with `artmind query views`. Use the artmind-create-view skill for the
    guided draft -> test -> approve -> save loop.
    """
    pass


def _validate_folder(folder: Path) -> dict:
    try:
        loaded = views_store.load_view_dir(folder)
    except (ViewError, OSError, UnicodeDecodeError) as exc:
        return {"name": folder.name, "path": str(folder), "valid": False, "error": str(exc)}
    from artmind.kg_views import lint as views_lint

    result = {"name": loaded.spec.name, "path": str(folder), "valid": True, "version": loaded.spec.version}
    result["warnings"] = views_lint.view_warnings(loaded.spec.cypher, loaded.spec.domains)
    return result


@views_group.command("validate")
@click.option("--path", "path", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None, help="A draft folder (view.yaml + SKILL.md) instead of a saved view")
@compact_option
@click.argument("name", required=False)
def views_validate(path: Path | None, compact: bool, name: str | None) -> None:
    """Static checks only (no Neo4j). With no NAME/--path, validates every saved view. Exit 1 if any fails."""
    if name and path:
        raise click.UsageError("give NAME or --path, not both")
    if path:
        folders = [path]
    elif name:
        try:
            views_store.check_name(name)
        except ViewError as exc:
            raise click.ClickException(str(exc)) from exc
        folders = [views_store.views_dir() / name]
    else:
        folders = views_store.view_folders()
    results = [_validate_folder(f) for f in folders]
    flagged = [f"{r['name']}: {w}" for r in results for w in r.get("warnings", [])]
    _echo_json({"results": results, "warnings": flagged}, compact)
    if not all(r["valid"] for r in results):
        raise click.exceptions.Exit(1)


@views_group.command("test")
@click.option("--path", "path", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path), help="Draft folder")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain to run against (repeatable; comma-splittable)")
@click.option("--param", "params", multiple=True, help="name=value (repeatable)")
@compact_option
def views_test(path: Path, domain: tuple, params: tuple, compact: bool) -> None:
    """Validate a draft, run it live, and show rows, rendered markdown and the EXPLAIN plan. Writes nothing."""
    domains = _parse_domains(domain)
    try:
        loaded = views_store.load_view_dir(path)
        result = views_runner.run_view(
            loaded.spec, domains, views_params.parse_param_args(params), render=True, explain=True
        )
    except (ViewError, OSError, UnicodeDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    warnings = []
    status = result["status"]
    if status == "needs_disambiguation":
        p = result.get("param")
        warnings.append(
            f"entity param '{p}' is ambiguous: pick an _id from candidates and rerun with --param {p}=@<_id>"
        )
    elif status == "no_match":
        p, text = result.get("param"), result.get("input")
        names = [s.get("name") or s.get("_id") for s in result.get("suggestions") or []]
        msg = f"entity param '{p}' matched nothing for '{text}'"
        if names:
            msg += f"; closest: {', '.join(names)} (rerun with --param {p}=@<_id> if one is right)"
        warnings.append(msg)
    elif result["rows_total"] == 0:
        warnings.append("zero rows: check class names, rel_type literals (upper-case) and the parameter values")
    from artmind.kg_views import lint as views_lint

    warnings.extend(views_lint.view_warnings(loaded.spec.cypher, domains))
    if result.get("truncated"):
        warnings.append(f"result truncated to max_rows={loaded.spec.max_rows} of {result['rows_total']}")
    _echo_json({**result, "warnings": warnings}, compact)


@views_group.command("save")
@click.option("--path", "path", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path), help="Draft folder")
@dry_run_option("Run every check and report the effect; save nothing")
@compact_option
def views_save(path: Path, compact: bool, dry_run: bool) -> None:
    """Validate a draft and copy it into the views directory. A changed query needs a higher `version` (no --force)."""
    try:
        result = views_store.save_view(path, dry_run=dry_run)
        from artmind.kg_views import lint as views_lint

        draft = views_store.load_view_dir(path)
        result = {**result, "warnings": views_lint.view_warnings(draft.spec.cypher, draft.spec.domains)}
    except ViewError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@views_group.command("delete")
@dry_run_option("Report which view would be deleted; delete nothing")
@compact_option
@click.argument("name")
def views_delete(compact: bool, name: str, dry_run: bool) -> None:
    """Delete a saved view folder."""
    try:
        result = views_store.delete_view(name, dry_run=dry_run)
    except ViewError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


# ── artmind preprocess ─────────────────────────────────────────────────────────


@cli.group("preprocess")
def preprocess_group() -> None:
    """Preprocess recipes and learned name corrections (spec 2026-12-05).

    A recipe (`<ARTMIND_HOME>/domains/preprocess/<name>/`: preprocess.yaml + one prompt file per
    LLM step) prepares a converted binary's text before it is versioned and extracted; a domain
    schema binds it per source type (`preprocess: {audio: NAME}`). Author with `validate`,
    `test` and `save` (the artmind-create-preprocess skill guides it). `names` reviews the name
    proposals the `names` step records; an approved correction applies to every later
    conversion, and `artmind ingest preprocess` applies it to earlier ones.
    """
    pass


def _load_recipe_arg(name: str | None, path: Path | None):
    from artmind.preprocess import store as recipe_store

    if bool(name) == bool(path):
        raise click.UsageError("give NAME or --path, not both and not neither")
    return recipe_store.load_recipe_dir(path) if path else recipe_store.load_recipe(name)


@preprocess_group.command("validate")
@click.option("--path", "path", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="A draft folder (preprocess.yaml + prompt files) instead of a saved recipe")
@compact_option
@click.argument("name", required=False)
def preprocess_validate(path: Path | None, compact: bool, name: str | None) -> None:
    """Static checks: structure, step kinds, prompt files, `applies_to`, version guard. With no
    NAME/--path, validates every saved recipe. Exit 1 if any fails."""
    from artmind.preprocess import store as recipe_store
    from artmind.preprocess.model import RecipeError

    if name and path:
        raise click.UsageError("give NAME or --path, not both")
    if path:
        folders = [path]
    elif name:
        try:
            recipe_store.check_name(name)
        except RecipeError as exc:
            raise click.ClickException(str(exc)) from exc
        folders = [recipe_store.recipes_dir() / name]
    else:
        folders = recipe_store.recipe_folders()
    results = []
    for folder in folders:
        try:
            loaded = recipe_store.load_recipe_dir(folder)
        except (RecipeError, OSError) as exc:
            results.append({"name": folder.name, "path": str(folder), "valid": False, "error": str(exc)})
            continue
        results.append({"name": loaded.spec.name, "path": str(folder), "valid": True, "version": loaded.spec.version,
                        "applies_to": list(loaded.spec.applies_to), "steps": [s.id for s in loaded.spec.steps]})
    _echo_json({"results": results}, compact)
    if not all(r["valid"] for r in results):
        raise click.exceptions.Exit(1)


@preprocess_group.command("test")
@click.option("--path", "path", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="A draft folder instead of a saved recipe")
@click.option("--file", "file", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="A converted source (its kept raw text is used) or a .md file taken as raw text")
@click.option("--domain", "domain", required=True, help="Domain whose corrections, narrator and names the names step uses")
@click.option("--showText", "show_text", is_flag=True, help="Also print the raw and prepared text")
@dry_run_option("Show the steps and the call count; read the graph, call the provider and write nothing", legacy=False)
@compact_option
@click.argument("name", required=False)
def preprocess_test(path: Path | None, file: Path, domain: str, show_text: bool, dry_run: bool, compact: bool,
                    name: str | None) -> None:
    """Run a recipe over one document's raw text and print what it did; the stored document is
    not changed. Without --dryRun the text goes to the configured provider (answers are cached
    under logs/preprocess-cache/, which is all it writes)."""
    from artmind import ingest as _ing
    from artmind import ingest_plan
    from artmind.preprocess.llm_step import split_paragraphs
    from artmind.preprocess.model import RecipeError
    from artmind.preprocess.run import resolve_model, run_recipe
    from artmind.temporal import load_schema

    try:
        recipe = _load_recipe_arg(name, path)
    except RecipeError as exc:
        raise click.ClickException(str(exc)) from exc
    if file.suffix.lower() == ".md":
        raw, origin = _ing._parse_md_frontmatter(file.read_text(encoding="utf-8"))[1], "markdown file"
    else:
        registered = _ing.plan_binary(file, domain).registered_path
        if not registered.exists():
            raise click.ClickException(f"{file.name} has not been converted yet; run `artmind ingest sync` on it first")
        stored = _ing._parse_md_frontmatter(registered.read_text(encoding="utf-8"))[1]
        raw, why = _ing._raw_for_reprepare(registered.stem, stored)
        if raw is None:
            raise click.ClickException(f"{file.name}: {why}")
        origin = "kept raw text" if (_ing._chunks_dir(registered.stem) / "raw.md").exists() else "stored text"
    paragraphs = sum(1 for p in split_paragraphs(raw)[1] if p.body.strip())
    model = resolve_model()
    head = {"recipe": recipe.spec.name, "version": recipe.spec.version, "domain": domain, "input": origin,
            "model": model, "steps": [{"id": s.id, "kind": s.kind, "mode": s.mode} for s in recipe.spec.steps]}
    calls = ingest_plan.preprocess_calls(recipe, raw, 0)
    if dry_run:
        _echo_json({**head, "dry_run": True, "paragraphs": paragraphs, "chars": len(raw), "calls": calls,
                    "warnings": [f"{calls} call(s) would send this text to the configured provider"] if calls else []},
                   compact)
        return
    result = run_recipe(raw, recipe, domain=domain, schema=load_schema(domain, schemas_dir=DOMAIN_SCHEMAS_DIR),
                        model=model)
    out = {**head, "raw": {"paragraphs": paragraphs, "chars": len(raw)},
           "prepared": {"paragraphs": sum(1 for p in split_paragraphs(result.body)[1] if p.body.strip()),
                        "chars": len(result.body), "changed": result.body != raw},
           "record": result.record, "corrections": result.details.get("corrections", []),
           "proposals": result.details.get("proposals", [])}
    if show_text:
        out["raw_text"], out["prepared_text"] = raw, result.body
    _echo_json(out, compact)


@preprocess_group.command("save")
@click.option("--path", "path", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path),
              help="Draft folder")
@dry_run_option("Run every check and report the effect; save nothing", legacy=False)
@compact_option
def preprocess_save(path: Path, dry_run: bool, compact: bool) -> None:
    """Validate a draft and copy it into the recipes directory. A changed recipe needs a higher
    `version` (no --force); a lower one is refused."""
    from artmind.preprocess import store as recipe_store
    from artmind.preprocess.model import RecipeError

    try:
        result = recipe_store.save_recipe(path, dry_run=dry_run)
    except RecipeError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@preprocess_group.command("delete")
@dry_run_option("Report which recipe would be deleted; delete nothing", legacy=False)
@compact_option
@click.argument("name")
def preprocess_delete(name: str, dry_run: bool, compact: bool) -> None:
    """Delete a saved recipe folder. A domain still bound to it keeps the raw text of later
    conversions and `domains validate` reports the binding."""
    from artmind.preprocess import store as recipe_store
    from artmind.preprocess.model import RecipeError

    try:
        result = recipe_store.delete_recipe(name, dry_run=dry_run)
    except RecipeError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@preprocess_group.group("names")
def preprocess_names() -> None:
    """Review the name proposals the `names` step records (`list`), and decide them: `approve`
    writes a learned correction to the domain's plan config (`name_corrections`), `reject`
    remembers that a spelling is not a mis-hearing (`name_rejections`)."""
    pass


@preprocess_names.command("list")
@click.option("--domain", "domain", required=True, help="Domain (its children included)")
@click.option("--limit", "limit", type=click.IntRange(1, 1000), default=100, show_default=True, help="Rows to show")
@compact_option
def preprocess_names_list(domain: str, limit: int, compact: bool) -> None:
    """Proposals still awaiting a decision, grouped by heard spelling, most documents first.
    Lists spellings, candidates and source paths, never document text."""
    from artmind.domain_config import DomainConfigError
    from artmind.preprocess.proposals import list_proposals

    try:
        payload = list_proposals(domain, limit=limit)
    except DomainConfigError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": domain, **payload}, compact)


def _correction_effect(kind: str, summary: str, sample: str, path: str):
    import paths as _paths
    from artmind.cli_conventions import Change, Effect

    vault = getattr(_paths, "ARTMIND_VAULT_DIR", None)
    travels = bool(vault) and Path(vault).resolve() in Path(path).resolve().parents
    return Effect(summary=summary, changes=[Change(kind, 1, [sample])], reversible=True, travels=travels,
                  records=[path])


@preprocess_names.command("approve")
@click.argument("heard")
@click.option("--as", "as_name", required=True, help="The name the heard spelling stands for")
@click.option("--class", "entity_class", required=True, help="Entity class, as the domain schema spells it (PERSON)")
@click.option("--domain", "domain", required=True, help="Domain whose plan config holds the correction")
@dry_run_option("Report the file and change; write nothing", legacy=False)
@compact_option
def preprocess_names_approve(heard: str, as_name: str, entity_class: str, domain: str, dry_run: bool,
                             compact: bool) -> None:
    """Approve a correction: HEARD is rewritten to the name, whole word and case-folded, in every
    later conversion of the domain. Earlier documents change with `artmind ingest preprocess`."""
    from artmind import domain_config
    from artmind.temporal import load_schema

    try:
        result = domain_config.write_name_correction(domain, heard, as_name, entity_class, dry_run=dry_run)
    except domain_config.DomainConfigError as exc:
        raise click.ClickException(str(exc)) from exc
    warnings = []
    declared = (load_schema(domain, schemas_dir=DOMAIN_SCHEMAS_DIR) or {}).get("entity_types") or {}
    if isinstance(declared, dict) and declared and result["class"] not in declared:
        warnings.append(f"class {result['class']!r} is not declared by the {domain} schema")
    effect = _correction_effect(
        "name_correction",
        f"{'record' if result['changed'] else 'keep'} the correction {result['heard']!r} -> {result['name']!r} "
        f"({result['class']}) in {result['path']}; later conversions apply it",
        f"{result['heard']} -> {result['name']}", result["path"])
    payload = {**result, "warnings": warnings,
               "next": f"artmind ingest preprocess --domain {shlex.quote(domain)} --dryRun"}
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@preprocess_names.command("reject")
@click.argument("heard")
@click.option("--domain", "domain", required=True, help="Domain whose plan config remembers the rejection")
@dry_run_option("Report the file and change; write nothing", legacy=False)
@compact_option
def preprocess_names_reject(heard: str, domain: str, dry_run: bool, compact: bool) -> None:
    """Reject a proposal: HEARD is not a mis-hearing, so it is not proposed again."""
    from artmind import domain_config

    try:
        result = domain_config.write_name_rejection(domain, heard, dry_run=dry_run)
    except domain_config.DomainConfigError as exc:
        raise click.ClickException(str(exc)) from exc
    effect = _correction_effect(
        "name_rejection", f"{'remember' if result['changed'] else 'already remembered'}: {result['heard']!r} is "
        f"not proposed again ({result['path']})", result["heard"], result["path"])
    _echo_json(with_effect(result, effect, dry_run=dry_run), compact)


# ── vocabulary (spec 2026-12-10 §10) ─────────────────────────────────────────


@cli.group("vocabulary")
def vocabulary_group() -> None:
    """The domain vocabulary: the reviewed list of named things a domain knows (spec 2026-12-10 §10).
    `propose` reads the domain's documents (LLM); every other write is a review decision on
    `domains/vocabulary/<domain>.yaml`. `narrator` sets the person "I" refers to in a first-person domain."""


def _vocabulary_load(domain: str, *, own: bool = False):
    """The vocabulary `domain` reads (`model.load_for`: its own file, else its family root's; the
    result's `.domain` names the file, and `model.save` writes it back there). `own` reads only
    the domain's own file (`propose` writes it)."""
    import paths as _paths
    from artmind.vocabulary import model

    try:
        vocab = model.load(domain) if own else model.load_for(domain)
        known = model.vocabulary_file(vocab.domain).is_file() or (
            Path(_paths.DOMAIN_SCHEMAS_DIR) / f"{domain}_schema.yaml").is_file()
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    if not known:
        warning = (f"unknown domain '{domain}': it has no schema and no vocabulary file, "
                   f"so there is nothing to show or review under that name.")
        click.echo(f"artmind: {warning}", err=True)
        ctx = click.get_current_context(silent=True)
        if ctx is not None:
            meta = ctx.find_root().meta
            meta[_UNKNOWN_DOMAIN_META] = [*meta.get(_UNKNOWN_DOMAIN_META, []), warning]
    return vocab


def _vocabulary_rekey_command(domain: str) -> str:
    return f"artmind vocabulary rekey --domain {shlex.quote(domain)}"


def _vocabulary_rekey_changes(domain: str, plan: dict) -> tuple[list[Change], list[str]]:
    """The effect lines and record paths of a rekey plan (a dry run's result)."""
    from artmind import ingest

    if not plan["observations"] and not plan["folders"]:
        return [], []
    paths_ = plan.get("changed_paths") or [str(ingest.KG_DIR / domain / name) for name in plan["changed"]]
    return [Change("staged_observation", plan["observations"], plan["sample"])], paths_


def _vocabulary_failed_warnings(domain: str, failed: list[str]) -> list[str]:
    shown = ", ".join(failed[:5]) + (f" and {len(failed) - 5} more" if len(failed) > 5 else "")
    return [f"the commit failed for {len(failed)} documents ({shown}); the vocabulary is saved and their "
            f"staging is rekeyed. Retry with: {_vocabulary_rekey_command(domain)}"]


def _vocabulary_type_issue(domain: str, entry) -> tuple[str, str] | None:
    """`("error"|"warn", message)` when the entry's `type` is not one its class declares, else None.
    A closed `types:` list refuses; an illustrative `type_examples:` list only warns. A class that
    declares no types (or no readable schema) accepts any type with a warning-free pass."""
    if not entry.type:
        return None
    from artmind.schema_validate import _own_schema, class_types, type_key

    schema = _own_schema(domain)
    decl = ((schema or {}).get("entity_types") or {}).get(entry.entity_class)
    declared = class_types(decl)
    if not declared or type_key(entry.type) in {type_key(t) for t in declared}:
        return None
    where = f"{entry.id} {entry.name}: type {entry.type!r} is not declared for {entry.entity_class} ({', '.join(declared)})"
    return ("error" if isinstance(decl, dict) and decl.get("types") else "warn", where)


def _vocabulary_decide(domain: str, dry_run: bool, compact: bool, action, *, payload_extra=None) -> None:
    """Run one pure review action, save unless a dry run, print the entry and the effect.
    On a `linking` domain the decision also rekeys the staged observations (P4b spec 10.3)."""
    from artmind.vocabulary import model, rekey

    payload_extra = payload_extra or {}
    vocab = _vocabulary_load(domain)
    try:
        new, line = action(vocab)
        model.check(new)
        path = model.vocabulary_file(vocab.domain)  # the file read: the root's for a child without its own
        type_notes = []
        before_types = {e.id: (e.entity_class, e.type) for e in vocab.entries}
        for e in new.entries:
            if e.type and before_types.get(e.id) != (e.entity_class, e.type):
                issue = _vocabulary_type_issue(domain, e)
                if issue and issue[0] == "error":
                    raise model.VocabularyError(issue[1])
                if issue:
                    type_notes.append(issue[1])
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    lines = line if isinstance(line, list) else [line]
    changes = [Change("vocabulary_entry", len(lines), lines[:10])]
    for entry in vocab.entries:  # a narrator handover also clears the old narrator's flag
        after = next((e for e in new.entries if e.id == entry.id), None)
        if entry.narrator and after is not None and not after.narrator:
            changes.append(Change("vocabulary_entry", 1, [f"{entry.id} {entry.name} no longer the narrator"]))
    targets = rekey.linking_targets(domain, new.domain)
    plan = rekey.rekey_family(domain, new, dry_run=True) if targets else None
    records = [str(path)]
    summary = f"{lines[0]} in {path}" if len(lines) == 1 else f"{len(lines)} decisions in {path}"
    if plan is not None:
        extra, folders = _vocabulary_rekey_changes(domain, plan)
        changes += extra
        records += folders
        if extra:
            summary += f"; rekeys {plan['observations']} observations in {plan['folders']} documents"
    effect = Effect(summary=summary, changes=changes, reversible=True, travels=True, records=records)
    payload = {"domain": domain, "path": str(path), "decision": line, "warnings": list(type_notes), **payload_extra,
               "next": f"artmind vocabulary list --domain {shlex.quote(new.domain)} --status pending"}
    if payload_extra.get("refused"):
        payload["warnings"].append(f"{len(payload_extra['refused'])} of {payload_extra['requested']} decisions refused (see `refused`)")
    if not dry_run:
        if plan is not None:
            rekey._refuse_while_worker_runs()  # before the vocabulary changes, not after
        model.save(new)
        if plan is not None:
            done = rekey.rekey_family(domain, new, dry_run=False)
            if done["commit_failed"]:
                payload["warnings"] = _vocabulary_failed_warnings(domain, done["commit_failed"])
                payload["next"] = _vocabulary_rekey_command(domain)
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@vocabulary_group.command("rekey")
@click.option("--domain", "domain", required=True, help="Domain whose staging to rekey")
@dry_run_option("Report what would be rewritten or recommitted; write nothing", legacy=False)
@compact_option
def vocabulary_rekey(domain: str, dry_run: bool, compact: bool) -> None:
    """Bring a linking domain's staged observations in line with its saved vocabulary and commit
    them. When a review decision's commit failed for some documents, recommits exactly those;
    otherwise a no-op when staging already matches. Makes no LLM call."""
    from artmind import ingest
    from artmind.vocabulary import model, rekey

    try:
        vocab = model.load_for(domain)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    failed_by = rekey.failed_family(domain, vocab.domain)
    failed = [f"{d}/{n}" if d != domain else n for d, names in failed_by.items() for n in names]
    payload: dict = {"domain": domain, "warnings": [], "next": None}
    plan = None
    if failed:
        changes = [Change("staged_document", len(failed), failed)]
        summary = f"recommit {len(failed)} documents of {domain} whose last rekey commit failed"
        payload["warnings"] = [f"{len(failed)} documents still wait for a commit: {', '.join(failed[:5])}"]
        records = [str(ingest.KG_DIR / d / n) for d, names in failed_by.items() for n in names]
    else:
        plan = rekey.rekey_family(domain, vocab, dry_run=True) if rekey.linking_targets(domain, vocab.domain) else None
        changes, records = _vocabulary_rekey_changes(domain, plan) if plan else ([], [])
        summary = (f"rekey {plan['observations']} observations in {plan['folders']} documents of {domain}"
                   if changes else f"nothing to rekey in {domain}")
    effect = Effect(summary=summary, changes=changes, reversible=True, travels=True, records=records)
    if not dry_run and (failed or plan is not None):
        done = rekey.rekey_family(domain, vocab, dry_run=False, retry=bool(failed))
        if done["commit_failed"]:
            payload["warnings"] = _vocabulary_failed_warnings(domain, done["commit_failed"])
            payload["next"] = _vocabulary_rekey_command(domain)
        else:
            payload["warnings"] = []
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@vocabulary_group.command("promote")
@click.option("--domain", "domain", required=True, help="Domain whose document-scoped names to promote")
@dry_run_option("List the names that would be promoted and the observations rekeyed; write nothing", legacy=False)
@compact_option
def vocabulary_promote(domain: str, dry_run: bool, compact: bool) -> None:
    """Promote document-scoped names seen in a second document (or, for an `admit: always`
    class, in one) to pending vocabulary entries, and rekey and commit the documents that carry
    them. A name already an entry's name or alias is rekeyed onto that entry. Makes no LLM call.
    Ingest runs this itself before its final rebuild; this is for a run that was interrupted."""
    from artmind.vocabulary import model, promote

    try:
        plan = promote.promote_domain(domain, dry_run=True)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    names = [f"{p['class']} {p['name']} ({p['documents']} documents)" + ("" if p["new"] else " -> existing entry")
             for p in plan["promotions"]]
    changes, records = [], []
    if plan["new_entries"]:
        changes.append(Change("vocabulary_entry", len(plan["new_entries"]), plan["new_entries"][:5]))
        records.append(plan["path"])
    if plan["observations"] or plan["folders"]:
        extra, folders = _vocabulary_rekey_changes(domain, plan)
        changes += extra
        records += folders
    summary = (f"promote {len(names)} names in {domain}: {plan['observations']} observations rekeyed "
               f"in {plan['folders']} documents" if names else f"nothing to promote in {domain}")
    effect = Effect(summary=summary, changes=changes, reversible=True, travels=True, records=records)
    payload: dict = {"domain": domain, "promotions": plan["promotions"], "warnings": [],
                     "next": f"artmind vocabulary list --domain {shlex.quote(domain)} --status pending" if names else None}
    if not dry_run and names:
        try:
            done = promote.promote_domain(domain, dry_run=False)
        except (model.VocabularyError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
        if done["commit_failed"]:
            payload["warnings"] = _vocabulary_failed_warnings(domain, done["commit_failed"])
            payload["next"] = _vocabulary_rekey_command(domain)
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@vocabulary_group.command("propose")
@click.option("--domain", "domain", required=True, help="Domain whose documents to read")
@click.option("--match", "match", default=None, help="Only documents whose id matches this glob")
@dry_run_option("Count documents, windows and LLM calls; call nothing, write nothing", legacy=False)
@compact_option
def vocabulary_propose(domain: str, match: str | None, dry_run: bool, compact: bool) -> None:
    """Propose names for a domain's vocabulary from its documents: one LLM call per window of
    text (answers cached under logs/vocabulary-cache/). Recurring names, and names of classes
    declared `admit: always`, are added as pending; review decides the rest. The window text goes
    to the configured provider."""
    import paths as _paths
    from artmind.temporal import load_schema
    from artmind.topics.shape import estimate_cost
    from artmind.vocabulary import model, propose, sources
    from utils.functions import load_env, resolve_llm_model

    schema = load_schema(domain, schemas_dir=Path(_paths.DOMAIN_SCHEMAS_DIR))
    if not schema:
        raise click.ClickException(f"no schema for {domain}")
    classes = model.classes(schema)
    if not classes:
        raise click.ClickException(f"the {domain} schema declares no class with identity name; nothing to propose")
    vocab = _vocabulary_load(domain, own=True)
    try:
        path = model.vocabulary_file(domain)
        size = sources.window_chars()
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    # Every document of the domain is counted and admitted over; --match only picks which are asked.
    all_docs, info = sources.documents(domain)
    docs = [d for d in all_docs if fnmatch.fnmatch(d.id, match)] if match else all_docs
    wins = sources.windows(docs, size=size)
    llm_model = resolve_llm_model(load_env())
    prompts = [sources.prompt(domain, schema, classes, w) for w in wins]
    uncached = [p for p in prompts if not sources.is_cached(llm_model, p)]
    warnings = []
    if not docs:
        warnings.append(f"no documents for {domain}: nothing staged and no vault note mapped to it")
    if info["unconverted"]:
        warnings.append(f"{info['unconverted']} mapped files are not converted yet; ingest them first to include them")
    if info["unreadable"]:
        warnings.append(f"{info['unreadable']} staged documents could not be read and are left out")
    effect = Effect(
        summary=(f"propose names for {domain} from {len(docs)} documents in {len(wins)} windows "
                 f"({len(uncached)} LLM calls); recurring names are added to {path} as pending"),
        changes=[Change("vocabulary_proposal", len(docs), [d.id for d in docs[:5]])],
        llm_calls=len(uncached), llm_model=llm_model,
        est_cost_usd=estimate_cost([len(p) for p in uncached], 0) if uncached else None,
        reversible=True, travels=True, records=[str(path)])
    payload = {"domain": domain, "path": str(path), "classes": classes, "documents": len(docs),
               "sources": info, "windows": len(wins), "warnings": warnings,
               "next": f"artmind vocabulary list --domain {shlex.quote(domain)} --status pending"}
    if dry_run:
        _echo_json(with_effect(payload, effect, dry_run=True), compact)
        return
    stems = [d.stem for d in all_docs]
    by_id = {d.id: d for d in all_docs}
    candidates, drops, unusable = [], {}, 0
    for n, (w, p) in enumerate(zip(wins, prompts), 1):
        try:
            answer = sources.ask(llm_model, p)
        except (TypeError, AttributeError, KeyError, NameError):
            raise  # a bug is a traceback; a provider failure is exit 1
        except Exception as exc:
            raise click.ClickException(
                f"window {n} of {len(wins)} failed: {exc}. Answers received so far are cached, "
                f"so a re-run resumes from here.") from exc
        if not answer:
            unusable += 1
            continue
        found, dropped = propose.candidates_from_answer(answer, classes=classes,
                                                        documents=[by_id[i] for i in w.doc_ids], stems=stems)
        candidates += found
        for k, c in dropped.items():
            drops[k] = drops.get(k, 0) + c
    if unusable:
        note = f"{unusable} windows got no usable answer; re-run to retry them"
        payload["warnings"].append(note)
        click.echo(f"artmind: {note}", err=True)
    # One long document (a novel, a manual): names recur across its windows, not across documents,
    # so each window counts as a document for admission.
    count_over = propose.window_documents(all_docs, size=size) if len(all_docs) == 1 else all_docs
    result = propose.admit(propose.group(candidates, all_docs), count_over, schema, vocab)
    if count_over is not all_docs:
        payload["counted_over"] = f"{len(count_over)} windows of the one document"
    if result.stats["added"] or result.stats["updated"]:
        try:
            model.save(result.vocabulary)
        except model.VocabularyError as exc:
            raise click.ClickException(str(exc)) from exc
    payload.update({"stats": result.stats, "dropped": dict(sorted(drops.items())), "sample": result.sample[:10]})
    _echo_json(with_effect(payload, effect), compact)


@vocabulary_group.command("list")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary to list")
@click.option("--status", type=click.Choice(["accepted", "pending", "rejected"]), default=None,
              help="Only entries with this status")
@click.option("--entityClass", "entity_class", default=None, help="Only entries of this class (PERSON)")
@click.option("--limit", type=click.IntRange(1, 5000), default=500, show_default=True, help="Most rows to print")
@compact_option
def vocabulary_list(domain: str, status: str | None, entity_class: str | None, limit: int, compact: bool) -> None:
    """List vocabulary entries, pending first, then by class and name."""
    vocab = _vocabulary_load(domain)
    rows = [e for e in vocab.entries if (status is None or e.status == status)
            and (entity_class is None or e.entity_class == entity_class.strip().upper())]
    order = {"pending": 0, "accepted": 1, "rejected": 2}
    rows.sort(key=lambda e: (order[e.status], e.entity_class, e.name.casefold()))
    from artmind.vocabulary import status as vocab_status

    # `summary`: the domain's counts over all entries whatever the filters (documents, accepted,
    # pending, empty); null when they cannot be read. The Obsidian plugin's Curate row reads it.
    _echo_json({"domain": domain, "rows": [e.to_json() for e in rows[:limit]], "rows_total": len(rows),
                "truncated": len(rows) > limit, "summary": vocab_status.safe_status(domain),
                "warnings": [], "next": None}, compact)


@vocabulary_group.command("show")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@compact_option
def vocabulary_show(entry_id: str, domain: str, compact: bool) -> None:
    """Show one vocabulary entry."""
    from artmind.vocabulary import model

    vocab = _vocabulary_load(domain)
    try:
        entry = vocab.get(entry_id)
    except model.VocabularyError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": domain, "entry": entry.to_json(), "warnings": [], "next": None}, compact)


@vocabulary_group.command("accept")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--alias", "aliases", multiple=True, help="Add an alias (repeatable); a proposed alias moves to aliases")
@click.option("--narrator", is_flag=True, help="Make this entry the domain's narrator (first-person author)")
@click.option("--type", "type_", default=None, help="Set the entry's type (one the class declares; empty clears it)")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_accept(entry_id: str, domain: str, aliases: tuple[str, ...], narrator: bool, type_: str | None,
                      dry_run: bool, compact: bool) -> None:
    """Accept an entry; extraction links mentions to it."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact,
                       lambda v: review.accept(v, entry_id, aliases=aliases, narrator=narrator, type=type_))


@vocabulary_group.command("retype")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--type", "type_", required=True, help="The type (one the class declares); empty clears it")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_retype(entry_id: str, domain: str, type_: str, dry_run: bool, compact: bool) -> None:
    """Set an entry's type (venue, employer, ...). A closed `types:` list refuses another value; an
    illustrative `type_examples:` list only warns."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.retype(v, entry_id, type_))


@vocabulary_group.command("narrator")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary gets the narrator")
@click.option("--name", "name", required=True, help="The narrator's name as the documents write it")
@click.option("--alias", "aliases", multiple=True, help="Another name the narrator goes by (repeatable)")
@click.option("--entityClass", "entity_class", default=None,
              help="Class of the narrator (default: the schema's `narrator.entity_class`)")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_narrator(domain: str, name: str, aliases: tuple[str, ...], entity_class: str | None,
                        dry_run: bool, compact: bool) -> None:
    """Set the domain's narrator, the person "I", "me" and "my" refer to: link an existing entry or
    create one. Needed before a first-person domain (its schema declares `narrator:`) can be ingested."""
    from artmind.schema_validate import _own_schema, classes_with_identity, domain_narrator
    from artmind.vocabulary import review

    declared = domain_narrator(domain)
    entity_class = entity_class or (declared or {}).get("entity_class")
    if not entity_class:
        raise click.ClickException(f"{domain}: its schema declares no narrator class; pass --entityClass")
    schema = _own_schema(domain)
    allowed = classes_with_identity(schema, "name") if schema else set()
    if entity_class not in allowed:
        raise click.ClickException(
            f"{domain}: {entity_class!r} is not a name-identity class of its schema"
            + (f" (choose from {', '.join(sorted(allowed))})" if allowed else ""))
    _vocabulary_decide(domain, dry_run, compact,
                       lambda v: review.set_narrator(v, name, entity_class, aliases=aliases))


@vocabulary_group.command("reject")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_reject(entry_id: str, domain: str, dry_run: bool, compact: bool) -> None:
    """Reject an entry; `propose` does not offer its names again."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.reject(v, entry_id))


@vocabulary_group.command("rename")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--name", "new_name", required=True, help="The new name; the old one becomes an alias")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_rename(entry_id: str, domain: str, new_name: str, dry_run: bool, compact: bool) -> None:
    """Rename an entry, keeping the old name as an alias."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.rename(v, entry_id, new_name))


@vocabulary_group.command("merge")
@click.argument("keep_id")
@click.argument("drop_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entries")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_merge(keep_id: str, drop_id: str, domain: str, dry_run: bool, compact: bool) -> None:
    """Fold DROP_ID into KEEP_ID: its name and aliases become KEEP_ID's aliases."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact, lambda v: review.merge(v, keep_id, drop_id))


@vocabulary_group.command("split")
@click.argument("entry_id")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entry")
@click.option("--alias", "alias", required=True, help="The alias that names someone else")
@click.option("--name", "new_name", default=None, help="Name of the new entry (default: the alias)")
@click.option("--disambiguator", default="", help="What tells the two apart (a role, a surname)")
@dry_run_option("Report the decision; write nothing", legacy=False)
@compact_option
def vocabulary_split(entry_id: str, domain: str, alias: str, new_name: str | None, disambiguator: str,
                     dry_run: bool, compact: bool) -> None:
    """Move one alias of an entry to a new pending entry."""
    from artmind.vocabulary import review

    _vocabulary_decide(domain, dry_run, compact,
                       lambda v: review.split(v, entry_id, alias, name=new_name, disambiguator=disambiguator))


@vocabulary_group.command("batch")
@click.option("--domain", "domain", required=True, help="Domain whose vocabulary holds the entries")
@click.option("--ops", "ops_arg", required=True,
              help="Decisions as JSON, or @FILE holding it: a list of {action, id, drop_id, name, alias, "
                   "aliases, disambiguator, class, type} where action is accept, reject, rename, merge, split, "
                   "reclass (move an entry to another class; `type` may follow) or retype (set the type)")
@dry_run_option("Report the decisions; write nothing", legacy=False)
@compact_option
def vocabulary_batch(domain: str, ops_arg: str, dry_run: bool, compact: bool) -> None:
    """Apply many review decisions in order as one change: one save, one rekey of the staged observations.

    A decision that is refused (unknown entry, a name already taken, ...) is skipped and listed under
    `refused`; the others apply. Nothing is written when none applies."""
    import json

    from artmind.vocabulary import model, review

    try:
        text = Path(ops_arg[1:]).read_text(encoding="utf-8") if ops_arg.startswith("@") else ops_arg
        ops = json.loads(text)
    except (OSError, ValueError) as exc:
        raise click.ClickException(f"--ops is not readable JSON: {exc}") from exc
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        raise click.ClickException("--ops must be a non-empty list of decisions")
    needs = {"accept": ("id",), "reject": ("id",), "rename": ("id", "name"), "merge": ("id", "drop_id"),
             "split": ("id", "alias"), "reclass": ("id", "class"), "retype": ("id", "type")}
    refused: list[dict] = []
    applied: list[str] = []

    def resolve(vocab, ref: str) -> str:
        """An entry id, or else the one entry (any status) whose name matches `ref` once normalised."""
        ref = ref.strip()
        if any(e.id == ref for e in vocab.entries):
            return ref
        from artmind.vocabulary.forms import normalise

        hits = [e for e in vocab.entries if normalise(e.name) == normalise(ref)]
        if len(hits) == 1:
            return hits[0].id
        if len(hits) > 1:
            raise model.VocabularyError(
                f"{ref!r} names {len(hits)} entries ({', '.join(f'{e.id} {e.entity_class}' for e in hits)}); use an id")
        return ref

    def run(vocab):
        current = vocab
        for index, op in enumerate(ops):
            act = str(op.get("action") or "")
            try:
                if act not in needs:
                    raise model.VocabularyError(f"unknown action {act!r}")
                for field in needs[act]:
                    if not str(op.get(field) or "").strip():
                        raise model.VocabularyError(f"{act} needs {field}")
                eid = str(op["id"]).strip()
                if act == "accept":
                    new, line = review.accept(current, eid, aliases=list(op.get("aliases") or []),
                                              type=(str(op["type"]) if str(op.get("type") or "").strip() else None))
                elif act == "reject":
                    new, line = review.reject(current, eid)
                elif act == "rename":
                    new, line = review.rename(current, eid, str(op["name"]).strip())
                elif act == "reclass":
                    new, line = review.reclass(current, resolve(current, eid), str(op["class"]))
                    if str(op.get("type") or "").strip():
                        new, line2 = review.retype(new, resolve(current, eid), str(op["type"]))
                        line += "; " + line2.split(" ", 2)[-1]
                elif act == "retype":
                    new, line = review.retype(current, resolve(current, eid), str(op["type"]))
                elif act == "merge":
                    new, line = review.merge(current, resolve(current, eid), str(op["drop_id"]).strip())
                else:
                    new, line = review.split(current, eid, str(op["alias"]).strip(),
                                             name=(str(op.get("name") or "").strip() or None),
                                             disambiguator=str(op.get("disambiguator") or ""))
                model.check(new)
                before_types = {e.id: (e.entity_class, e.type) for e in current.entries}
                for e in new.entries:
                    if e.type and before_types.get(e.id) != (e.entity_class, e.type):
                        issue = _vocabulary_type_issue(domain, e)
                        if issue and issue[0] == "error":
                            raise model.VocabularyError(issue[1])
            except model.VocabularyError as exc:
                refused.append({"index": index, "action": act, "id": str(op.get("id") or ""), "error": str(exc)})
                continue
            current = new
            applied.append(line)
        if not applied:
            first = refused[0]["error"] if refused else "nothing to do"
            raise model.VocabularyError(f"none of the {len(ops)} decisions can be applied ({first})")
        return current, list(applied)

    _vocabulary_decide(domain, dry_run, compact, run, payload_extra={"requested": len(ops), "refused": refused})


# ── artmind insights ───────────────────────────────────────────────────────────


@cli.group("index-lite")
def index_lite_group() -> None:
    """Folder indexes without a vault (spec 2026-12-12-index-lite-design.md).

    Each root in `<ARTMIND_HOME>/index_lite.yaml` (mode files | readme | project) is indexed into
    `Index/<root>/index.md` in this vault, with an `index.sidecar.yaml` beside it that makes
    re-runs cheap: unchanged files are never read. Map `Index/**` to the chunks-only `index`
    domain in `.artmind/vault.yaml` to make the indexes searchable. File content samples go to
    the configured provider unless a root says `llm: off`; image content only with `images: on`.
    """
    pass


def _index_lite_vault() -> Path:
    from paths import ARTMIND_VAULT_DIR

    if ARTMIND_VAULT_DIR is None:
        raise click.ClickException(
            "index-lite writes Index/<root>/ into a vault; run it inside one (or set ARTMIND_VAULT)")
    return Path(ARTMIND_VAULT_DIR)


def _index_lite_roots(names: tuple[str, ...]):
    from artmind.index_lite import commands
    from artmind.index_lite.config import ConfigError, load_roots

    try:
        return commands.select(load_roots(), names)
    except ConfigError as exc:
        raise click.ClickException(str(exc)) from exc


def _index_lite_models(roots) -> tuple[dict, list[str]]:
    """index-lite's resolved models (spec 2026-12-19) and the off-machine warning. A bad
    `ARTMIND_INDEX_*` value, or `images: on` with no usable image model, fails before any file is read."""
    from artmind.index_lite import models

    try:
        resolved = models.load()
        images = any(r.llm and r.images for r in roots)
        if images:
            resolved.require_image()
    except models.ModelConfigError as exc:
        raise click.ClickException(f"{exc}; nothing was indexed") from exc
    uses_llm = any(r.llm for r in roots)
    warning = models.remote_warning(resolved, images=images) if uses_llm else None
    return models.report(resolved, images=images), [warning] if warning else []


@index_lite_group.command("run")
@click.option("--root", "root_names", multiple=True, help="Run only this root (repeatable); default every configured root")
@click.option("--rebuild", is_flag=True, help="Ignore the sidecar and describe every file again (cached answers are reused)")
@click.option("--noHarvest", "no_harvest", is_flag=True, help="Do not copy stamped baseline notes into the vault")
@click.option("--retryFailed", "retry_failed", is_flag=True,
              help="Read again every file whose last read failed (cloud-drive or docling timeout, model call), "
                   "also past the 3 automatic retries")
@click.option("--maxFiles", "max_files", type=click.IntRange(min=1), default=None,
              help="Changed files described per root this run (default: the root's max_files, 100); the rest wait for the next run")
@dry_run_option("Plan from a stat walk: read, convert, send and write nothing", legacy=False)
@compact_option
def index_lite_run(root_names: tuple[str, ...], rebuild: bool, no_harvest: bool, retry_failed: bool,
                   max_files: int | None, dry_run: bool, compact: bool) -> None:
    """Index the configured roots into `Index/<root>/` in this vault.

    `--dryRun` walks names, mtimes and sizes only: no file is read, converted or sent anywhere,
    nothing is written, and the LLM calls are an upper bound (a file whose mtime moved may turn
    out unchanged)."""
    from artmind.cli_conventions import with_effect
    from artmind.index_lite import commands

    from artmind.index_lite.config import validate

    vault = _index_lite_vault()
    roots = _index_lite_roots(root_names)
    others, _ = commands.other_vault_roots(vault)
    problems = validate(roots, own_vault=vault, other_configs=others)
    if problems:
        raise click.ClickException("; ".join(problems) + "; nothing was indexed (see `artmind index-lite status`)")
    models_block, model_warnings = _index_lite_models(roots)
    if not dry_run and commands.needs_ingest_extra(roots):
        _require_ingest_extra()
    out = commands.run_roots(roots, vault, dry_run=dry_run, rebuild=rebuild, max_files=max_files,
                             harvest_notes=not no_harvest, retry_failed=retry_failed)
    out["warnings"] = model_warnings + out["warnings"]
    results = out["results"]
    effect = commands.effect_for(results, dry_run=dry_run, model=out["model"], harvest_notes=not no_harvest)
    deferred = [(r.root, r.deferred) for r in results if r.deferred]
    nxt = None
    if deferred:
        parts = ", ".join(f"{n} in {root}" for root, n in deferred)
        nxt = f"artmind index-lite run  # re-run to continue: {parts} more file(s) wait"
    elif any(r.failed for r in results):
        nxt = "artmind index-lite run --retryFailed  # read the failed files again"
    elif not roots:
        nxt = f"add roots to {__import__('artmind.index_lite.config', fromlist=['config_path']).config_path()}"
    payload = {"command": "index-lite run", "warnings": out["warnings"], "next": nxt,
               "models": models_block, "roots": [r.to_json() for r in results], "skipped": out["skipped"]}
    _echo_json(with_effect(payload, effect, dry_run=dry_run), compact)


@index_lite_group.command("status")
@click.option("--root", "root_names", multiple=True, help="Only this root (repeatable)")
@compact_option
def index_lite_status(root_names: tuple[str, ...], compact: bool) -> None:
    """Validate the config and show each root's last run, changed-file counts (from a stat walk)
    and pending baseline notes. Exit 1 when the config has a problem: a root inside a vault, or a
    root another registered vault also indexes."""
    from artmind.index_lite import commands
    from artmind.index_lite.config import config_path, validate

    vault = _index_lite_vault()
    roots = _index_lite_roots(root_names)
    others, warnings = commands.other_vault_roots(vault)
    problems = validate(roots, own_vault=vault, other_configs=others)
    missing = [f"{r.name}: {r.path} is not on this machine" for r in roots if not r.path.is_dir()]
    models_block, model_warnings = _index_lite_models(roots)
    payload = {"command": "index-lite status", "warnings": model_warnings + warnings + missing, "next": None,
               "config": str(config_path()), "models": models_block,
               "roots": commands.status_of(roots, vault), "problems": problems}
    if not roots:
        payload["next"] = f"add roots to {config_path()}"
    _echo_json(payload, compact)
    if problems:
        raise click.exceptions.Exit(1)


@cli.group("insights")
def insights_group() -> None:
    """Unprompted findings over a domain's graph: trends, quiet entities, circles, brokers, graph health.

    `refresh` profiles the graph against its schema, runs every detector that applies and
    writes a diffed snapshot to `<ARTMIND_HOME>/insights/<domain>/` (committed with a vault).
    `list`, `show`, `runs` and `same-as` read snapshots only (no Neo4j); `config check` validates
    the config against the live graph. Tune detectors in
    `domains/insights/<domain>.yaml`. Not proxied by `serve`.
    """
    pass


def _one_domain(domain: tuple) -> str:
    domains = _parse_domains(domain)
    if len(domains) != 1:
        raise click.UsageError("insights run per domain: give exactly one --domain")
    return domains[0]


def _latest_insights(domain: str):
    from artmind.insights import store as insights_store
    from artmind.insights.model import InsightsError

    try:
        run = insights_store.load_latest(domain)
    except InsightsError as exc:
        raise click.ClickException(str(exc)) from exc
    if run is None:
        raise click.ClickException(
            f"no insights snapshot for {domain}: run `artmind insights refresh --domain {domain}`"
        )
    return run


@insights_group.command("refresh")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain to analyse (one)")
@click.option("--force", is_flag=True, help="Run even if graph, schemas, curation and config are unchanged")
@click.option("--only", "only", default=None, help="Comma-separated detectors; other findings are carried over")
@aliased_option("--noNarrate", "--no-narrate", param="no_narrate", is_flag=True, help="Skip the LLM captions and circle names this run")
@compact_option
@unbuilt_dry_run_option
def insights_refresh(domain: tuple, force: bool, only: str | None, no_narrate: bool, compact: bool) -> None:
    """Profile the graph, run the detectors, narrate findings and circles, and write a snapshot. Needs Neo4j.

    Narration (LLM captions and circle names) is cached by finding content; `--noNarrate` skips it."""
    from artmind.insights import runner as insights_runner
    from artmind.insights.model import InsightsError

    selected = [s.strip() for s in only.split(",") if s.strip()] if only else None
    name = _one_domain(domain)
    try:
        result = insights_runner.refresh(name, force=force, only=selected, narrate=not no_narrate)
    except InsightsError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@insights_group.command("list")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@click.option("--detector", default=None, help="Only this detector")
@click.option("--kind", type=click.Choice(["corpus", "health"]), default=None, help="Corpus findings or graph health")
@click.option("--new", "only_new", is_flag=True, help="Only what changed since the previous run (new, changed, gone)")
@click.option("--limit", default=50, show_default=True, type=click.IntRange(1), help="Maximum findings")
@compact_option
def insights_list(domain: tuple, detector: str | None, kind: str | None, only_new: bool, limit: int, compact: bool) -> None:
    """Findings from the latest snapshot, highest score first. No Neo4j."""
    name = _one_domain(domain)
    run = _latest_insights(name)
    from artmind.insights.listing import list_findings

    items = list_findings(run, detector=detector, kind=kind, only_new=only_new)
    _echo_json({
        "domain": name, "created_at": run.created_at, "as_of": run.as_of, "anchors": run.anchors, "diff": run.diff,
        "findings": [
            {"key": f.key, "detector": f.detector, "kind": f.kind, "score": f.score, "title": f.title,
             "diff": f.diff, "action": f.action}
            for f in items[:limit]
        ],
        "rows_total": len(items), "truncated": len(items) > limit,
    }, compact)


@insights_group.command("show")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@compact_option
@click.argument("key")
def insights_show(domain: tuple, compact: bool, key: str) -> None:
    """One finding with its full evidence and card. No Neo4j."""
    name = _one_domain(domain)
    run = _latest_insights(name)
    match = next((f for f in run.findings if f.key == key), None)
    if match is None:
        raise click.ClickException(f"no finding {key!r} in the latest {name} snapshot")
    _echo_json({"domain": name, "created_at": run.created_at, "as_of": run.as_of, "finding": match.to_dict()}, compact)


@insights_group.command("profile")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@compact_option
def insights_profile(domain: tuple, compact: bool) -> None:
    """The graph's shape profile and inferred anchors. Needs Neo4j; writes nothing."""
    import yaml
    from neo4j.exceptions import DriverError, Neo4jError

    from artmind.insights.config import load_config
    from artmind.insights.model import InsightsError
    from artmind.insights.profile import build_profile, domain_narrator, infer_anchors, projector_for
    from artmind.temporal import load_schema

    name = _one_domain(domain)
    try:
        config = load_config(name)
        schema = load_schema(name)
        profile, entities = build_profile(projector_for(name, schema), schema, config)
        anchors = infer_anchors(entities, config, profile.dated_days, domain_narrator(name))
    except (InsightsError, Neo4jError, DriverError, yaml.YAMLError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": name, "entities": len(entities), "anchors": anchors, "profile": profile.to_dict()}, compact)


@insights_group.command("runs")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@compact_option
def insights_runs(domain: tuple, compact: bool) -> None:
    """Snapshot history with diff counts. No Neo4j."""
    from artmind.insights import store as insights_store
    from artmind.insights.model import InsightsError

    name = _one_domain(domain)
    rows = []
    try:
        for path in insights_store.list_runs(name):
            run = insights_store.load_run(path)
            rows.append({"run": path.name, "created_at": run.created_at, "as_of": run.as_of,
                         "findings": sum(1 for f in run.findings if f.diff != "gone"), "diff": run.diff})
    except InsightsError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"domain": name, "runs": rows}, compact)


@insights_group.command("same-as")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@click.option("--export", "export", type=click.Path(dir_okay=False, path_type=Path), default=None,
              help="Write the candidates as `ingest refine-graph --fromFile` input")
@aliased_option("--minScore", "--min-score", param="min_score", type=click.FloatRange(0, 1), default=0.5, show_default=True)
@compact_option
def insights_same_as(domain: tuple, export: Path | None, min_score: float, compact: bool) -> None:
    """Probable duplicates from the latest snapshot; --export feeds the same-as review queue. No Neo4j.

    The export holds entity names from your vault (private): keep it out of the code checkout.
    Chains and names shared by two entities are skipped; refine-graph's own stats are the final word.
    """
    name = _one_domain(domain)
    run = _latest_insights(name)
    from artmind.insights.sameas_merges import NOTE as note, build_merges

    merges, candidates, skipped = build_merges(run.findings, min_score)
    payload = {"source": "artmind insights", "domain": name, "created_at": run.created_at, "note": note,
               "proposed_merges": merges, "candidates": candidates}
    result = {"domain": name, "candidates": len(candidates), "skipped": skipped, "note": note}
    if export is not None:
        export.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        result.update(export=str(export),
                      next=f"artmind ingest refine-graph --domain {name} --fromFile {export}")
    else:
        result["proposed_merges"] = merges
    _echo_json(result, compact)


@insights_group.group("config")
def insights_config_group() -> None:
    """Check domains/insights/<domain>.yaml against the live graph."""
    pass


@insights_config_group.command("check")
@click.option("--domain", "domain", required=True, multiple=True, help="The domain (one)")
@compact_option
def insights_config_check(domain: tuple, compact: bool) -> None:
    """Errors (exit 1): unknown classes or properties, unresolvable anchors. Warnings: values never seen. Needs Neo4j."""
    import yaml as _yaml
    from neo4j.exceptions import DriverError, Neo4jError

    from artmind.insights import config_check
    from artmind.insights.model import InsightsError

    name = _one_domain(domain)
    try:
        result = config_check.check_config(name)
    except (InsightsError, Neo4jError, DriverError, _yaml.YAMLError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)
    if not result["ok"]:
        raise click.exceptions.Exit(1)


# ── artmind topic ──────────────────────────────────────────────────────────────


from artmind.mart.cli import mart_group  # noqa: E402

cli.add_command(mart_group)


@cli.group("catalogue")
def catalogue_group() -> None:
    """The knowledge catalogue's cache: refresh it (`artmind query catalogue` reads it)."""


@catalogue_group.command("refresh")
@click.option("--domain", "domain", multiple=True, required=True, help="Domain (repeatable; comma-splittable)")
@click.option("--part", "part", multiple=True, help="Only this part (repeatable)")
@dry_run_option("Report which parts are stale and why; rebuild nothing")
@compact_option
def catalogue_refresh(domain: tuple, part: tuple, dry_run: bool, compact: bool) -> None:
    """Rebuild the stale parts of a domain's catalogue (health included, which a query never builds).

    Writes the catalogue cache under logs/ only; the graph and the vault are not touched.
    """
    from artmind.catalogue import report

    domains = _parse_domains(domain)
    try:
        result = report.refresh(domains, _parse_repeatable(part), dry_run)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@cli.group("topic")
def topic_group() -> None:
    """Build, refresh, list, show and delete topic pages in <vault>/_Topics/ (never ingested), and their plans.

    `build` sends the matched passages to the configured LLM provider (one call per
    document plus the reduces) and logs them in llm_calls.log. It writes the page and
    its topic plan (`<vault>/.artmind/domains/topic_plans/<slug>/`); agents run the plan
    with `artmind query topics run`, never the page. Pages are for people (Obsidian),
    hold private corpus content and are committed with the vault.
    """
    pass


@topic_group.command("list")
@click.option("--domain", "domain", multiple=True, help="Only pages over this domain (repeatable; comma-splittable)")
@click.option("--stale", "only_stale", is_flag=True, help="Only stale pages")
@compact_option
def topic_list(domain: tuple, only_stale: bool, compact: bool) -> None:
    """Every topic page with its domains, build date, anchor, source count and staleness."""
    from artmind.topics import store

    _, pages = _topic_pages(None)
    if domain:
        wanted = _parse_domains(domain)
        pages = [p for p in pages if any(store._related(str(d), w) for d in p.meta.get("domains") or [] for w in wanted)]
    reasons = _page_reasons(pages)
    rows = [_stale_page_summary(p, reasons.get(p.slug, [])) for p in pages]
    if only_stale:
        rows = [r for r in rows if r["stale"]]
    _echo_json({"pages": rows}, compact)


@topic_group.command("show")
@compact_option
@click.argument("slug")
def topic_show(compact: bool, slug: str) -> None:
    """One topic page: its body (with footnotes), sources, checks and staleness."""
    from artmind.topics import store

    directory, _ = _topic_pages(None)
    page = store.read_page(directory, slug)
    if page is None:
        raise click.ClickException(f"no topic page {slug!r} in {directory}")
    reasons = _page_reasons([page]).get(slug, [])
    _echo_json({"page": {**_stale_page_summary(page, reasons), "body": page.body,
                         "sources": page.meta.get("sources") or []}}, compact)


@topic_group.group("plan")
def topic_plan_group() -> None:
    """Topic plan files (`<vault>/.artmind/domains/topic_plans/<slug>/`): `validate`."""
    pass


@topic_plan_group.command("validate")
@click.option("--path", "path", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="A plan folder (plan.yaml + SKILL.md) instead of a saved plan")
@compact_option
@click.argument("slug", required=False)
def topic_plan_validate(path: "Path | None", compact: bool, slug: "str | None") -> None:
    """Static checks only (no Neo4j): format, version guard, SKILL.md. No SLUG/--path: every plan. Exit 1 if any fails."""
    from artmind.topics import plan_store
    from artmind.topics.plan import PlanError

    if slug and path:
        raise click.UsageError("give SLUG or --path, not both")
    if path:
        folders = [path]
    elif slug:
        try:
            plan_store.check_slug(slug)
        except PlanError as exc:
            raise click.ClickException(str(exc)) from exc
        folders = [plan_store.plans_dir() / slug]
    else:
        folders = plan_store.plan_folders()
    results = []
    for folder in folders:
        try:
            loaded = plan_store.load_plan_dir(folder)
        except (PlanError, OSError) as exc:
            results.append({"slug": folder.name, "path": str(folder), "valid": False, "error": str(exc)})
            continue
        results.append({"slug": loaded.spec.slug, "path": str(folder), "valid": True, "version": loaded.spec.version})
    _echo_json({"results": results}, compact)
    if not all(r["valid"] for r in results):
        raise click.exceptions.Exit(1)


@topic_group.command("build")
@click.argument("topic")
@click.option("--domain", "domain", required=True, multiple=True,
              help="Domain to build over (repeatable; comma-splittable)")
@click.option("--facet", "facets", multiple=True,
              help="A subject question (repeatable, not comma-split; default: the topic itself)")
@click.option("--by", "by", type=click.Choice(["year", "month", "none", "auto"]), default="auto", show_default=True,
              help="Period slices; auto reads orient's facts (year for a long content-dated span)")
@click.option("--split", "split", type=click.Choice(["domain", "none", "auto"]), default="auto", show_default=True,
              help="Child-domain slices; auto when matches fall in two or more children of a family root")
@click.option("--perCell", "per_cell", type=click.IntRange(1, 50), default=15, show_default=True,
              help="Documents gathered per cell")
@click.option("--maxDocs", "max_docs", type=click.IntRange(1, 300), default=None, show_default=False,
              help="Documents in all (default 150; ARTMIND_TOPIC_MAX_DOCS); cells are cut fairly above it")
@click.option("--refresh", "refresh", type=click.Choice(["manual", "on_stale", "weekly"]), default="manual",
              show_default=True, help="The plan's refresh mode (on_stale/weekly run only in the admin console)")
@click.option("--full", "full", is_flag=True, help="Ignore the map cache: map every document again")
@click.option("--discover", "discover", type=click.Choice(["members"]), default=None,
              help="members: list entities of --entityClass co-mentioned with the --anchor entities (dry run)")
@click.option("--anchor", "anchors", multiple=True, help="An entity the set belongs to (repeatable, not comma-split)")
@click.option("--entityClass", "entity_class", default=None, help="--discover members: the class of the members")
@click.option("--member", "members", multiple=True,
              help="A kept member: one subject searched by its name and graph aliases (repeatable, not comma-split)")
@click.option("--drop", "dropped", multiple=True, help="A candidate the user dropped: never offered again (repeatable)")
@click.option("--slug", default=None, help="File and plan name (default: from the topic)")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Page folder (default: <vault>/_Topics)")
@click.option("--model", default=None, help="LLM model (default: env)")
@dry_run_option("Show the grid (cells, matching, take), documents, calls and cost; no LLM, write nothing")
@compact_option
def topic_build(topic: str, domain: tuple, facets: tuple, by: str, split: str, per_cell: int,
                max_docs: "int | None", refresh: str, full: bool, discover: "str | None", anchors: tuple,
                entity_class: "str | None", members: tuple, dropped: tuple, slug: "str | None",
                out: "Path | None", model: "str | None", dry_run: bool, compact: bool) -> None:
    """Build (or rebuild) one topic page and its plan: gather per facet cell, map, reduce.

    Subjects are the caller's (`--facet`); slices come from `--by` / `--split` (auto:
    the corpus's shape). Each cell is one survey of its subject in its domain and period,
    `--perCell` deep. Every (document, subject) pair is one map call unless the map cache
    holds it; then one reduce per subject (and child domain) and one for the overview.
    Sends the gathered passages to the configured LLM provider.

    Set questions (spec §6.4): `--discover members --anchor <entity> --entityClass <CLASS>
    --dryRun` lists co-mentioned candidates (mentions, first/last date); keep members with
    `--member` (one subject each, no period slice, plus a cell for the anchors) and record the
    rest with `--drop`.
    """
    _setup_logger()
    from artmind.topics import build

    if discover and not (anchors and entity_class):
        raise click.UsageError("--discover members needs --anchor and --entityClass")
    if anchors and not discover and not members:
        raise click.UsageError("--anchor is for --discover members (or with --member)")
    if max_docs is None:
        max_docs = _resolve_topic_max_docs()
    try:
        result = build.build_topic(topic, _parse_domains(domain), facets=list(facets), by=by, split=split,
                                   per_cell=per_cell, max_docs=max_docs, slug=slug, out=out, model=model,
                                   dry_run=dry_run, refresh=refresh, full=full, suggest=_suggest_subjects,
                                   members=list(members) or None, anchors=list(anchors) or None,
                                   entity_class=entity_class, dropped=tuple(dropped))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


def _suggest_subjects(topic, domains, session):
    """Anchor entities whose names match the topic's words (spec §9.3); [] until built."""
    try:
        from artmind.topics import suggest
    except ImportError:
        return []
    return suggest.suggested_subjects(topic, domains, session)


def _stale_slugs(pages) -> list:
    """Pages to rebuild for `--stale`: a plan's freshness check (spec 2026-11-10 §8.1), else
    (a page built before plans) its sources' staleness."""
    from artmind.topics import freshness, plan_store

    plans, _ = plan_store.list_plans()
    by_slug = {p.spec.slug: p for p in plans}
    out, legacy = [], []
    for page in pages:
        loaded = by_slug.get(page.slug)
        if loaded is None:
            legacy.append(page)
        elif freshness.check(loaded)["status"] == "stale":
            out.append(page.slug)
    reasons = _page_reasons(legacy)
    return out + [p.slug for p in legacy if reasons.get(p.slug)]


def _plan_build_args(slug: str, directory: Path) -> dict:
    """Build arguments for SLUG from its plan, else (a page built before plans) from its page."""
    from artmind.topics import build, plan_store, store
    from artmind.topics.plan import PlanError

    try:
        loaded = plan_store.load_plan(slug)
    except PlanError as exc:
        if (plan_store.plans_dir() / slug).is_dir():
            raise click.ClickException(str(exc)) from exc
        page = store.read_page(directory, slug)
        if page is None:
            raise click.ClickException(f"no topic plan or page {slug!r}") from exc
        return build.plan_from_page(page)
    return build.args_from_plan(loaded.spec)


@topic_group.command("refresh")
@click.argument("slug", required=False)
@click.option("--stale", "only_stale", is_flag=True, help="Rebuild every stale page")
@click.option("--all", "every", is_flag=True, help="Rebuild every page")
@click.option("--full", "full", is_flag=True, help="Ignore the map cache: map every document again")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Folder (default: <vault>/_Topics)")
@dry_run_option("Show what would be rebuilt (grid, calls, cost); write nothing")
@compact_option
def topic_refresh(slug: "str | None", only_stale: bool, every: bool, full: bool, out: "Path | None", dry_run: bool,
                  compact: bool) -> None:
    """Rebuild pages from their plan (the gather runs again; cached map answers are reused)."""
    if sum(bool(x) for x in (slug, only_stale, every)) != 1:
        raise click.UsageError("give one of SLUG, --stale or --all")
    _setup_logger()
    from artmind.topics import build

    directory, pages = _topic_pages(out)
    if slug:
        slugs = [slug]
    else:
        if only_stale:
            slugs = _stale_slugs(pages)
        else:
            slugs = [p.slug for p in pages]
    results = []
    for s in slugs:
        args = _plan_build_args(s, directory)
        try:
            results.append(build.build_topic(args.pop("topic"), args.pop("domains"), slug=s, out=directory,
                                             dry_run=dry_run, full=full, **args))
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
    payload = {"refreshed": results}
    effects = [r["effect"] for r in results if r.get("effect")]
    if effects:
        written = [r["slug"] for r in results if r.get("effect", {}).get("changes")]
        calls = sum(e["llm"]["calls"] for e in effects)
        cost = round(sum(e["llm"].get("est_cost_usd") or 0 for e in effects), 4)
        effect = Effect(
            summary=f"Rebuild {len(written)} topic page(s) and plan(s) ({calls} LLM call(s)).",
            changes=[Change("topic_write", 2 * len(written), written)] if written else [],
            llm_calls=calls, est_cost_usd=cost,
            llm_model=next((e["llm"]["model"] for e in effects if e["llm"]["model"]), None),
            reversible=False,
            travels=True,
            records=[rec for e in effects for rec in e["records"]],
        )
        payload = with_effect(payload, effect, dry_run=dry_run)
    _echo_json(payload, compact)


@topic_group.command("delete")
@click.argument("slug")
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Folder (default: <vault>/_Topics)")
@dry_run_option("Report the page that would be deleted; delete nothing")
@compact_option
def topic_delete(slug: str, out: "Path | None", compact: bool, dry_run: bool) -> None:
    """Delete one topic page (its `## My notes` go with it)."""
    from artmind.topics import store

    directory, _ = _topic_pages(out)
    page = store.read_page(directory, slug)
    if page is None:
        raise click.ClickException(f"no topic page {slug!r} in {directory}")
    path = directory / (slug + ".md")
    has_notes = bool(page.notes.strip())
    effect = Effect(
        summary=f"delete topic page {slug!r}" + (" and its `## My notes`" if has_notes else ""),
        changes=[Change("topic_delete", 1, [slug])],
        travels=out is None,  # the default folder is the vault's `_Topics/`, committed with it
        records=[str(path)],
    )
    payload = {"slug": slug, "deleted": str(path)}
    if dry_run:
        _echo_json(with_effect(payload, effect, dry_run=True), compact)
        return
    store.delete_page(directory, slug)
    click.echo(f"deleted {path}", err=True)
    _echo_json(with_effect(payload, effect), compact)


# ── artmind traces ─────────────────────────────────────────────────────────────


@cli.group("traces")
def traces_group() -> None:
    """Inspect recorded query traces: admin-console turns and benchmark questions.

    Every admin-console turn and benchmark question is recorded in this machine's
    registry DB: the agent's events, one span per `artmind query` call (command,
    args, rows, evidence ids, LLM calls), and whether the graph's attempts fell
    through to vector search. `triage` ranks turns worth reviewing, `show`
    prints one turn's evidence chain, `stats` tracks graph-to-vector
    fall-through per domain. Never synced, never committed.
    """
    pass


def _since_option(func):
    return click.option("--since", default=None, help="Only turns since: 7d, 24h or an ISO date")(func)


@traces_group.command("list")
@click.option("--source", type=click.Choice(["admin", "benchmark"]), default=None)
@click.option("--rating", type=click.Choice(["good", "partial", "wrong", "unrated"]), default=None)
@click.option("--domain", "domain", multiple=True, help="Only turns touching this domain (repeatable; comma-splittable)")
@_since_option
@click.option("--limit", type=int, default=20, show_default=True)
@compact_option
def traces_list(source, rating, domain, since, limit, compact) -> None:
    """One line per turn, newest first: id, time, rating, question, cost."""
    from artmind.traces import analysis, store

    try:
        since_ts = analysis.parse_since(since)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    domains = set(_parse_repeatable(domain))
    # Push the limit down to the DB when there are no Python-side filters so
    # the store does not fetch an unbounded result set.
    filtered = rating is not None or bool(domains)
    turns = []
    rows_total = 0 if filtered else store.count_turns(source=source, since=since_ts)
    for t in store.list_turns(source=source, since=since_ts, limit=None if filtered else limit):
        if rating == "unrated" and t["rating"] is not None:
            continue
        if rating not in (None, "unrated") and t["rating"] != rating:
            continue
        if domains and not domains & set(t.get("domains") or []):
            continue
        if filtered:
            rows_total += 1
        if len(turns) < limit:
            turns.append({k: t[k] for k in ("trace_id", "source", "session_id", "started_at", "rating", "question",
                                            "turns", "cost_usd", "fell_through", "answer_basis", "status")})
    _echo_json({"command": "traces_list", "turns": turns, "rows_total": rows_total,
                "truncated": rows_total > len(turns)}, compact)


@traces_group.command("show")
@click.argument("trace_id")
@compact_option
def traces_show(trace_id, compact) -> None:
    """One turn's full evidence chain: events in order, CLI spans under the
    Bash call that ran them (with evidence and LLM calls), feedback."""
    from artmind.traces import analysis

    shown = analysis.show(trace_id)
    if shown is None:
        raise click.ClickException(f"no trace {trace_id}")
    _echo_json(shown, compact)


@traces_group.command("triage")
@_since_option
@click.option("--limit", type=int, default=20, show_default=True)
@compact_option
def traces_triage(since, limit, compact) -> None:
    """Rank unreviewed turns worth reviewing: rated wrong, then partial, then
    unrated turns by signal score; graph misses rated good come last. Signals
    include views_skipped / views_late (saved views not checked before other queries)
    and plan_disagreed_high (a high-confidence shadow plan whose first traced step
    the agent did not run)."""
    from artmind.traces import analysis

    try:
        items = analysis.triage(since=analysis.parse_since(since), limit=limit)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"command": "traces_triage", "items": items}, compact)


@traces_group.command("feedback")
@click.argument("trace_id")
@click.option("--rating", type=click.Choice(["good", "partial", "wrong"]), required=True)
@click.option("--expected", default=None, help="What the answer should have said")
@click.option("--note", default=None, help="A free-text note on the turn")
@compact_option
def traces_feedback(trace_id, rating, expected, note, compact) -> None:
    """Rate a turn (one rating per trace; a repeat replaces it)."""
    from artmind.traces import store

    try:
        store.add_feedback(trace_id, rating, expected, note)
    except KeyError:
        raise click.ClickException(f"no trace {trace_id}") from None
    click.echo(f"{trace_id}: {rating}", err=True)
    _echo_json({"trace_id": trace_id, "rating": rating, "expected": expected, "note": note}, compact)


@traces_group.command("stats")
@click.option("--domain", "domain", multiple=True, help="Only these domains (repeatable; comma-splittable)")
@_since_option
@click.option("--by", type=click.Choice(["week", "day", "all"]), default="week", show_default=True)
@compact_option
def traces_stats(domain, since, by, compact) -> None:
    """Per domain and period: turns, fall-through rate, graph-miss rate, graph
    productivity, answer basis split, graph attempts before a fall-through,
    views-first compliance (views checked first / late / skipped, views run,
    views listed but unused) and a plan_shadow block (shadow statuses, share of
    high-confidence plans, how often the agent ran the plan's first step: all,
    high, low, first turn, follow-up, by rating)."""
    from artmind.traces import analysis

    try:
        rows = analysis.stats(domain=_parse_repeatable(domain) or None, since=analysis.parse_since(since), by=by)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json({"command": "traces_stats", "by": by, "rows": rows}, compact)


@traces_group.command("compare")
@click.option("--baseline", "baseline", required=True,
              help="Two or more classic benchmark run ids (or unique prefixes), comma-separated")
@click.option("--baselineVault", "baseline_vault", type=click.Path(path_type=Path, file_okay=False), default=None,
              help="Read the --baseline runs from this other vault's registry (read-only); --variant stays in this vault")
@click.option("--variant", "variant", default=None, help="A run to judge against every baseline run")
@click.option("--questions", "questions_file", type=click.Path(path_type=Path, exists=True), default=None,
              help="Questions file whose evaluation comments (tiered expected answers) replace the ones stored with the runs")
@click.option("--judge", "use_judge", is_flag=True, help="Judge answers pairwise with the LLM (needs ARTMIND_COMPARE_JUDGE=1 or --allowJudge)")
@click.option("--grade", "use_grade", is_flag=True, help="Grade every answer against its tiered expected answer with the LLM (same consent)")
@click.option("--allowJudge", "allow_judge", is_flag=True, help="Allow judge and grader for this call: they send questions and answers to the configured LLM provider")
@click.option("--model", "model", default=None, help="Judge model (default: ARTMIND_KG_LLM_MODEL)")
@click.option("--labels", "labels_file", type=click.Path(path_type=Path), default=None,
              help="Labels file for answer reach (default: <vault>/benchmarking/plan_labels.yaml when present)")
@compact_option
def traces_compare(baseline, baseline_vault, variant, questions_file, use_judge, use_grade, allow_judge, model, labels_file,
                   compact) -> None:
    """Compare classic baseline runs, and optionally a variant, on the same questions (spec 2026-11-08 §3).

    Prints measures, the band, grades, the variant gate and `sections` (answers by grade band, or by rating
    without --grade, per section of the questions file: the heading above its questions, else `(all)`).
    Questions, answers and reasons never reach stdout; they go to <ARTMIND_HOME>/logs/compare-*.json (private).

    --baselineVault PATH reads the baseline runs from another vault's registry, read-only; pairs are still
    matched by question text. Judge and grader caches stay in this vault. A baseline registry with no trace
    tables yields answers only, with a warning.
    """
    from artmind import benchmark
    from artmind.traces import compare as cmp
    from artmind.traces import gate as gate_mod
    from artmind.traces import tiers as tiers_mod

    refs = [r.strip() for r in baseline.split(",") if r.strip()]
    if len(refs) < 2:
        raise click.ClickException("--baseline takes at least two run ids")
    if (use_judge or use_grade) and not (allow_judge or os.environ.get("ARTMIND_COMPARE_JUDGE") == "1"):
        raise click.ClickException("--judge and --grade send questions and answers to the LLM provider: set "
                                   "ARTMIND_COMPARE_JUDGE=1 in this vault's config, or pass --allowJudge")
    expected = None
    if questions_file is not None:
        expected = {q["question"]: q["eval_comment"] for q in benchmark._parse_questions_file(questions_file)
                    if q.get("eval_comment")}
    load_warnings: list[str] = []
    try:
        if baseline_vault is not None:
            from artmind import vault as vault_mod

            root = Path(baseline_vault).expanduser()
            if not vault_mod.is_vault(root):
                raise click.ClickException(f"--baselineVault {root} is not an artmind vault")
            db_path = vault_mod.VaultLayout(root).registry_db
            runs = cmp.load_runs(refs, db_path=db_path, warnings=load_warnings)
            if variant:
                runs += cmp.load_runs([variant])
        else:
            runs = cmp.load_runs(refs + ([variant] if variant else []))
    except cmp.CompareError as exc:
        raise click.ClickException(str(exc)) from exc
    base, var = runs[:len(refs)], (runs[-1] if variant else None)
    labels = _compare_labels(labels_file)
    measures = [{**cmp.measures(r), "answer_reach": cmp.answer_reach(r, labels) if labels else None} for r in runs]
    out = {"runs": [r.run_id for r in runs], "measures": measures, "band": None, "grades": None, "variant": None,
           "flagged": None, "model": None, "detail_file": None}
    detail: dict = {"runs": out["runs"], "pairs": {}, "grades": {}}
    out["warnings"] = list(load_warnings)
    llm = chosen = None
    if use_judge or use_grade:
        from artmind.traces import judge

        llm, chosen = judge.default_llm(model)
        out["model"] = chosen
    # Everything is keyed by the normalised question text, so runs that asked other question sets, in another
    # order or under other seq numbers still line up. A repeated question within a run keeps its first answer.
    import dataclasses

    def _dedupe(run):
        seen, keep = set(), {}
        for s_, q in sorted(run.questions.items()):
            k = cmp._norm_q(q["question"])
            if k in seen:
                out["warnings"].append(f"run {run.run_id[:8]}: question {q['qid'] or s_} repeats an earlier one; "
                                       "its first answer is used")
                continue
            seen.add(k)
            keep[s_] = q
        return dataclasses.replace(run, questions=keep, answers={s_: run.answers[s_] for s_ in keep})

    uruns = [_dedupe(r) for r in runs]
    ubase, uvar = uruns[:len(refs)], (uruns[-1] if variant else None)
    qid_of: dict[str, str] = {}
    qtext: dict[str, str] = {}
    exp_of: dict[str, str | None] = {}
    over = {cmp._norm_q(k): v for k, v in (expected or {}).items()}
    for run in uruns:
        for s_, q in run.questions.items():
            k = cmp._norm_q(q["question"])
            qid_of.setdefault(k, q["qid"] or str(s_))
            qtext.setdefault(k, q["question"])
            if exp_of.get(k) is None:
                exp_of[k] = over.get(k) or q["eval_comment"]
    exp_all = {k: v for k, v in exp_of.items() if v}

    def judged(left, right):
        pairs, only_l, only_r = cmp.pair_by_text(left, right, expected=exp_all)
        verdicts = {cmp._norm_q(p.question): judge.cached_judge(left.run_id, right.run_id, p.seq, p.question,
                                                                 p.expected, p.left.answer, p.right.answer,
                                                                 llm=llm, model=chosen) for p in pairs}
        detail["pairs"][f"{left.run_id}__{right.run_id}"] = {
            "only_left": only_l, "only_right": only_r,
            "questions": [{"seq": p.seq, "qid": p.qid, "verdict": verdicts[cmp._norm_q(p.question)].verdict,
                           "better": verdicts[cmp._norm_q(p.question)].better,
                           "reason": verdicts[cmp._norm_q(p.question)].reason} for p in pairs]}
        n_unjudged = sum(1 for v in verdicts.values() if v.verdict == "unjudged")
        out["pairs"].append({"left": left.run_id, "right": right.run_id, "pairs": len(pairs),
                             "judged": len(pairs) - n_unjudged, "unjudged": n_unjudged})
        return {k: {"verdict": v.verdict, "better": v.better} for k, v in verdicts.items()}

    out["pairs"] = []
    found: dict[str, dict[str, set]] = {}
    if use_grade:
        from artmind.traces import grade as grade_mod

        out["grades"] = {}
        for run in uruns:
            counts = {g: 0 for g in ("correct", "partial", "wrong", "ungraded")}
            got = total = 0
            found[run.run_id] = {}
            for s_, q in sorted(run.questions.items()):
                k = cmp._norm_q(q["question"])
                t = tiers_mod.parse(exp_of.get(k))
                g = grade_mod.cached_grade(run.run_id, s_, q["question"], t, run.answers[s_].answer,
                                           llm=llm, model=chosen)
                counts[g.grade] += 1
                if g.grade != "ungraded":
                    got, total = got + len(g.must_found), total + len(t.must)
                if g.grade != "ungraded" or run is uvar:
                    found[run.run_id][k] = set(g.must_found)
                detail["grades"].setdefault(run.run_id, []).append(
                    {"seq": s_, "qid": q["qid"], "grade": g.grade, "must_missed": list(g.must_missed),
                     "must_not_hit": list(g.must_not_hit), "reason": g.reason})
            out["grades"][run.run_id] = {"counts": counts, "must": {"found": got, "total": total},
                                         "questions": len(run.questions),
                                         "graded": len(run.questions) - counts["ungraded"],
                                         "ungraded": counts["ungraded"]}
    flagged: set = set()
    if use_judge:
        baseline_pairs = {}
        for i, left in enumerate(ubase):
            for right in ubase[i + 1:]:
                verdicts = judged(left, right)
                baseline_pairs[(left.run_id, right.run_id)] = verdicts
                flagged |= {qid_of[k] for k, v in verdicts.items() if v["verdict"] == "material"}
        out["band"] = gate_mod.band(baseline_pairs)
        if uvar is not None:
            vpairs = {left.run_id: judged(left, uvar) for left in ubase}
            g = gate_mod.evaluate_variant(
                out["band"], vpairs,
                baseline_found={r.run_id: found[r.run_id] for r in ubase} if use_grade else {},
                variant_found=found.get(uvar.run_id) if use_grade else None)
            worse = sorted(qid_of[k] for k in g["worse_than_all"])
            lost_items = {qid_of[k]: items for k, items in g["lost_must_items"].items()}
            gate_out = {x: g[x] for x in ("passed", "above_band", "balances", "rows")}
            gate_out.update({"worse_than_all": worse, "lost_must": {q: len(i) for q, i in sorted(lost_items.items())},
                             "variant_missing": sorted(qid_of[k] for k in g["variant_missing"])})
            flagged |= set(worse) | set(lost_items)
            detail["gate"] = {"lost_must_items": lost_items}
            out["variant"] = {"run": uvar.run_id, "contract": uvar.contract, "graded": g["graded"],
                              "gate": gate_out}
    if use_grade:
        flagged |= {q["qid"] for rows in detail["grades"].values() for q in rows if q["grade"] == "wrong"}
    out["sections"] = _compare_sections(uruns, ubase, uvar, questions_file, detail, out["warnings"])
    # Spec 2026-11-10 §10: a turn that ran a topic plan matching its question is flagged (a fact).
    from artmind.traces import topic_flags

    with_plan = topic_flags.flags(uruns)
    out["topic_plan_turns"] = [{"run": f["run"], "qid": f["qid"]} for f in with_plan]  # slugs: detail file only
    detail["topic_plan_turns"] = with_plan
    for f in with_plan:
        for rows in [detail["grades"].get(f["run"]) or []]:
            for q in rows:
                if q["seq"] == f["seq"]:
                    q["topic_plan"] = f["slug"]
    flagged |= {f["qid"] for f in with_plan}
    if use_judge or use_grade:
        out["flagged"] = sorted(q for q in flagged if q)
        out["detail_file"] = str(_write_compare_detail(detail))
    _echo_json(out, compact)


def _compare_sections(uruns, ubase, uvar, questions_file, detail, warnings) -> list[dict]:
    """Per section of the questions file: question count and answers by band for the baseline runs (summed) and
    the variant. Bands are the grades when `--grade` ran, else the stored ratings. Counts and section titles
    only. The file is `--questions`, else the variant run's `source_path` when readable, else one `(all)`."""
    from artmind import benchmark
    from artmind.traces import compare as cmp

    path = questions_file
    if path is None and uvar is not None and uvar.source_path:
        path = Path(uvar.source_path)
    sections_of: dict[str, str] = {}
    if path is not None and Path(path).is_file():
        try:
            sections_of = benchmark.question_sections(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            warnings.append("the questions file could not be read: sections are not split")
    graded = {rid: {r["seq"]: r["grade"] for r in rows} for rid, rows in (detail.get("grades") or {}).items()}
    bands = ("correct", "partial", "wrong", "ungraded") if graded else ("good", "partial", "wrong", "unrated")

    def band_of(run, seq):
        if graded:
            return graded.get(run.run_id, {}).get(seq, "ungraded")
        r = run.answers[seq].rating
        return r if r in bands else "unrated"

    def tally(runs):
        table: dict[str, dict] = {}
        for run in runs:
            for seq, q in run.questions.items():
                sec = sections_of.get(cmp._norm_q(q["question"]), "(all)" if not sections_of else "(not in file)")
                row = table.setdefault(sec, {b: 0 for b in bands})
                row[band_of(run, seq)] += 1
        return table

    base_t, var_t = tally(ubase), tally([uvar] if uvar is not None else [])
    asked: dict[str, set] = {}
    for run in uruns:
        for q in run.questions.values():
            k = cmp._norm_q(q["question"])
            asked.setdefault(sections_of.get(k, "(all)" if not sections_of else "(not in file)"), set()).add(k)
    order = list(dict.fromkeys([*sections_of.values(), *asked]))
    return [{"section": sec, "questions": len(asked.get(sec, ())),
             "baseline": base_t.get(sec, {b: 0 for b in bands}),
             "variant": var_t.get(sec) if uvar is not None else None}
            for sec in order if sec in asked]


def _compare_labels(labels_file):
    from artmind import benchmark_labels

    if labels_file is not None and not labels_file.is_file():
        raise click.ClickException(f"labels file not found: {labels_file}")
    path = labels_file or benchmark_labels.default_path()
    if path is None or not path.is_file():
        return []
    try:
        return benchmark_labels.load_labels(path)
    except benchmark_labels.LabelError as exc:
        raise click.ClickException(f"invalid labels file {path}: {exc}") from exc


def _write_compare_detail(report: dict) -> Path:
    from datetime import datetime

    path = Path(LOGS_DIR) / f"compare-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=list), encoding="utf-8")
    return path


@traces_group.command("misses")
@_since_option
@click.option("--run", "run_refs", multiple=True,
              help="Only turns of this benchmark run (id or unique prefix; repeatable; comma-splittable)")
@click.option("--source", type=click.Choice(["admin", "benchmark"]), default=None)
@compact_option
def traces_misses(since, run_refs, source, compact) -> None:
    """Derive miss records from stored turns (spec 2026-11-08 §4.1): vocabulary, reformulation, identity, scope,
    structure, answer, user-stated. No LLM call. Records hold questions, phrases and names, so they go to
    <ARTMIND_HOME>/logs/misses/ (private); stdout carries counts only."""
    from datetime import datetime

    from artmind.traces import analysis, compare
    from artmind.traces import misses as misses_mod

    try:
        since_ts = analysis.parse_since(since)
        records, turns = misses_mod.load_and_derive(since=since_ts, run_refs=_parse_repeatable(run_refs),
                                                    source=source)
    except (ValueError, compare.CompareError) as exc:
        raise click.ClickException(str(exc)) from exc
    path = Path(LOGS_DIR) / "misses" / f"misses-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(m.to_dict(), ensure_ascii=False) + "\n" for m in records),
                    encoding="utf-8")
    _echo_json({**misses_mod.summarise(records, turns), "records_file": str(path)}, compact)


@traces_group.command("prune")
@click.option("--days", type=int, default=None, help="Retention in days (default: ARTMIND_TRACE_RETENTION_DAYS or 90)")
@dry_run_option("Count the turns that would be deleted; delete none")
@compact_option
def traces_prune(days, compact, dry_run) -> None:
    """Delete turns older than the retention window that have no feedback and no review."""
    from artmind.traces import store

    retention = days if days is not None else int(os.environ.get("ARTMIND_TRACE_RETENTION_DAYS", "90"))
    count = store.prune(retention, dry_run=dry_run)
    from artmind import result_store

    results = result_store.prune_files(LOGS_DIR / "results", max_age_s=None, dry_run=dry_run)
    effect = Effect(
        summary=f"delete {count} trace turn(s) older than {retention} days (no feedback, no review)"
                f" and {results} stored query result file(s)",
        changes=[Change("trace_delete", count, [])],
    )
    _echo_json(with_effect({"pruned": count, "results_pruned": results}, effect, dry_run=dry_run), compact)


# ── artmind review ────────────────────────────────────────────────────────────


@cli.group("review")
def review_group() -> None:
    """Review dossiers: diagnosed query failures and the fixes they propose.

    One markdown file per review under <vault>/.artmind/reviews/ -- committed
    with the vault's private repo (~/.artmind/reviews/ outside a vault). A
    dossier holds private corpus evidence: never paste it into the public code
    checkout; `leakcheck` scans a checkout diff for leaks. Driven by the
    artmind-review skill, run from Claude Code in the checkout with
    ARTMIND_VAULT=<vault>. Status lives in each file; `reindex` rebuilds the
    local index from them. `shape` and `reextract` support the shape audit and
    prove a schema or prompt fix before any re-ingest.
    """
    pass


def _load_dossier(review_id):
    from artmind.reviews import dossier as dz

    try:
        return dz.load(review_id)
    except dz.DossierError as exc:
        raise click.ClickException(str(exc)) from exc


@review_group.command("new")
@click.argument("trace_id")
@click.option("--stage", type=click.Choice(STAGES), default=None, help="Verdict, if already known")
@click.option("--element", "elements", multiple=True,
              help="Schema element domain/Class[.prop|-REL->] (repeatable; comma-splittable)")
@click.option("--force", is_flag=True, help="Open another dossier even if the trace already has an open one")
@compact_option
@unbuilt_dry_run_option
def review_new(trace_id, stage, elements, force, compact) -> None:
    """Scaffold a dossier from a recorded trace (symptom, retrieval path, private terms)."""
    from artmind.reviews import dossier as dz
    from artmind.reviews import index, scaffold

    if not force:
        existing = scaffold.open_reviews_for(trace_id)
        if existing:
            raise click.ClickException(
                f"trace {trace_id} already has open review(s): {', '.join(existing)} (use --force)")
    try:
        d = scaffold.scaffold(trace_id, stage=stage, elements=_parse_repeatable(elements))
    except dz.DossierError as exc:
        raise click.ClickException(str(exc)) from exc
    path = dz.save(d)
    try:
        index.index_dossier(d, path)
    except Exception as exc:
        raise click.ClickException(
            f"dossier {d.review_id} saved at {path}, but indexing it failed: {exc} -- run `artmind review reindex` later"
        ) from exc
    _echo_json({"review_id": d.review_id, "path": str(path)}, compact)


@review_group.command("list")
@click.option("--status", type=click.Choice(STATUSES), default=None)
@click.option("--stage", type=click.Choice(STAGES), default=None)
@click.option("--element", default=None, help="Substring of a schema element")
@compact_option
def review_list(status, stage, element, compact) -> None:
    """Dossiers in this vault's reviews folder, read from the files."""
    from artmind.reviews import dossier as dz

    reviews, invalid = [], []
    for path, d, error in dz.iter_dossiers():
        if error:
            invalid.append({"path": str(path), "error": error})
            continue
        meta = d.meta
        if status and meta.get("status") != status:
            continue
        if stage and meta.get("stage") != stage:
            continue
        if element and not any(element in str(e) for e in meta.get("elements") or []):
            continue
        reviews.append({k: meta.get(k) for k in ("review_id", "status", "stage", "elements", "trace_ids",
                                                 "created", "updated")} | {"path": str(path)})
    _echo_json({"command": "review_list", "reviews": reviews, "invalid": invalid}, compact)


@review_group.command("show")
@click.argument("review_id")
@click.option("--markdown", is_flag=True, help="Print the dossier file as is")
@compact_option
def review_show(review_id, markdown, compact) -> None:
    """One dossier: frontmatter and sections as JSON, or the raw file."""
    d = _load_dossier(review_id)
    if markdown:
        click.echo(d.path.read_text(encoding="utf-8"), nl=False)
        return
    _echo_json({"meta": d.meta, "sections": d.sections, "path": str(d.path)}, compact)


@review_group.command("status")
@click.argument("review_id")
@click.argument("status", type=click.Choice(STATUSES))
@click.option("--note", default=None, help="Why, for the dossier's Log")
@compact_option
def review_status(review_id, status, note, compact) -> None:
    """Move a dossier to a new status; the change is logged in the dossier."""
    from artmind.reviews import dossier as dz
    from artmind.reviews import index

    d = _load_dossier(review_id)
    old = d.meta.get("status") or "open"
    d.meta["status"] = status
    dz.append_log(d, f"status {old} → {status}" + (f": {note}" if note else ""))
    path = dz.save(d)
    index.index_dossier(d, path)
    click.echo(f"{review_id}: {old} → {status}", err=True)
    _echo_json({"review_id": review_id, "from": old, "to": status, "note": note, "path": str(path)}, compact)


@review_group.command("validate")
@click.argument("review_id")
@compact_option
def review_validate(review_id, compact) -> None:
    """Check a dossier is complete for its stage; exits 1 on errors."""
    from artmind.reviews.validate import validate

    result = validate(_load_dossier(review_id))
    _echo_json(result, compact)
    if not result["ok"]:
        raise SystemExit(1)


@review_group.command("reindex")
@compact_option
def review_reindex(compact) -> None:
    """Rebuild the local review index from the dossier files."""
    from artmind.reviews.index import reindex

    _echo_json(reindex(), compact)


@review_group.command("leakcheck")
@click.argument("review_id")
@click.option("--base", default="HEAD", show_default=True, help="Compare the working tree with this ref, e.g. master")
@click.option("--repo", default=".", show_default=True, type=click.Path(file_okay=False, exists=True),
              help="The code checkout to scan")
@compact_option
def review_leakcheck(review_id, base, repo, compact) -> None:
    """Scan a checkout's added lines for the dossier's private terms and quoted text; exits 1 on a hit."""
    from artmind.reviews.leakcheck import LeakcheckError, leakcheck

    # run_command logs every git call at DEBUG; keep stderr for real errors.
    logger.disable("utils")
    try:
        result = leakcheck(_load_dossier(review_id), repo, base)
    except LeakcheckError as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        logger.enable("utils")
    _echo_json(result, compact)
    if not result["ok"]:
        raise SystemExit(1)


@review_group.command("shape")
@click.argument("trace_id", required=False)
@click.option("--chunk", "chunks", multiple=True, help="Evidence chunk id (repeatable; comma-splittable); default: the chunks the answer cited")
@click.option("--domain", default=None, help="Domain (default: the trace's)")
@click.option("--pattern", default=None, help="Answerability pattern: JSON, or @path to a JSON file")
@compact_option
def review_shape(trace_id, chunks, domain, pattern, compact) -> None:
    """The shape-audit bundle for a trace's evidence chunks: numbered source sentences,
    the graph subgraph extracted from them (+1 hop), their staging entries, the schema
    sections involved, and optionally an answerability check against graph and staging."""
    from artmind.reviews import answerability, shape

    try:
        parsed = answerability.load_pattern_arg(pattern) if pattern else None
        result = shape.bundle(trace_id=trace_id, domain=domain, chunk_ids=_parse_repeatable(chunks), pattern=parsed)
    except (shape.ShapeError, answerability.PatternError) as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@review_group.command("reextract")
@click.argument("trace_id", required=False)
@click.option("--chunk", "chunks", multiple=True, help="Evidence chunk id (repeatable; comma-splittable); default: the chunks the answer cited")
@click.option("--domain", default=None, help="Domain (default: the trace's)")
@click.option("--schema", "schema_path", default=None, type=click.Path(dir_okay=False, exists=True),
              help="Proposed schema YAML (a full schema file); default: the current schema")
@click.option("--meta", "meta_path", default=None, type=click.Path(dir_okay=False, exists=True),
              help="Proposed meta.yaml (prompt templates); default: the current one")
@click.option("--maxChunks", "max_chunks", type=int, default=5, show_default=True, help="At most this many chunks (3 LLM calls each)")
@click.option("--pattern", default=None, help="Answerability pattern: JSON, or @path to a JSON file")
@click.option("--model", default=None, help="Extraction model (default: ARTMIND_KG_LLM_MODEL)")
@compact_option
def review_reextract(trace_id, chunks, domain, schema_path, meta_path, max_chunks, pattern, model, compact) -> None:
    """Dry-run re-extraction of evidence chunks under a proposed schema/prompt: a shape
    diff against current staging, plus answerability before and after. Writes nothing.
    Run once without --schema/--meta to see how much LLM variance alone moves the diff."""
    from artmind.reviews import answerability, reextract

    try:
        parsed = answerability.load_pattern_arg(pattern) if pattern else None
        result = reextract.reextract(trace_id=trace_id, domain=domain, chunk_ids=_parse_repeatable(chunks),
                                     schema_path=schema_path, meta_path=meta_path, max_chunks=max_chunks,
                                     pattern=parsed, model=model)
    except (reextract.ReextractError, answerability.PatternError) as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@review_group.command("shape-report")
@click.option("--domain", default=None, help="Only elements of this domain (required with --sample)")
@click.option("--all", "all_statuses", is_flag=True, help="Include fixed, verified and dismissed dossiers")
@click.option("--sample", "sample_n", type=int, default=None, help="Also sample N random chunks of --domain")
@click.option("--seed", type=int, default=None, help="Random seed for --sample (repeatable samples)")
@compact_option
def review_shape_report(domain, all_statuses, sample_n, seed, compact) -> None:
    """Shape findings of open dossiers grouped by schema element, most-seen first --
    one systemic problem should be one dossier. With --sample, random chunks of the
    domain with mechanical signals (lost at commit, isolated) to audit proactively."""
    from artmind.reviews import aggregate, sample
    from artmind.reviews.dossier import STATUSES as ALL

    if sample_n is not None and not domain:
        raise click.ClickException("--sample needs --domain")
    payload = {"elements": aggregate.shape_report(domain=domain, statuses=ALL if all_statuses else aggregate.ACTIVE)}
    if sample_n is not None:
        payload["sample"] = sample.sample(domain, sample_n, seed=seed)
    _echo_json(payload, compact)


@review_group.command("attach")
@click.argument("review_id")
@click.argument("trace_id")
@compact_option
@unbuilt_dry_run_option
def review_attach(review_id, trace_id, compact) -> None:
    """Add another symptom trace to an open dossier (one problem, one dossier)."""
    from artmind.reviews import dossier as dz
    from artmind.reviews import index, scaffold

    d = _load_dossier(review_id)
    try:
        scaffold.attach(d, trace_id)
    except dz.DossierError as exc:
        raise click.ClickException(str(exc)) from exc
    path = dz.save(d)
    index.index_dossier(d, path)
    click.echo(f"{review_id}: attached trace {trace_id} ({len(d.meta['trace_ids'])} traces)", err=True)
    _echo_json({"review_id": review_id, "trace_id": trace_id, "trace_ids": list(d.meta["trace_ids"]),
                "path": str(path)}, compact)


@review_group.command("regressions")
@click.option("--status", "statuses", multiple=True, type=click.Choice(STATUSES),
              help="Only dossiers with this status (repeatable); default: all")
@compact_option
def review_regressions(statuses, compact) -> None:
    """Every dossier's regression question as one benchmark-format markdown file
    (stderr; the same text is the `markdown` key of the JSON on stdout)."""
    from artmind.reviews.verify import regressions_markdown

    markdown = regressions_markdown(statuses=statuses or None)
    click.echo(markdown, nl=False, err=True)
    _echo_json({"markdown": markdown}, compact)


@review_group.command("prompt")
@click.argument("review_id")
@click.option("--base", default="master", show_default=True, help="Branch the coding session starts from and leakchecks against")
@click.option("--force", is_flag=True, help="Print it even if the dossier does not pass `review validate`")
@compact_option
def review_prompt(review_id, base, force, compact) -> None:
    """The ready-to-paste prompt that hands a dossier's fix to a coding session:
    read the dossier, do its Agent prompt task on a new branch, keep the privacy
    rules, leakcheck before committing, do not merge. Holds no dossier content."""
    from artmind.reviews.handoff import coding_prompt
    from artmind.reviews.validate import validate

    d = _load_dossier(review_id)
    result = validate(d)
    if not result["ok"] and not force:
        raise click.ClickException(
            f"{review_id} does not pass `artmind review validate`: " + "; ".join(result["errors"])
            + " -- finish the dossier first (or pass --force)")
    prompt = coding_prompt(d, base=base)
    click.echo(prompt, nl=False, err=True)
    _echo_json({"review_id": review_id, "base": base, "prompt": prompt}, compact)


@review_group.command("verify")
@click.argument("review_id")
@click.option("--runId", "run_id", default=None, help="Compare an existing one-question benchmark run instead of running one")
@click.option("--backend", type=click.Choice(["claude-sdk", "acp"]), default="claude-sdk", show_default=True)
@compact_option
def review_verify(review_id, run_id, backend, compact) -> None:
    """Re-run the dossier's regression question as a one-question benchmark and set the
    new trace beside the original. Mechanical checks only; grade the answer against the
    evaluation comment, then `review status <id> verified`. Runs the agent: costs a turn."""
    from artmind.reviews import dossier as dz
    from artmind.reviews import verify

    try:
        result = verify.verify(review_id, run_id=run_id, backend=backend)
    except dz.DossierError as exc:
        raise click.ClickException(str(exc)) from exc
    _echo_json(result, compact)


@cli.group("benchmark")
def benchmark_group() -> None:
    """Run and list question benchmarks headlessly: the same agent the admin console runs.

    Not proxied. A run asks every question of a questions file (`## Qnnn` headings with
    `**Question:**` and `**Evaluation comment:**`) of the query agent and records answers and traces in this
    vault's registry; compare runs with `artmind traces compare`. Runs make LLM calls and send the questions
    to the configured provider.
    """


@benchmark_group.command("run")
@click.option("--questions", "questions_file", required=True, type=click.Path(path_type=Path, dir_okay=False),
              help="Questions file (the admin console's format)")
@click.option("--runs", "runs", type=click.IntRange(1, 5), default=1, show_default=True,
              help="How many runs of the same questions, one after another")
@click.option("--domain", "domain", default=None, help="Domain hint put in front of every question")
@click.option("--contract", "contract", default="classic", show_default=True,
              help="Query skill variant: classic, or X for the artmind-query-X skill")
@click.option("--backend", "backend", type=click.Choice(["claude-sdk", "acp"]), default="claude-sdk",
              show_default=True, help="Agent backend (the admin console's default is claude-sdk)")
@click.option("--name", "name", default=None, help="Label stored with each run")
@dry_run_option("Parse the file and report the agent turns it would take; create no run, call no agent")
@compact_option
def benchmark_run(questions_file, runs, domain, contract, backend, name, dry_run, compact) -> None:
    """Create N runs of a questions file and run them one after another (same agent as the admin console).

    Refuses while any benchmark run of this vault is queued or processing. Prints each run's id, status and
    totals; compare with `artmind traces compare --baseline A,B --variant V`. Each question is one agent turn
    (several LLM calls and query commands); --dryRun reports turns, with no cost estimate.
    """
    _setup_logger()
    from artmind import benchmark
    from artmind.cli_conventions import Change, Effect, with_effect
    from artmind.webui.profiles import BENCHMARK_PROFILE, require_skill, with_contract

    if not questions_file.is_file():
        raise click.ClickException(f"Not a file: {questions_file}")
    questions = benchmark._parse_questions_file(questions_file)
    if not questions:
        raise click.ClickException(f"No questions parsed from {questions_file}")
    try:
        require_skill(with_contract(BENCHMARK_PROFILE, contract))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    active = benchmark._fetch_active_benchmark_runs()
    if active and not dry_run:
        raise click.ClickException(
            f"{len(active)} benchmark run(s) of this vault are queued or running "
            f"({', '.join(r['run_id'][:8] for r in active)}); wait for them, or cancel them in the admin console")
    turns = len(questions) * runs
    effect = Effect(
        summary=f"Run {len(questions)} question(s) {runs} time(s): {turns} agent turn(s) on {backend}, contract {contract}.",
        changes=[Change("benchmark_run", runs, [questions_file.name])],
        llm_calls=turns, llm_model=os.environ.get("ARTMIND_SDK_MODEL") or None, est_cost_usd=None,
        reversible=False, travels=False, records=["benchmark_runs", "benchmark_questions", "trace_turns"])
    result: dict = {"questions": len(questions), "runs_requested": runs, "contract": contract, "backend": backend,
                    "active_runs": [r["run_id"] for r in active],
                    "note": "llm.calls counts agent turns (each makes several LLM calls); est_cost_usd is null: "
                            "no estimator exists for an agent turn"}
    if dry_run:
        _echo_json(with_effect(result, effect, dry_run=True), compact)
        return
    run_ids: list[str] = []
    rows: list[dict] = []
    try:
        for i in range(runs):
            run_id = benchmark._create_benchmark_run(
                source_path=str(questions_file.resolve()), questions=questions, domain_hint=domain,
                backend=backend, name=name, contract=contract)
            run_ids.append(run_id)
            click.echo(f"artmind: benchmark run {i + 1}/{runs} {run_id}", err=True)
            benchmark.run_headless(run_id)
            rows.append(_benchmark_run_row(benchmark._get_benchmark_run(run_id)))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:
        raise click.ClickException(f"run {run_ids[-1] if run_ids else '-'} failed: {exc} "
                                   f"(runs created so far: {', '.join(run_ids) or 'none'})") from exc
    _echo_json(with_effect({**result, "run_ids": run_ids, "runs": rows}, effect), compact)


def _benchmark_run_row(run: dict | None) -> dict:
    run = run or {}
    qs = run.get("questions") or []
    return {"run_id": run.get("run_id"), "status": run.get("status"), "question_count": run.get("question_count"),
            "processed_count": run.get("processed_count"),
            "duration_s": round(sum(q["duration_s"] or 0 for q in qs), 1),
            "cost_usd": round(sum(q["cost_usd"] or 0 for q in qs), 4)}


@benchmark_group.command("list")
@click.option("--limit", "limit", type=click.IntRange(1, 500), default=20, show_default=True,
              help="Most recent runs to show")
@compact_option
def benchmark_list(limit, compact) -> None:
    """List this vault's benchmark runs, newest first (read-only)."""
    from artmind import benchmark
    from artmind.db import _get_db

    conn = _get_db()
    try:
        total = conn.execute("SELECT COUNT(*) FROM benchmark_runs").fetchone()[0]
        cols = ("run_id", "name", "queued_at", "status", "question_count", "processed_count", "contract", "backend")
        rows = [dict(zip(cols, r)) for r in conn.execute(
            f"SELECT {', '.join(cols)} FROM benchmark_runs ORDER BY queued_at DESC LIMIT ?", (limit,))]
    finally:
        conn.close()
    _echo_json({"rows": rows, "rows_total": total, "truncated": total > len(rows)}, compact)


@cli.group("retrieval")
def retrieval_group() -> None:
    """Measure vector-text: a private labelled set and eval runs (spec 2026-10-31 §6).

    Not proxied. Labels and runs hold real questions and corpus ids: they stay in the
    vault (`<vault>/benchmarking/retrieval_labels.yaml`,
    `<vault>/.artmind/logs/retrieval-eval/`), never in a checkout.
    """


@retrieval_group.group("labels")
def retrieval_labels_group() -> None:
    """The labelled set (`<vault>/benchmarking/retrieval_labels.yaml`)."""


def _retrieval_labels_path(file_path: Path | None) -> Path:
    from artmind.retrieval_eval import labels as rl

    path = file_path or rl.default_path()
    if path is None:
        raise click.ClickException("not inside a vault: pass --file")
    return path


@retrieval_labels_group.command("generate")
@click.option("--domain", required=True, help="Domain whose chunks to sample")
@click.option("--count", type=int, default=50, show_default=True, help="Chunks to sample (one question each)")
@click.option("--seed", type=int, default=0, show_default=True, help="Sampling seed (same seed, same chunks)")
@click.option("--file", "file_path", type=click.Path(path_type=Path), default=None,
              help="Labels file. Default: <vault>/benchmarking/retrieval_labels.yaml")
@compact_option
def retrieval_labels_generate(domain: str, count: int, seed: int, file_path: Path | None, compact: bool) -> None:
    """Sample chunks and have the configured LLM write one question each (appended as synthetic).

    Sends the sampled text to the configured provider. From a Claude Code shell run it
    with `env -u ANTHROPIC_BASE_URL` (CLAUDE.md §5).
    """
    from artmind import graph_query
    from artmind.retrieval_eval import generate
    from artmind.retrieval_eval import labels as rl

    path = _retrieval_labels_path(file_path)
    with graph_query.read_session() as session:
        new, warnings = generate.generate_labels(session, domain, count, seed)
    added = rl.append_labels(path, new)
    _echo_json({"command": "retrieval labels generate", "file": str(path),
                "added": [l.id for l in added], "warnings": warnings}, compact)


@retrieval_labels_group.command("validate")
@click.option("--file", "file_path", type=click.Path(path_type=Path), default=None,
              help="Labels file. Default: <vault>/benchmarking/retrieval_labels.yaml")
@click.option("--checkIds", "check_ids", is_flag=True, help="Also check (needs Neo4j) that every chunk and document id exists")
@compact_option
def retrieval_labels_validate(file_path: Path | None, check_ids: bool, compact: bool) -> None:
    """Check every rule of the labels file and report all problems at once (exit 1 on any)."""
    from artmind import graph_query
    from artmind.retrieval_eval import labels as rl

    path = _retrieval_labels_path(file_path)
    try:
        loaded = rl.load_labels(path)
    except rl.LabelError as exc:
        _echo_json({"command": "retrieval labels validate", "file": str(path), "ok": False, "errors": exc.errors}, compact)
        raise SystemExit(1)
    errors: list[str] = []
    if check_ids:
        chunk_ids = sorted({c for l in loaded for c in l.relevant})
        doc_ids = sorted({d for l in loaded for d in l.relevant_docs})
        with graph_query.read_session() as session:
            found_chunks = {r["id"] for r in session.run(
                "UNWIND $ids AS id MATCH (c:DocChunk {id: id}) RETURN id", ids=chunk_ids).data()}
            found_docs = {r["id"] for r in session.run(
                "UNWIND $ids AS id MATCH (d:Document {id: id}) RETURN id", ids=doc_ids).data()}
        errors += [f"chunk {c} not in the graph" for c in chunk_ids if c not in found_chunks]
        errors += [f"document {d} not in the graph" for d in doc_ids if d not in found_docs]
    _echo_json({"command": "retrieval labels validate", "file": str(path), "ok": not errors,
                "labels": len(loaded), "errors": errors}, compact)
    if errors:
        raise SystemExit(1)


@retrieval_group.command("eval")
@click.option("--file", "file_path", type=click.Path(path_type=Path), default=None,
              help="Labels file. Default: <vault>/benchmarking/retrieval_labels.yaml")
@click.option("--topK", "top_k", default="5,20", show_default=True, help="Cut-offs to score (comma-separated)")
@click.option("--compare", "compare_path", type=click.Path(exists=True, path_type=Path), default=None,
              help="An earlier run file to diff against")
@click.option("--retriever", type=click.Choice(["vector-text", "survey"]), default="vector-text", show_default=True,
              help="survey scores survey labels only, by documents covered")
@click.option("--legs", default="D,C,P", show_default=True, help="Survey legs to fuse (D, C, P), for ablations")
# Not shape_option: here --shape picks the shape the retriever under test returns,
# so the help differs from the row-content option the four retrieval commands share.
@click.option("--shape", type=click.Choice(["brief", "full"]), default="full", show_default=True,
              help="Output shape the retriever returns; evidence_visible is measured on it "
                   "(after the ARTMIND_OUTPUT_BUDGET cut when that is set)")
@click.option("--compareShapes", "compare_shapes", is_flag=True, default=False,
              help="Visibility gate (bounded-output spec 4.3): full survey at topDocs 10 vs brief survey at "
                   "topDocs 50 on the same labels; reports evidence_visible for both and gate {needle_ok, survey_ok}")
@compact_option
def retrieval_eval_cmd(file_path: Path | None, top_k: str,
                       compare_path: Path | None, retriever: str, legs: str, shape: str,
                       compare_shapes: bool, compact: bool) -> None:
    """Run every label through vector-text (or survey labels through query survey) in-process; report recall@K, MRR, documents covered, evidence_visible."""
    from artmind.retrieval_eval import labels as rl
    from artmind.retrieval_eval import runner

    path = _retrieval_labels_path(file_path)
    try:
        loaded = rl.load_labels(path)
    except rl.LabelError as exc:
        raise click.ClickException("; ".join(exc.errors)) from exc
    try:
        ks = [int(k) for k in top_k.split(",") if k.strip()]
    except ValueError as exc:
        raise click.ClickException("--topK must be comma-separated integers") from exc
    if compare_shapes:
        # Needle labels are scored through survey too: a survey row showing the labelled
        # chunk's passage counts. Survey labels use document ids.
        legs_t = ("D", "C", "P")
        full_run = runner.run_eval(loaded, ks=ks, retriever="survey", measure_visible=True,
                                   search=runner.survey_search_fn(legs_t, "full", 10))
        brief_run = runner.run_eval(loaded, ks=ks, retriever="survey", measure_visible=True,
                                    search=runner.survey_search_fn(legs_t, "brief", 50))
        out = {"command": "retrieval eval", "retriever": "survey",
               "full": {"topDocs": 10, "evidence_visible": runner.visible_means(full_run)},
               "brief": {"topDocs": 50, "evidence_visible": runner.visible_means(brief_run)},
               "gate": runner.visibility_gate(full_run, brief_run)}
        full_run["retriever"], brief_run["retriever"] = "survey-full-10", "survey-brief-50"
        out["run"] = str(runner.write_run({"full": full_run, "brief": brief_run, "gate": out["gate"]}))
        _echo_json(out, compact)
        return
    if retriever == "survey":
        legs_t = tuple(x.strip().upper() for x in legs.split(",") if x.strip())
        if not legs_t or set(legs_t) - {"D", "C", "P"}:
            raise click.ClickException("--legs takes a comma-separated subset of D, C, P")
        from artmind import retrieval_rank
        try:
            resolved_weights = retrieval_rank.survey_leg_weights()
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        run = runner.run_eval(loaded, ks=ks, search=runner.survey_search_fn(legs_t, shape),
                              only_kinds=("survey",), retriever="survey", measure_visible=True)
        run["retriever"], run["legs"] = "survey", list(legs_t)
        run["leg_weights"] = resolved_weights
        run["top_docs_default"] = _resolve_survey_top_docs("brief")
    else:
        run = runner.run_eval(loaded, ks=ks, search=runner.default_search_fn(shape), measure_visible=True)
        run["retriever"] = "vector-text"
    run_path = runner.write_run(run)
    out = {"command": "retrieval eval", "run": str(run_path), "summary": run["summary"]}
    if compare_path:
        out["compare"] = runner.compare_runs(json.loads(compare_path.read_text(encoding="utf-8")), run)
    _echo_json(out, compact)


# ── artmind extraction ─────────────────────────────────────────────────────────


@cli.group("extraction")
def extraction_group() -> None:
    """Measure what extraction kept (spec 2026-12-10 §6.8, §13).

    `drops` summarises the drop log (what code rejected from the model's answers, per reason);
    `check` is the sampled reconstruction check. Not proxied. Both read staging and logs/ only;
    `check` sends sampled chunk text to the configured provider and keeps its runs private under
    `<vault>/.artmind/logs/extraction-check/`. The prompts are also logged in the vault's
    `llm_calls.log`, as for extraction.
    """


@extraction_group.command("drops")
@click.option("--domain", required=True, help="Domain (a family root includes its children)")
@click.option("--samples", type=click.IntRange(0, 50), default=0, show_default=True,
              help="Items to show per reason (names the model wrote; off by default)")
@compact_option
def extraction_drops(domain: str, samples: int, compact: bool) -> None:
    """Drop-log summary: per reason, its count, share of items and documents; reasons above 5 % warned."""
    import paths
    from artmind.extraction_check.drops import summarise_drops

    _echo_json(summarise_drops(domain, kg_dir=paths.KG_DIR, logs_dir=paths.LOGS_DIR, samples=samples), compact)


def _extraction_check_model() -> str:
    from utils.functions import load_env, resolve_llm_model

    return resolve_llm_model(load_env())


#: Per-chunk keys that hold claim text; kept in the run file, never printed.
_CHECK_PRIVATE_KEYS = ("written", "judged", "error")


@extraction_group.command("check")
@click.option("--domain", required=True, help="Domain (a family root includes its children)")
@click.option("--sample", "sample_size", type=click.IntRange(1, 500), default=30, show_default=True,
              help="Chunks to sample")
@click.option("--seed", type=int, default=0, show_default=True, help="Sampling seed (same seed, same chunks)")
@click.option("--sampleFrom", "sample_from", type=click.Path(path_type=Path), default=None,
              help="An earlier run: sample only chunks with the same text (compare two vaults)")
@click.option("--compare", "compare_path", type=click.Path(path_type=Path), default=None,
              help="An earlier run to diff the summary against")
@click.option("--dryRun", "dry_run", is_flag=True, default=False,
              help="Show the sample, call count and cost estimate; make no call, write nothing")
@compact_option
def extraction_check(domain: str, sample_size: int, seed: int, sample_from: Path | None,
                     compare_path: Path | None, dry_run: bool, compact: bool) -> None:
    """Reconstruction check: a model writes each sampled chunk's claims from what was extracted
    from it; a judge reports the share of the chunk's claims, roles and dates recovered."""
    import paths
    from artmind.extraction_check import runner, sample
    from artmind.extraction_check.drops import summarise_drops

    try:
        only = runner.sample_shas(runner.load_run(sample_from)) if sample_from else None
        before = runner.load_run(compare_path) if compare_path else None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    eligible = sample.eligible_chunks(domain, kg_dir=paths.KG_DIR)
    rows = sample.pick(eligible, sample_size, seed, only_shas=only)
    for r in rows:
        r["neighbourhood"] = sample.neighbourhood(Path(r["folder"]), r["chunk_id"])
    model = _extraction_check_model()
    warnings = ["sends the sampled chunk text to the configured provider"]
    if not rows:
        warnings.append(f"{domain}: no chunk to check" + (" with the same text as --sampleFrom" if only is not None else ""))
    head = {"domain": domain, "seed": seed, "warnings": warnings,
            "sample": {"requested": sample_size, "eligible": len(eligible), "chunks": len(rows)}}
    if dry_run:
        _echo_json({**head, "dry_run": True,
                    "chunks": [{"chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "domain": r["domain"],
                                "facts": len(r["neighbourhood"]["entities"]) + len(r["neighbourhood"]["relationships"])}
                               for r in rows],
                    "llm": runner.plan_check(rows, model=model, cache_dir=runner.cache_dir())}, compact)
        return
    run = runner.run_check(rows, llm=runner.default_llm(model), model=model, cache_dir=runner.cache_dir())
    run.update({"domain": domain, "seed": seed, "sample": head["sample"]})
    path = runner.write_run(run)
    drops = summarise_drops(domain, kg_dir=paths.KG_DIR, logs_dir=paths.LOGS_DIR)
    warnings += [c["chunk_id"] + ": " + c["failed"] for c in run["chunks"] if "failed" in c]
    warnings += drops["warnings"]
    out = {**head, "run": str(path), "model": model, "summary": run["summary"],
           "chunks": [{k: v for k, v in c.items() if k not in _CHECK_PRIVATE_KEYS} for c in run["chunks"]],
           "drops": {k: v for k, v in drops.items() if k != "warnings"}}
    if before is not None:
        out["compare"] = runner.compare_runs(before, run)
    _echo_json(out, compact)


# ── artmind docs ───────────────────────────────────────────────────────────────


@cli.group()
def docs():
    """Manage ingested documents."""
    pass


# ── artmind update ─────────────────────────────────────────────────────────────


@docs.command("retire")
@click.option("--domain", required=True, help="Domain the document belongs to")
@click.option("--documentName", "document_name", required=True, help="Document name, title, or id")
@dry_run_option("Report what would move and the `effect`; write nothing")
@compact_option
def docs_retire(domain: str, document_name: str, dry_run: bool, compact: bool) -> None:
    """Move a document and everything it asserted from `latest` to `history`.

    An assertion-time act with no date semantics: a retired document's facts
    keep the valid-time window they always had. Its observations stay in
    storage and stay reachable by asking for them; they leave every index.

    Entities left with no `latest` observation anywhere are then deleted by the
    projection rebuild — not because retire decided they were orphans, but
    because nothing asserts them any more. Reversible with `docs restore`.

    The retirement is also a vault file (.artmind/data/curation/lifecycle/),
    so `vault sync` retires the document on every other machine, and a later
    re-ingest or replay of it keeps it retired.
    """
    _setup_logger()
    from artmind.lifecycle import resolve_document_id, retire_document

    doc_id = resolve_document_id(document_name, domain)
    if not doc_id:
        raise click.ClickException(
            f"No document matching {document_name!r} in domain {domain!r}"
        )
    result = retire_document(doc_id, domain, dry_run=dry_run)
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@docs.command("restore")
@click.option("--domain", required=True, help="Domain the document belongs to")
@click.option("--documentName", "document_name", required=True, help="Document name, title, or id")
@dry_run_option("Report what would move and the `effect`; write nothing")
@compact_option
def docs_restore(domain: str, document_name: str, dry_run: bool, compact: bool) -> None:
    """Move a retired document's assertions back from `history` to `latest`.

    The exact inverse of `docs retire`. Because entity ids are deterministic
    and the projection is derived, restoring recreates the same entities with
    the same ids rather than a parallel set. Deletes the retirement's vault
    file, so `vault sync` restores it on every other machine too.
    """
    _setup_logger()
    from artmind.lifecycle import resolve_document_id, restore_document

    doc_id = resolve_document_id(document_name, domain)
    if not doc_id:
        raise click.ClickException(
            f"No document matching {document_name!r} in domain {domain!r}"
        )
    result = restore_document(doc_id, domain, dry_run=dry_run)
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@docs.command("reindex")
@compact_option
@unbuilt_dry_run_option
def docs_reindex(compact: bool) -> None:
    """Rebuild the registry's path <-> id cache from vault frontmatter.

    The registry is never authoritative (docs/document-identity.md) — every
    `_artmind_id`-bearing row is wiped and rewritten from what's actually in
    the vault right now, so this is always safe to run: after a registry
    wipe, a restored snapshot, a vault cloned onto a second machine, or a
    doubt about whether it's gone stale. Converted pdf/pptx/docx documents
    are read from their markdown under `.artmind/data/documents/markdowns/`.

    csv/xlsx are path-only and cannot be rebuilt this way (accepted
    limitation) — re-ingest them directly to re-register.
    """
    _setup_logger()
    from artmind.reindex import reindex

    _echo_json(reindex(), compact)


@docs.command("archive")
@click.option("--domain", required=True, help="Domain the document belongs to")
@click.option("--documentName", "document_name", required=True, help="Document name, title, or id")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt")
@dry_run_option("Report the `effect` (bundle, graph rows, vault file); change nothing and do not ask to confirm")
@compact_option
def docs_archive(domain: str, document_name: str, yes: bool, dry_run: bool, compact: bool) -> None:
    """Archive a document: the only removal artmind has. There is
    deliberately no `purge`.

    Bundles the document (its staged KG JSON, vault markdown, original
    binary if it came from one, and a manifest) under `ARTMIND_ARCHIVE_DIR`,
    then removes it from the graph, its staging folder and chunk cache from
    the data dir, AND deletes its file from the vault (with the binary it
    was converted or written from, which is bundled too) — the one operation where artmind deletes human-authored content. The deletion
    is committed by Obsidian Git like any other change; artmind makes no
    commit. Reversible with `restore-from-archive` (which lands the
    document back as history, not latest); NOT reversible is deleting the
    bundle itself, which is a filesystem act outside any artmind command —
    there is no single command here satisfying right-to-erasure end to end,
    on purpose, precisely so archiving stays undoable.
    """
    _setup_logger()
    from artmind.archive import archive_document

    if not yes and not dry_run and not click.confirm(
        f"This will remove {document_name!r} ({domain}) from the graph and "
        "delete its file from the vault. Continue?"
    ):
        raise click.Abort()

    try:
        result = archive_document(domain, document_name, dry_run=dry_run)
        _echo_json({**result, "dry_run": True} if dry_run else result, compact)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


@docs.command("archived")
@click.option("--domain", default=None, help="Restrict to one domain")
@compact_option
def docs_archived(domain: str | None, compact: bool) -> None:
    """List archived documents, from `index.jsonl` — never the filesystem.

    Once a document is archived, the index is the ONLY thing that still
    knows it ever existed: its vault file and graph rows are gone.
    """
    _setup_logger()
    from artmind.archive import list_archived

    entries = list_archived()
    if domain:
        entries = [e for e in entries if e.get("domain") == domain]
    _echo_json({"archived": entries, "count": len(entries)}, compact)


@docs.command("restore-from-archive")
@click.option("--id", "archive_id", required=True, help="The archived document's _artmind_id")
@click.option("--toPath", "to_path", default=None, help="Restore to a different vault path (collision escape hatch)")
@click.option("--newId", "new_id", default=None, help="Restore under a fresh _artmind_id (collision escape hatch)")
@compact_option
@unbuilt_dry_run_option
def docs_restore_from_archive(
    archive_id: str, to_path: str | None, new_id: str | None, compact: bool
) -> None:
    """Replay an archived bundle. Lands the document back as `_status=history`
    — NEVER `latest` — because archiving it was a deliberate act, and
    un-archiving must not silently change every query's answers. Run
    `docs restore` afterwards to promote it, if that's really wanted.

    Refuses on a collision — the vault path now holds a different file, or
    the id is already live — the same two-claimant rule as ingest's
    resolution table. `--toPath` / `--newId` resolve either.
    """
    _setup_logger()
    from artmind.archive import ArchiveCollision, restore_from_archive

    try:
        _echo_json(
            restore_from_archive(archive_id, to_path=to_path, new_id=new_id), compact,
        )
    except (ArchiveCollision, FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@cli.group()
def projection():
    """The Entity projection — rebuilt deterministically from observations.

    Nobody should need these in the normal course of work: a rebuild is a step
    inside whatever operation dirtied the projection (a document commit, a
    retire, a restore), and a failure fails that operation. These commands
    exist for the cases that have no natural host — a directory ingest that
    deferred its rebuild, a hand-edited curation file, a schema change.

    `projection rebuild --sweep` is the one repair command: a batched full
    rebuild, then both embed sweeps for every domain. `projection status`
    says whether it is needed.
    """


@projection.command("rebuild")
@click.option("--domain", default=None, help="Restrict to one domain family (default: every domain)")
@click.option(
    "--sweep", is_flag=True,
    help="Repair: rebuild every domain, then run both embed sweeps for each domain rebuilt",
)
@dry_run_option("Plan the rebuild from reads alone: report the counts, write and embed nothing")
@compact_option
def projection_rebuild(domain: str | None, sweep: bool, compact: bool, dry_run: bool) -> None:
    """Recompute Entities from observations.

    Deterministic and needs no language model. Entity ids are
    `sha256(canonical_name | entity_class | domain)`, so dropping the whole
    projection and rebuilding it produces a byte-identical result — which is
    also why this is safe to run at any time.

    Commits in batches of 400 keys, one transaction each, so a large graph
    never needs one huge transaction (that ran Neo4j out of memory). Without
    `--domain` it then records `:ProjectionState`, which clears `projection
    status`'s drift — only after the last batch committed, so a rebuild that
    fails part-way leaves drift visible. Re-running is always safe.

    `--sweep` is the repair command (the Obsidian plugin's "Rebuild graph"):
    a full rebuild of every domain, then the entity and chunk embed sweeps
    for each domain it rebuilt (`domains_swept`). A sweep that could not run
    is listed under `sweep_errors`; a clean run also clears any ingest job
    whose deferred rebuild had failed (`finalize_resolved`).

    With `--domain` (no `--sweep`), both sweeps run for that domain and drift
    is not cleared. A plain domain-unscoped rebuild runs no sweep.
    """
    _setup_logger()
    if sweep and domain:
        raise click.UsageError("--sweep rebuilds every domain; drop --domain")
    if dry_run:
        from artmind import projection as projection_module

        result = projection_module.plan_full_rebuild(None if sweep else ([domain] if domain else None))
    elif sweep:
        from artmind.ingest import rebuild_and_sweep_all

        result = rebuild_and_sweep_all()
    else:
        from artmind.ingest import rebuild_projection

        result = rebuild_projection(domain)
    sweeps = bool(sweep or domain)
    effect = Effect(
        summary=(
            f"rebuild {result['keys']} entity key(s): {result['rebuilt']} rewritten, "
            f"{result['deleted']} deleted, {result['absent']} absent"
            + ("; then the entity and passage embed sweeps" if sweeps else "")
        ),
        changes=[Change("projection_rebuild", result["keys"], result.get("domains", [])[:10])]
        + ([Change("entity_delete", result["deleted"], [])] if result["deleted"] else []),
        reversible=False,  # deterministic from observations: running it again restores the same projection
    )
    _echo_json(with_effect(result, effect, dry_run=dry_run), compact)


@projection.command("status")
@compact_option
def projection_status(compact: bool) -> None:
    """Report drift and what the projection is still missing.

    Drift: compares the `:ProjectionState` singleton (recorded by the last
    FULL `projection rebuild`) against `same_as.yaml`'s current hash and the
    domain schemas' current hash right now; `drift` is either. Gaps:
    `unembedded_entities` (what the entity embed sweep would pick up),
    `unprojected_keys` (observation keys no Entity aggregates yet),
    `unembedded_passages`, with a per-domain breakdown under `domains`.
    Read-only: queries cannot self-heal (`read_session()` stays
    READ_ACCESS). `projection rebuild --sweep` clears all of it.
    """
    _setup_logger()
    from artmind import projection
    from artmind.graph_query import read_session

    with read_session() as session:
        result = session.execute_read(projection.status)
    _echo_json(result, compact)


@projection.command("synthesize")
@click.option("--domain", required=True, help="Domain to synthesize (sub-domains rolled up)")
@click.option("--nameFilter", "name_filter", default=None, help="Restrict to entities whose name contains this")
@click.option("--minObservations", "min_observations", type=int, default=2, show_default=True, help="Skip entities with fewer latest observations than this")
@click.option("--limit", type=int, default=None, help="Cap entities synthesized this run (bounds LLM cost)")
@click.option("--model", default=None, help="Synthesis LLM model (default: env)")
@click.option("--force", is_flag=True, help="Re-synthesize even if the observation set is unchanged")
@dry_run_option("Show which entities would be synthesized without writing")
@compact_option
def projection_synthesize(
    domain: str,
    name_filter: str | None,
    min_observations: int,
    limit: int | None,
    model: str | None,
    force: bool,
    dry_run: bool,
    compact: bool,
) -> None:
    """Rewrite entity descriptions as one coherent passage drawn from all their observations.

    The only step in the pipeline that spends language-model budget without
    being asked to — never automatic, never per-document. Skips entities with
    an open (projection) conflict, too few observations, or an unchanged
    observation set since the last synthesis. Applies its own result
    immediately (Entity.description + a fresh embedding, in the same write as
    the :Synthesis node) — a later `projection rebuild` will read the
    :Synthesis store back and reproduce the identical description, proving it
    is a real input rather than a side effect. Each synthesis is also a vault
    file (.artmind/data/curation/syntheses/), so `vault sync` gives every
    other machine the same description without another LLM call.
    """
    _setup_logger()
    from artmind.synthesize import synthesize

    result = synthesize(
        domain=domain,
        name_filter=name_filter,
        min_observations=min_observations,
        limit=limit,
        model=model,
        force=force,
        dry_run=dry_run,
    )
    _echo_json(result, compact)


@cli.group()
def sameas():
    """Same-as groups — curated identity, reviewed before it touches the graph.

    A same-as group is a human's bounded assertion that two or more aggregate
    keys denote one real-world thing, with one member named canonical.
    Nothing here mutates the graph directly: `propose` writes candidates to a
    review queue (the SAME queue conflicts.py's cross-domain adjudicator
    feeds — see `ingest detect-conflicts`, and `ingest refine-graph`, the
    other proposer); `approve` is what actually appends to `same_as.yaml` and
    triggers a rebuild (once for any number of ids). A group's `mode` is `merge`
    (folded into one entity) or `link` (an undated or coarser twin of a dated
    occasion, kept as its own entity and joined by SAME_AS); `unlink` undoes a
    link; `twins` finds those links. Subcommands: propose, list, approve, reject, unlink, twins.
    """


@sameas.command("propose")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s) to scope (repeatable; 1=intra-domain naming variants + merge candidates, 2+=cross-domain identity)")
@click.option("--nameFilter", "name_filter", default=None, help="Restrict to entities whose name contains this")
@click.option("--simThreshold", "sim_threshold", type=float, default=0.75, show_default=True, help="Min cosine similarity for a candidate")
@click.option("--maxPairs", "max_pairs", type=int, default=200, show_default=True, help="Hard cap on candidate pairs (bounds LLM cost)")
@click.option("--maxChunksPerSide", "max_chunks", type=int, default=2, show_default=True, help="Evidence chunks per side")
@click.option("--model", default=None, help="Adjudication LLM model (default: env)")
@dry_run_option("Compute candidates without writing proposals to the graph")
@compact_option
def sameas_propose(
    domain: tuple, name_filter: str | None, sim_threshold: float, max_pairs: int,
    max_chunks: int, model: str | None, dry_run: bool, compact: bool,
) -> None:
    """Generate same-as (and conflict) candidates via the cross-domain adjudicator.

    Reuses `conflicts.py`'s candidate pairing (ANN over entity_embedding,
    blocked by entity_class) and adjudication prompt — one judgment, two
    outcomes: a "same thing" verdict proposes a same-as group here; a
    "conflicting claims" verdict proposes a Conflict (`query graph conflicts`
    / `ingest resolve-conflict`) exactly as `ingest detect-conflicts` already
    does. Pass one `--domain` to find naming-variant merge candidates within
    it too (the ANN query falls back to the same domain when only one is
    given); pass 2+ for cross-domain identity candidates.
    """
    _setup_logger()
    from artmind.conflicts import detect_conflicts
    from utils.functions import load_env, resolve_llm_model

    resolved_model = resolve_llm_model(load_env(), model)
    result = detect_conflicts(
        domains=list(domain), name_filter=name_filter, sim_threshold=sim_threshold,
        max_pairs=max_pairs, max_chunks_per_side=max_chunks, model=resolved_model,
        dry_run=dry_run,
    )
    _echo_json(result, compact)


@sameas.command("list")
@click.option("--status", type=click.Choice(["open", "approved", "rejected", "all"]), default="open", show_default=True)
@compact_option
def sameas_list(status: str, compact: bool) -> None:
    """List same-as proposals in the review queue. Renders the queue directly
    — no intermediate report file to drift from this command's own shape."""
    _setup_logger()
    from artmind.sameas import list_proposals

    _echo_json({"status": status, "proposals": list_proposals(status)}, compact)


@sameas.command("approve")
@click.argument("proposal_ids", nargs=-1, required=True)
@click.option("--canonical", default=None, help="Override which member becomes canonical (must be one of the proposal's members). One proposal only. Default: the proposer's own suggestion.")
@dry_run_option("Plan the approval and report its `effect`; write nothing, rebuild nothing")
@compact_option
def sameas_approve(proposal_ids: tuple[str, ...], canonical: str | None, dry_run: bool, compact: bool) -> None:
    """Approve proposals: append their groups to same_as.yaml and rebuild.

    Several ids are approved together with ONE same_as.yaml write and ONE
    rebuild over the union of the domains they touch, instead of a rebuild per
    id. A proposal that can't be approved (unknown, already resolved, or its
    canonical already claimed by an earlier group) is listed under `skipped`
    with the reason and stays as it was; it does not stop the rest. With one
    id the output is the single-approval object and a refusal is an error.

    Runs a full rebuild scoped to the domains the groups touch -- NOT an
    incremental one, since a group may include a key no recent commit touched.
    Does not clear `projection status`'s drift flag by itself; run a
    domain-unscoped `projection rebuild` for that.
    """
    _setup_logger()
    from artmind.sameas import approve, approve_many

    try:
        if len(proposal_ids) == 1:
            result = approve(proposal_ids[0], canonical=canonical, dry_run=dry_run)
        elif canonical:
            raise click.UsageError("--canonical applies to one proposal; approve it on its own")
        else:
            result = approve_many(list(proposal_ids), dry_run=dry_run)
    except ValueError as e:
        raise click.ClickException(str(e))
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@sameas.command("unlink")
@click.option("--member", required=True, help="Key of the linked member, `name|CLASS|domain`")
@dry_run_option("Report the `effect` of the unlink; write nothing, rebuild nothing")
@compact_option
def sameas_unlink(member: str, dry_run: bool, compact: bool) -> None:
    """Remove a member from its link-mode same-as group and rebuild its entities.

    Both entities stay; only the SAME_AS edge (and the group, once only its canonical
    is left) goes. This undoes an automatic or approved twin link.
    """
    _setup_logger()
    from artmind.sameas import unlink

    try:
        result = unlink(member, dry_run=dry_run)
    except ValueError as e:
        raise click.ClickException(str(e))
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@sameas.command("twins")
@click.option("--domain", "domain", required=True, multiple=True, help="Domain(s) to sweep (repeatable, comma-splittable)")
@dry_run_option("Report the links and proposals the sweep would make; write nothing, rebuild nothing")
@compact_option
def sameas_twins(domain: tuple[str, ...], dry_run: bool, compact: bool) -> None:
    """Link undated or coarser-dated occasions to their dated twins.

    Finds, in occasion classes whose schema declares roles, an undated (or coarser-dated)
    mention of a happening that another document dates. A unique strong match (shared who/where
    and equal values, or the same name) is linked with SAME_AS, written to same_as.yaml as a
    link group, and the entities rebuilt; any other plausible match, and any twin dated after the
    mentioning document, becomes a proposal in the review queue (`sameas list`). Nothing is merged;
    `sameas unlink` undoes a link. Refuses while the ingest worker runs.
    """
    _setup_logger()
    from artmind.twins import sweep

    try:
        result = sweep(_parse_domains(domain), dry_run=dry_run)
    except ValueError as e:
        raise click.ClickException(str(e))
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@sameas.command("reject")
@click.argument("proposal_id")
@click.option("--reason", default=None, help="Why — recorded on the proposal for audit")
@dry_run_option("Report the `effect` of the rejection; write nothing")
@compact_option
def sameas_reject(proposal_id: str, reason: str | None, dry_run: bool, compact: bool) -> None:
    """Reject a proposal. No graph write beyond the proposal's own status."""
    _setup_logger()
    from artmind.sameas import reject

    try:
        result = reject(proposal_id, reason, dry_run=dry_run)
    except ValueError as e:
        raise click.ClickException(str(e))
    _echo_json({**result, "dry_run": True} if dry_run else result, compact)


@cli.group()
def update():
    """Add and update knowledge graph facts from natural language.

    Subcommands: draft, confirm, retract, history, export. A fact that
    retracts an existing one is expressed via `confirm`'s `retracts`
    resolution field — see `update confirm --help`; `retract` withdraws a
    whole confirmed update. A confirmed update is also a staging folder
    (`.artmind/data/kg/<domain>/update__<session>__<draft>/`), so it — and
    its retraction — reaches every machine through `vault sync`.
    """
    pass


@update.command("draft")
@click.option("--domain", required=True, help="Domain name.")
@click.option("--text", required=True, help="Raw user input text.")
@click.option("--session", default=None, help="Resume an existing session UUID.")
@compact_option
def update_draft(domain: str, text: str, session: str | None, compact: bool):
    """Extract facts and find graph candidates. Returns JSON."""
    _setup_logger()
    env = load_env()
    user_id = env.get("ARTMIND_USER", "unknown")
    try:
        result = update_backend.draft_update(
            domain=domain, text=text, session_id=session, user_id=user_id
        )
        _echo_json(result, compact)
    except Exception as e:
        raise click.ClickException(str(e))


@update.command("confirm")
@click.option("--session", required=True, help="Session UUID from draft step.")
@click.option("--resolutions", required=True, help="JSON array of resolution objects.")
@dry_run_option("Resolve every link and count the facts, entities and relationships the update would write; write nothing.")
@compact_option
def update_confirm(session: str, resolutions: str, dry_run: bool, compact: bool):
    """Write confirmed facts to the vault and Neo4j. Returns JSON.

    Writes a staging folder, .artmind/data/kg/<domain>/update__<session>__<draft>/,
    then commits the graph from it — the same commit `vault sync` replays on
    every other machine. `staging_dir` in the output names the folder.
    """
    _setup_logger()
    env = load_env()
    user_id = env.get("ARTMIND_USER", "unknown")
    try:
        parsed = json.loads(resolutions)
        result = update_backend.confirm_update(
            session_id=session, resolutions=parsed, user_id=user_id, dry_run=dry_run
        )
        _echo_json(result, compact)
    except ValueError as e:
        raise click.ClickException(str(e))
    except Exception as e:
        raise click.ClickException(str(e))




@update.command("retract")
@click.option("--session", required=True, help="Session UUID whose confirmed update(s) to retract.")
@click.option(
    "--draft", "draft_id", type=int, default=None,
    help="Retract only this confirmed draft: the last part of its folder name, "
    "update__<session>__<draft>. Default: every confirmed update in the session.",
)
@dry_run_option("Count the observations and entities the retraction would touch and list the folders it would delete; write nothing.")
@compact_option
def update_retract(session: str, draft_id: int | None, dry_run: bool, compact: bool):
    """Withdraw a confirmed update: its facts leave the graph and its staging folder is deleted.

    The UserChat and its observations move to history and the entities they
    touched are rebuilt; then the update__<session>__<draft> folder is
    deleted, which Obsidian Git commits — so every other machine's
    `vault sync` retracts it too. Returns JSON.
    """
    _setup_logger()
    try:
        result = update_backend.retract_update(session, draft_id, dry_run=dry_run)
    except ValueError as e:
        raise click.ClickException(str(e))
    _echo_json(result, compact)


@update.command("history")
@click.option("--domain", default=None, help="Filter by domain.")
@click.option("--user", default=None, help="Filter by created_by.")
@click.option("--limit", default=20, show_default=True, help="Maximum rows to return.")
@compact_option
def update_history(domain: str | None, user: str | None, limit: int, compact: bool):
    """List recent update sessions (a table on stderr; the rows are `sessions` in the JSON)."""
    sessions = update_backend._list_update_sessions(domain=domain, user=user, limit=limit)
    _echo_update_history_table(sessions)
    _echo_json({"sessions": sessions, "rows_total": len(sessions), "truncated": len(sessions) >= limit}, compact)


def _echo_update_history_table(sessions: list[dict]) -> None:
    if not sessions:
        click.echo("No update sessions found.", err=True)
        return
    header = f"{'SESSION':<12} {'DOMAIN':<12} {'BY':<24} {'AT':<22} {'INPUTS':>6}  EXCERPT"
    click.echo(header, err=True)
    click.echo("-" * len(header), err=True)
    for s in sessions:
        click.echo(
            f"{s['session_id'][:12]:<12} {s['domain']:<12} {s['created_by']:<24}"
            f" {s['created_at'][:19]:<22} {s['input_count']:>6}  {s['excerpt']}", err=True
        )


@update.command("export")
@click.option("--domain", default=None, help="Filter by domain.")
@click.option(
    "--format", "fmt",
    type=click.Choice(["sequential", "by-entity"], case_sensitive=False),
    default="sequential",
    show_default=True,
)
@click.option(
    "--output",
    type=click.Path(file_okay=False, writable=True),
    default="data/chats",
    show_default=True,
)
@compact_option
def update_export(domain: str | None, fmt: str, output: str, compact: bool):
    """Export UserChat nodes to markdown files."""
    output_dir = Path(output)
    written = update_backend.export_chats(domain=domain, format=fmt, output_dir=output_dir)
    if not written:
        click.echo("No chats to export.", err=True)
    else:
        for path in written:
            click.echo(str(path.name), err=True)
        click.echo(f"\nExported {len(written)} file(s) to {output_dir}", err=True)
    _echo_json({"output_dir": str(output_dir), "format": fmt, "domain": domain,
                "files": [str(p.name) for p in written], "file_count": len(written)}, compact)


# ── artmind session ────────────────────────────────────────────────────────────


@cli.group()
def session():
    """Save and restore the Neo4j graph between sessions."""
    pass


@session.command("close")
@compact_option
def session_close(compact: bool):
    """Export the full Neo4j graph to a compressed snapshot (end of session)."""
    _setup_logger()
    try:
        snapshot_path = export_graph()
        size_mb = snapshot_path.stat().st_size / (1024 * 1024)
        click.echo(f"Snapshot saved: {snapshot_path}", err=True)
        click.echo(f"  Size: {size_mb:.2f} MB", err=True)
    except Exception as e:
        raise click.ClickException(str(e))
    _echo_json({"snapshot": str(snapshot_path), "size_mb": round(size_mb, 2)}, compact)


@session.command("initiate")
@click.option("--snapshot", "snapshot_file", default=None, type=click.Path(exists=True),
              help="Path to a specific snapshot .tar.gz (default: latest in data/graph_snapshot/)")
@aliased_option(
    "--rebuildProjection", "--rebuild-projection",
    param="rebuild_projection",
    type=click.Choice(["auto", "always", "skip"]),
    default="auto",
    help="Whether to fully rebuild the :Entity/:Conflict projection after restoring "
         "it. 'auto' (default) trusts the restored projection when it's provably in "
         "sync with same_as.yaml and the domain schemas; 'always'/'skip' force it on "
         "or off regardless.",
)
@click.option("--yes", is_flag=True, help="Skip confirmation prompt")
@compact_option
def session_initiate(snapshot_file: str | None, rebuild_projection: str, yes: bool, compact: bool):
    """Wipe Neo4j and restore from a snapshot (start of session)."""
    _setup_logger()
    if not yes:
        env = load_env()
        db_name = env.get("ARTMIND_KG_NEO4J_DATABASE", "neo4j")
        if not click.confirm(
            f"This will delete all data in Neo4j database '{db_name}'. Continue?", err=True
        ):
            raise click.Abort()

    snapshot_path = Path(snapshot_file) if snapshot_file else None
    force_rebuild = {"auto": None, "always": True, "skip": False}[rebuild_projection]
    try:
        summary = import_graph(snapshot_path, force_rebuild=force_rebuild)
        # Snapshots carry no passages or vectors; rebuild them from chunk text.
        _run_passage_sweep()
        click.echo(f"Restored from: {summary['snapshot']}", err=True)
        node_counts = summary.get("node_counts", {})
        parts = [f"{label}: {count}" for label, count in node_counts.items()]
        click.echo(f"  Nodes: {' | '.join(parts)}", err=True)
        click.echo(f"  Relationships: {summary['relationship_count']}", err=True)
        click.echo(f"  Elapsed: {summary['elapsed_seconds']}s", err=True)
    except FileNotFoundError as e:
        raise click.ClickException(str(e))
    except Exception as e:
        raise click.ClickException(str(e))
    import paths

    bookmark = None
    next_step = None
    if paths.ARTMIND_VAULT_DIR is not None:
        if node_counts.get("ArtmindSyncState"):
            bookmark = "restored"
            click.echo("  Sync bookmark: restored with the graph (`artmind vault status` shows it)", err=True)
        else:
            bookmark = "none"
            next_step = ("artmind vault sync --bootstrapSynced (graph known-current) "
                         "or --bootstrapEmpty (replay everything)")
            click.echo(
                "  Sync bookmark: none in this snapshot -- the next `artmind vault sync` needs "
                "--bootstrapSynced (graph known-current) or --bootstrapEmpty (replay everything)", err=True
            )
    _echo_json({
        "snapshot": summary["snapshot"],
        "node_counts": node_counts,
        "relationship_count": summary["relationship_count"],
        "elapsed_seconds": summary["elapsed_seconds"],
        "sync_bookmark": bookmark,
        "next": next_step,
    }, compact)


# ── artmind snapshot ───────────────────────────────────────────────────────────


@cli.group()
def snapshot():
    """Create and restore unified snapshots (graph, structured, KG staging, curation, originals)."""
    pass


@snapshot.command("create")
@click.option(
    "--only",
    default=None,
    help="Comma-separated components to include (graph,structured,kg_staging,curation,originals). "
         "Default: graph,structured,kg_staging,originals",
)
@compact_option
def snapshot_create(only: str | None, compact: bool):
    """Create a unified snapshot of all system state.

    Bundles graph, structured data, and KG staging JSONs (plus originals by
    default, and curation on request) into one zip file with a manifest for
    selective restore. The registry is NOT a component -- it's a pure
    path<->id cache now, rebuilt in seconds by `docs reindex`.
    """
    _setup_logger()
    try:
        components = None
        if only:
            components = set(only.replace(" ", "").split(","))
            valid = VALID_COMPONENTS
            invalid = components - valid
            if invalid:
                raise click.ClickException(
                    f"Invalid components: {invalid}. Choose from: {', '.join(sorted(valid))}"
                )

        snapshot_path = create_snapshot(include=components)
        size_mb = snapshot_path.stat().st_size / (1024 * 1024)
        summary = {
            "snapshot": snapshot_path.name,
            "path": str(snapshot_path),
            "size_mb": round(size_mb, 2),
        }
        if components:
            summary["components"] = sorted(components)
        click.echo(f"Snapshot created: {snapshot_path.name}")
        click.echo(f"  Size: {size_mb:.2f} MB")
        if components:
            click.echo(f"  Components: {', '.join(sorted(components))}")
        _echo_json(summary, compact)
    except Exception as e:
        raise click.ClickException(str(e))


@snapshot.command("restore")
@click.argument("snapshot_path", type=click.Path(exists=True))
@click.option(
    "--only",
    default=None,
    help="Comma-separated components to restore (graph,structured,kg_staging,curation,originals). "
         "Default: all available",
)
@aliased_option(
    "--rebuildProjection", "--rebuild-projection",
    param="rebuild_projection",
    type=click.Choice(["auto", "always", "skip"]),
    default="auto",
    help="Whether to fully rebuild the graph's :Entity/:Conflict projection after "
         "restoring it. 'auto' (default) trusts the restored projection when it's "
         "provably in sync with same_as.yaml and the domain schemas, and rebuilds "
         "it otherwise. 'always' forces a rebuild regardless. 'skip' never rebuilds, "
         "even if the restored projection is stale -- only meaningful for 'graph'.",
)
@click.option("--yes", is_flag=True, help="Skip confirmation prompt")
@compact_option
@unbuilt_dry_run_option
def snapshot_restore(
    snapshot_path: str, only: str | None, rebuild_projection: str, yes: bool, compact: bool
):
    """Restore from a unified snapshot.

    Wipes and restores selected components (or all if --only not specified).
    Warns if restoring a subset could cause state divergence.
    """
    _setup_logger()
    try:
        zip_path = Path(snapshot_path)
        force_rebuild = {"auto": None, "always": True, "skip": False}[rebuild_projection]
        components = None
        if only:
            components = set(only.replace(" ", "").split(","))
            valid = VALID_COMPONENTS
            invalid = components - valid
            if invalid:
                raise click.ClickException(
                    f"Invalid components: {invalid}. Choose from: {', '.join(sorted(valid))}"
                )

        # Analyze snapshot first
        analysis = analyze_snapshot(zip_path, include=components)

        # Show what will be restored
        requested = set(analysis.get("requested_components", []))
        available = set(analysis.get("available_components", []))

        click.echo(f"Snapshot: {analysis['snapshot']}")
        click.echo(f"  Available components: {', '.join(sorted(available))}")
        click.echo(f"  Will restore: {', '.join(sorted(requested))}")

        # Show warnings
        warnings = analysis.get("warnings", [])
        if warnings:
            click.echo("\nWarnings:")
            for warning in warnings:
                click.echo(f"  ⚠️  {warning}")

        if not yes:
            if "graph" in requested:
                env = load_env()
                db_name = env.get("ARTMIND_KG_NEO4J_DATABASE", "neo4j")
                if not click.confirm(
                    f"This will delete all data in Neo4j database '{db_name}'. Continue?"
                ):
                    raise click.Abort()
            elif warnings:
                if not click.confirm("Proceed with restore despite warnings?"):
                    raise click.Abort()
            else:
                if not click.confirm("Proceed with restore?"):
                    raise click.Abort()

        # Perform the actual restore
        click.echo("\nRestoring...")
        result = restore_snapshot_impl(zip_path, include=components, rebuild_projection=force_rebuild)
        # Snapshots carry no passages or vectors (DocPassage is not exported);
        # the passage sweep rebuilds them from the restored chunk text.
        if "graph" in (result.get("components_restored") or []):
            _run_passage_sweep()

        # Display results
        click.echo(f"\n✓ Restore complete ({result['elapsed_seconds']}s)")
        for comp in result.get("components_restored", []):
            click.echo(f"  ✓ {comp}")

        # Show errors if any
        if result.get("errors"):
            click.echo("\nErrors encountered:")
            for error in result["errors"]:
                click.echo(f"  ✗ {error}")

        _echo_json(result, compact)

    except click.Abort:
        raise
    except FileNotFoundError as e:
        raise click.ClickException(str(e))
    except Exception as e:
        raise click.ClickException(str(e))


# ── artmind vault ─────────────────────────────────────────────────────────────


def _vault_status_impl(compact: bool) -> None:
    """Show which vault is active and how it was resolved.

    Human-readable by default rather than JSON-first like `projection status`:
    this exists to be glanced at, and a wrong answer here means every other
    command is operating on the wrong knowledge base.
    """
    from artmind import vault as vault_mod
    from paths import ARTMIND_DATA_DIR, ARTMIND_HOME, LOADED_ENV_FILES

    # Resolved fresh here rather than read off `paths.ARTMIND_VAULT_DIR`:
    # that constant is computed once, at process import, from the cwd at that
    # moment. This command's entire job is to say which vault the CURRENT
    # directory resolves to, so it must re-walk now, not report a stale answer
    # (it is never proxied to the `serve` daemon, so "now" always means this
    # invocation's own cwd).
    try:
        vault_dir = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))

    if vault_dir is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )

    layout = vault_mod.VaultLayout(vault_dir)
    info = {
        "vault": str(vault_dir),
        "artmind_dir": str(ARTMIND_HOME),
        "data_dir": str(ARTMIND_DATA_DIR),
        "manifest": str(layout.vault_yaml) if layout.vault_yaml.is_file() else None,
        "config": [str(p) for p in LOADED_ENV_FILES],
        "graph": {
            "uri": os.environ.get("ARTMIND_KG_NEO4J_URI", ""),
            "database": os.environ.get("ARTMIND_KG_NEO4J_DATABASE", ""),
        },
    }
    from artmind.vault_sync import status_report

    info["sync"] = status_report(vault_dir)
    if compact:
        _echo_json(info, compact=True)
        return
    click.echo(f"Vault:    {info['vault']}")
    click.echo(f"Data:     {info['data_dir']}")
    click.echo(f"Manifest: {info['manifest'] or '(none — run artmind init)'}")
    click.echo(f"Config:   {', '.join(info['config']) or '(none loaded)'}")
    click.echo(f"Graph:    {info['graph']['uri'] or '(unset)'}  db={info['graph']['database'] or '(unset)'}")
    _echo_sync_status(info["sync"])


def _echo_sync_status(sync: dict) -> None:
    """The `vault sync` half of `vault status`, human-readable."""
    from artmind.vault_sync import _one_line, curation_phrase

    click.echo(f"HEAD:     {sync['head'] or '(no commits yet)'}")
    for store, label in (("graph", "graph     "), ("structured", "structured")):
        report = sync["stores"].get(store)
        if report is None:
            click.echo(f"Sync:     {label} (unknown — {_one_line(sync['graph_error'])})")
            continue
        bookmark = report.get("bookmark") or "none"
        state = report.get("state")
        if state == "behind":
            tables = len(report.get("tables") or [])
            what = (
                f"{report['docs']} docs / {tables} tables{curation_phrase(report)} behind"
                if store == "graph" else f"{tables} tables behind"
            )
        else:
            what = {
                "current": "current",
                "no_bookmark": "no bookmark — `vault sync --bootstrapEmpty` or `--bootstrapSynced`",
                "not_ancestor": "not in this clone's history — let Obsidian Git pull first",
                "no_commits": "nothing committed yet",
                "error": f"cannot tell — {_one_line(report.get('detail'))}",
            }.get(state, state)
        click.echo(f"Sync:     {label} {bookmark}  {what}")
    if sync.get("legacy_cursor"):
        click.echo(f"          (legacy last_synced_commit {sync['legacy_cursor']} still seeds a store with no bookmark)")
    op = sync.get("operation_in_progress")
    click.echo(f"Merge:    {op + ' is in progress — finish it before `vault sync`' if op else 'none in progress'}")
    conflicts = sync.get("unresolved_conflicts") or []
    if conflicts:
        shown = ", ".join(conflicts[:5]) + (", ..." if len(conflicts) > 5 else "")
        click.echo(f"Conflicts: {len(conflicts)} unresolved under .artmind/ ({shown}) — `artmind vault resolve`")
    else:
        click.echo("Conflicts: none under .artmind/")
    if sync.get("message"):
        click.echo(sync["message"])


@cli.group("vault")
def vault():
    """Create or join a vault in one command (`new`), which vault is active and how far behind it each store is (`status`), git-diff-driven sync into Neo4j/the structured store (`sync`), settling merge conflicts in artmind's generated files (`resolve`), read-only readiness checks for Obsidian Git (`doctor`), carrying a v1 vault's documents, config, schemas and same-as decisions into a fresh v2 vault (`carry-over`), the machine vault registry (`list`, `ports`, `register`, `deregister`), and the one-off move of per-ingest fields out of notes (`migrate-frontmatter`)."""
    pass


@vault.command("status")
@click.option("--compact", is_flag=True, help="Emit compact JSON instead of the summary")
def vault_status(compact: bool):
    """Show which vault is active, and how far each store is behind it.

    Reports the vault, its config and graph, then `vault sync`'s view: HEAD,
    the graph bookmark (read from the graph itself, so on a shared AuraDB it
    is the one every machine sees) and the structured-store bookmark (this
    machine's .artmind/state.json), the documents and tables each store has
    still to apply (after the fingerprint check), a merge/rebase in progress,
    and unresolved conflicts under .artmind/. An unreachable graph is
    reported, not an error. Read-only. --compact emits all of it as JSON.
    """
    _setup_logger()
    _vault_status_impl(compact)


@vault.command("new")
@click.argument("name")
@click.option("--join", is_flag=True, help="Join an existing vault (a second machine): clone OWNER/NAME from GitHub instead of creating it, and rebuild this machine's graph from its commits.")
@click.option("--dir", "directory", type=click.Path(file_okay=False), default=None, help="Where the vault goes. Default: $ARTMIND_VAULTS_DIR/NAME (~/artmind_vaults/NAME if unset).")
@click.option("--githubOwner", "github_owner", default=None, help="GitHub user or org that owns the repo. Default: the active `gh` account.")
@click.option("--localOnly", "local_only", is_flag=True, help="No GitHub repo: commit locally only (throwaway or test vaults).")
@click.option("--neo4jUri", "neo4j_uri", default=None, help="Use this Neo4j (e.g. AuraDB) instead of creating a neo4j-manager instance. Needs --neo4jUser and --neo4jPassword.")
@click.option("--neo4jUser", "neo4j_user", default=None, help="Username for --neo4jUri.")
@click.option("--neo4jPassword", "neo4j_password", default=None, help="Password for --neo4jUri.")
@click.option("--neo4jDatabase", "neo4j_database", default="neo4j", show_default=True, help="Neo4j database name.")
@click.option("--noPlugins", "no_plugins", is_flag=True, help="Skip the Obsidian plugins: no community plugins, and Web Viewer is not switched on.")
@click.option("--noOpen", "no_open", is_flag=True, help="Don't open Obsidian at the end.")
@click.option("--narrator", "narrator", default=None, help="Name of the person \"I\" refers to in this vault's first-person documents (a journal). Kept in vault.yaml; the first ingest makes it the narrator of a domain whose schema declares one. Not with --join.")
@click.option("--yes", "yes", is_flag=True, help="Don't ask for confirmation.")
@dry_run_option("Check everything and describe the plan (folder, Neo4j, GitHub, registry ports); "
                "create nothing", legacy=False)
@compact_option
def vault_new_cmd(name, join, directory, github_owner, local_only, neo4j_uri, neo4j_user,
                  neo4j_password, neo4j_database, no_plugins, no_open, narrator, yes, dry_run, compact):
    """Create a ready-to-open vault NAME, or join an existing one with --join.

    NAME is also the GitHub repo (private, owned by the active `gh` account)
    and the neo4j-manager instance. In order: a Neo4j instance, the folder
    (git init, or a clone with --join), the artmind scaffold and Obsidian
    plugins, the graph schema (`setup`), a bootstrap commit pushed to the new
    repo, and the first `vault sync` bookmark. Nothing is created until every
    pre-flight check passes; a failed run resumes when re-run.

    Edit ~/.artmind/config.env (LLM provider, model, key) first --
    scripts/bootstrap.sh creates it. To bring an existing vault up to date
    after an upgrade, use `artmind init` inside it instead.
    """
    from artmind import vault_new as vn

    try:
        plan = vn.build_plan(
            name, join=join, directory=directory, github_owner=github_owner,
            local_only=local_only, neo4j_uri=neo4j_uri, neo4j_user=neo4j_user,
            neo4j_password=neo4j_password, neo4j_database=neo4j_database,
            plugins=not no_plugins, open_obsidian=not no_open, narrator=narrator,
        )
        resuming = vn.preflight(plan)
    except vn.VaultNewError as e:
        raise click.ClickException(str(e))
    click.echo(vn.describe(plan, resuming), err=True)
    if dry_run:
        click.echo("Dry run: nothing was created.", err=True)
        _echo_json({
            "dry_run": True, "name": plan.name, "dir": str(plan.dir), "join": plan.join,
            "github_repo": plan.repo,
            "neo4j": "neo4j-manager" if plan.uses_neo4j_manager else "external",
            "plugins": plan.plugins, "resuming": bool(resuming),
            "registry": vn.planned_registration(plan), "narrator": plan.narrator,
            "next": f"artmind vault new {shlex.quote(name)} (same options, without --dryRun)",
        }, compact)
        return
    if not yes:
        click.confirm("Proceed?", default=True, abort=True, err=True)
    try:
        vn.run_plan(plan, echo=lambda line: click.echo(line, err=True))
    except vn.VaultNewError as e:
        raise click.ClickException(str(e))
    _echo_json({
        "name": plan.name, "dir": str(plan.dir), "join": plan.join, "github_repo": plan.repo,
        "neo4j": "neo4j-manager" if plan.uses_neo4j_manager else "external",
        "plugins": plan.plugins, "resumed": bool(resuming),
        "next": f"cd {plan.dir} && artmind setup",
    }, compact)


@vault.command("sync")
@click.option(
    "--bootstrapEmpty", "bootstrap_empty", is_flag=True,
    help="First sync of a store: replay everything committed, from the vault's very first "
    "commit, into every store in the run (see --store). Slow for a large vault, but correct "
    "for a genuinely empty Neo4j/DuckDB; cheap on a shared graph whose documents already "
    "carry matching fingerprints.",
)
@click.option(
    "--bootstrapSynced", "bootstrap_synced", is_flag=True,
    help="Stamp the bookmark of every store in the run (see --store) at HEAD with no replay "
    "at all -- for right after a full `session initiate`/`db restore`, where that store is "
    "already known-current. Cannot be combined with --domain.",
)
@click.option(
    "--store", "store", type=click.Choice(["graph", "structured"]), default=None,
    help="Apply to, and advance the bookmark of, one store only: `graph` (Neo4j; its "
    "bookmark lives in the graph) or `structured` (DuckDB; its bookmark lives in "
    ".artmind/state.json, and it never connects to Neo4j). Default: both. Use it to "
    "bootstrap a store the other already has a bookmark for.",
)
@click.option(
    "--domain", "domain", multiple=True,
    help="Domain(s) to scope the sync (repeatable; comma-splittable). Default: every domain. "
    "A scoped sync applies only that domain's changes and does NOT advance either bookmark "
    "-- other domains changed in the same range stay pending, so a later unscoped sync still "
    "sees (and idempotently re-applies) this one too.",
)
@dry_run_option("Report the classified diff (documents to replay/retract, tables to regenerate) and the `effect` without writing anything.")
@compact_option
def vault_sync_cmd(bootstrap_empty, bootstrap_synced, store, domain, dry_run, compact):
    """Replay committed KG-staging, structured-text, table-mapping, schema and curation changes into Neo4j/DuckDB since each store's bookmark.

    Detects exactly which document folders under .artmind/data/kg/**, which
    structured-store tables under .artmind/data/structured_text/**, and which
    table mappings (.artmind/domains/table_mappings/*.yaml) and domain schemas
    (.artmind/domains/schemas/*_schema.yaml) changed in git since each
    store's bookmark, and replays only those — incremental, CDC-like, and
    git-native. A document folder replays when any file in it changed. A
    changed mapping or schema re-projects the tables it governs; a table a
    removed mapping no longer covers is retracted from the graph; a table no
    mapping names is restored to the structured store only. Complements (does
    not replace) `session close`/`session initiate`'s whole-graph snapshot.

    Curation travels the same way: an `artmind update` is a document folder
    (kg/<domain>/update__<session>__<draft>/, replayed as a UserChat); a
    curation record under .artmind/data/curation/<kind>/ (a conflict, a
    supersession, a retirement, a synthesis) is applied when added or changed
    and removed when deleted; the members of every same-as group added,
    removed or changed in .artmind/same_as.yaml are rebuilt, with the groups
    as committed at HEAD; and a table whose .meta.json changed only in its
    classifications (grain, bridge columns, mappings) has its registry rows
    restored without re-importing its rows, and the graph's table catalogue
    re-projected for its domain. A replayed document that is retired at HEAD
    stays retired. Same-as proposals stay machine-local.

    Each store keeps its own bookmark: the graph's lives in the graph
    (one :ArtmindSyncState node per vault_id, so a shared AuraDB carries one
    bookmark for every machine), the structured store's in this machine's
    .artmind/state.json. Each applies its own range, and a document whose
    committed fingerprint the graph already carries is skipped — on a shared
    graph, whatever the ingesting machine wrote. A pre-bookmark
    last_synced_commit seeds any store with no bookmark, once. No bookmark
    yet? pass --bootstrapEmpty or --bootstrapSynced (see each flag's own
    help, and --store).

    --domain scopes which changes are applied, but never advances a
    bookmark: a domain-scoped run only classified and applied that domain's
    slice of the range, so moving a bookmark past it would silently strand
    every other domain's changes in that same range. A later unscoped `vault
    sync` still starts from the same bookmarks, applies whatever was missed,
    and idempotently re-applies what the scoped run already did.

    Applies committed content only (never the working tree) and never
    commits. Refuses while a merge/rebase is in progress, while files under
    .artmind/ have unresolved conflicts (`vault resolve` settles artmind's
    generated ones), while the ingest worker is running, or while a bookmark
    is not in HEAD's history (pull first).
    """
    _setup_logger()
    from artmind import vault as vault_mod
    from artmind.vault_sync import VaultSyncError, sync as vault_sync_fn

    try:
        vault_dir = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if vault_dir is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )
    try:
        result = vault_sync_fn(
            vault_dir,
            domains=_parse_domains(domain) if domain else None,
            bootstrap_empty=bootstrap_empty,
            bootstrap_synced=bootstrap_synced,
            dry_run=dry_run,
            store=store,
        )
    except VaultSyncError as e:
        raise click.ClickException(str(e))
    except Exception as e:
        raise click.ClickException(str(e))
    _echo_json(result, compact)


@vault.command("resolve")
@click.option("--dryRun", "dry_run", is_flag=True, help="Show the side chosen for each folder, table and record, and why, writing nothing.")
@compact_option
def vault_resolve_cmd(dry_run, compact):
    """Settle merge conflicts in artmind's generated files (.artmind/data/**), deterministically, and stage the result.

    Run it while Obsidian Git's merge is stopped on conflicts. For each
    conflicted unit it picks ONE whole side: a KG document folder (all its
    files together) takes the side extracted from the merged note's body,
    else the greater fingerprint; a structured table (CSV + .meta.json
    together) the later refresh; a curation record a per-kind rule (a
    conflict: a decision beats open, then the later change). Every rule reads
    content only, so two machines resolving the same conflict pick the same
    bytes. Your notes and human-curated files (same_as.yaml, schemas,
    mappings) are listed under `reported` and never touched; a folder whose
    note is still conflicted is `pending` until you resolve the note.

    The one git write artmind makes: `git checkout` of the chosen side and
    `git add`, only for paths under .artmind/data/, only while a merge is in
    progress. It never commits -- Obsidian Git (or you) concludes the merge.
    """
    _setup_logger()
    from artmind import vault as vault_mod
    from artmind.vault_resolve import ResolveError, resolve

    try:
        vault_dir = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if vault_dir is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )
    try:
        result = resolve(vault_dir, dry_run=dry_run)
    except ResolveError as e:
        raise click.ClickException(str(e))
    _echo_json(result, compact)


@vault.command("doctor")
@compact_option
def vault_doctor_cmd(compact):
    """Read-only checks that this vault is safe for Obsidian Git to auto-commit and merge.

    Checks that artmind's .gitignore/.gitattributes blocks are current, that
    no gitignored path is still tracked, that pulls merge rather than rebase,
    Obsidian Git's stored settings, a leftover ARTMIND_VAULT_GIT_PUSH, and a
    second sync tool on the same folder. Prints the exact fix for each
    problem and changes nothing. Exits 1 when any check fails.
    """
    _setup_logger()
    from artmind import vault as vault_mod
    from artmind.vault_doctor import run as doctor_run

    try:
        vault_dir = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if vault_dir is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )
    result = doctor_run(vault_dir)
    _echo_json(result, compact)
    if not result["ok"]:
        raise SystemExit(1)


@vault.command("carry-over")
@click.option("--from", "source", required=True, type=click.Path(file_okay=False), help="The v1 vault's root directory.")
@dry_run_option("Report what each step would copy, seed and write, writing nothing.")
@compact_option
def vault_carry_over_cmd(source, dry_run, compact):
    """Bring a v1 vault's documents, config, schemas, tables and same-as decisions into this fresh v2 vault.

    Run inside the new vault (cwd or ARTMIND_VAULT); --from is the v1 vault root.
    Steps, each reported in `effect.changes`: documents (every file outside
    .artmind/ .git/ .obsidian/ .claude/ .opencode/ .pi/, paths kept); config
    (`.artmind/domains/{views,topic_plans,mart,insights,preprocess,plan,metadata,
    table_mappings}/`, `.artmind/reviews/`, and v1's `ingest.mappings`/`trigger`
    merged into vault.yaml, never `vault_id`); schemas (a packaged counterpart
    replaces the v1 file; a vault-only schema is copied and validated, its issues
    listed under `schemas.failing`, see docs/schema-port-guide.md); structured
    tables; vocabulary (each v1 same-as group of one `identity: name` class the
    target schema declares becomes one `accepted` entry, `source: carry-over`,
    merged into an existing entry of that name; other groups are dropped and
    counted); and the successor (v1's data_model.yaml names this vault).

    A file already in the target is left alone (conflicts are reported). A schema
    that fails validation does not stop the other steps. Not copied: traces,
    conversations, caches, insights snapshots, the registry, staging, curation
    records, same_as.yaml, logs. Refuses when --from is this vault or not a vault,
    or when this vault already holds staged data or a registry. --dryRun writes
    nothing.
    """
    _setup_logger()
    from artmind import carry_over as co
    from artmind import vault as vault_mod

    try:
        target = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if target is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into the new vault (or set ARTMIND_VAULT) and run carry-over there."
        )
    p = co.plan(target, Path(source).expanduser())
    result = co.payload(p) if dry_run else None
    if not dry_run:
        co.apply(p)
        result = co.payload(p)
    _echo_json(with_effect(result, co.effect(p), dry_run), compact)


# ── the machine vault registry (spec 2026-12-12-machine-vault-registry-design.md) ──


def _registry_vault_arg(vault_dir: str | None) -> Path:
    """`--vault`, else the vault the cwd is in. The registry is machine-scoped, so these
    commands never refuse for being outside a vault when `--vault` is given."""
    if vault_dir:
        return Path(vault_dir).expanduser().resolve()
    from artmind import vault as vault_mod

    try:
        found = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if found is None:
        raise click.ClickException("Not inside an artmind vault: pass --vault DIR.")
    return found


def _registry_health(entry, local: Path | None) -> tuple[str, str | None]:
    """(health, warning) for one entry: up | down | other-vault | missing-dir."""
    from artmind import vault as vault_mod
    from artmind import vault_registry as vr

    if not vault_mod.is_vault(entry.vault):
        return "missing-dir", (
            f"'{entry.name}': {entry.vault} is not a vault any more (moved, deleted or not mounted); "
            f"kept -- `artmind vault deregister --vault {shlex.quote(str(entry.vault))}` forgets it")
    health = vr.probe_health(entry.serve)
    if health is None:
        return "down", None
    served = health.get("vault")
    try:
        same = served is not None and Path(served).resolve() == entry.vault.resolve()
    except OSError:
        same = False
    if same:
        return "up", None
    return "other-vault", (
        f"'{entry.name}': port {entry.serve} is held by another vault's serve ({served or 'no vault'})")


@vault.command("list")
@compact_option
def vault_list_cmd(compact):
    """The vaults registered on this machine, each with its ports and whether its serve is up.

    Reads ~/.artmind/vaults.yaml and asks each entry's `/health` once (0.5 s each, in
    order). `local` marks the vault the current directory is in. An entry whose
    directory is gone is reported, never removed. Read-only; works from any directory.
    """
    from artmind import vault as vault_mod
    from artmind import vault_registry as vr

    try:
        local = vault_mod.resolve_vault()
    except vault_mod.VaultError:
        local = None
    rows, warnings = [], []
    for entry in vr.load():
        health, warning = _registry_health(entry, local)
        if warning:
            warnings.append(warning)
        try:
            is_local = local is not None and entry.vault.resolve() == local
        except OSError:
            is_local = False
        rows.append({**entry.to_json(), "local": is_local, "health": health})
    _echo_json({
        "warnings": warnings,
        "next": None if rows else "run `artmind init` inside a vault to register it",
        "registry": str(vr.registry_file()),
        "vaults": rows,
    }, compact)


@vault.command("ports")
@click.option("--vault", "vault_dir", type=click.Path(file_okay=False), default=None,
              help="The vault [default: the one the current directory is in].")
@compact_option
def vault_ports_cmd(vault_dir, compact):
    """The ports allocated to one vault: its `serve` and its `admin-ui`. Read-only.

    The Obsidian plugin's read path. A vault with no registry entry exits 1 naming
    the fix (`artmind init` inside it).
    """
    from artmind import vault_registry as vr

    root = _registry_vault_arg(vault_dir)
    entry = vr.find(root)
    if entry is None:
        raise click.ClickException(
            f"{root} is not in the machine registry; run `artmind init` inside it to register it.")
    _echo_json({"vault": str(entry.vault), "name": entry.name,
                "ports": {"serve": entry.serve, "admin_ui": entry.admin_ui}}, compact)


def _registry_effect(plan, *, removing: bool) -> Effect:
    from artmind import vault_registry as vr

    entry = plan.entry
    quoted = shlex.quote(str(entry.vault))
    if removing:
        sample = [f"{entry.name}: removed"]
        summary = f"forget '{entry.name}' in {vr.registry_file()}; the vault itself is untouched"
        undo = f"artmind vault register --vault {quoted} --port {entry.serve}"
    else:
        sample = [f"{entry.name}: serve {entry.serve}, admin-ui {entry.admin_ui}"]
        summary = (f"'{entry.name}' is already registered; nothing changes" if plan.action == "unchanged"
                   else f"{plan.action} '{entry.name}' in {vr.registry_file()}"
                        + (f"; {', '.join(plan.config_lines)} in its config.env" if plan.config_lines else ""))
        undo = f"artmind vault deregister --vault {quoted}"
    changes = [] if plan.action == "unchanged" else [Change("vault_registry", 1, sample)]
    records = [str(vr.registry_file())] + ([str(entry.vault / ".artmind" / "config.env")]
                                            if plan.config_lines else [])
    return Effect(summary=summary, changes=changes, reversible=True, undo=undo, travels=False,
                  records=records)


@vault.command("register")
@click.option("--vault", "vault_dir", type=click.Path(file_okay=False), default=None,
              help="The vault [default: the one the current directory is in].")
@click.option("--name", default=None, help="Its name in the registry [default: the directory name]; unique.")
@click.option("--port", type=int, default=None,
              help="Its serve port, replacing the allocated or hand-set one (also written into its config.env).")
@dry_run_option("Report the entry and config.env lines it would write; write nothing", legacy=False)
@compact_option
def vault_register_cmd(vault_dir, name, port, dry_run, compact):
    """Register a vault in the machine registry, or correct its entry.

    Allocates a serve and an admin-ui port no other registered vault uses (8377-8379
    stay free for the command defaults), records them in ~/.artmind/vaults.yaml and
    writes them into the vault's own config.env, which is where `serve` and
    `admin-ui` read their port. A port already set in config.env is kept. `artmind
    init` and `artmind vault new` do this for you; use this to adopt a vault, rename
    its entry, or move it to another port (`--port`).
    """
    from artmind import vault_registry as vr

    root = _registry_vault_arg(vault_dir)
    try:
        plan = vr.register(root, name=name, port=port, dry_run=True)
        effect = _registry_effect(plan, removing=False)
        if not dry_run:
            plan = vr.register(root, name=name, port=port)
    except vr.RegistryError as e:
        raise click.ClickException(str(e))
    _echo_json(with_effect({
        "warnings": plan.warnings,
        "next": None if dry_run else
        f"restart the vault's serve and admin-ui so they listen on {plan.entry.serve} / {plan.entry.admin_ui}",
        "action": plan.action, "entry": plan.entry.to_json(),
        "config_lines": plan.config_lines, "adopted": sorted(plan.adopted),
    }, effect, dry_run), compact)


@vault.command("deregister")
@click.option("--vault", "vault_dir", type=click.Path(file_okay=False), default=None,
              help="The vault [default: the one the current directory is in]; may no longer exist.")
@dry_run_option("Report the entry it would remove; write nothing", legacy=False)
@compact_option
def vault_deregister_cmd(vault_dir, dry_run, compact):
    """Remove a vault's entry from the machine registry. The vault itself is untouched.

    Warns when a serve still answers on the entry's port. Its config.env keeps its
    port lines, so `artmind vault register` brings the same ports back.
    """
    from artmind import vault_registry as vr

    root = Path(vault_dir).expanduser().resolve() if vault_dir else _registry_vault_arg(None)
    try:
        plan = vr.deregister(root, dry_run=True)
        effect = _registry_effect(plan, removing=True)
        if not dry_run:
            plan = vr.deregister(root)
    except vr.RegistryError as e:
        raise click.ClickException(str(e))
    _echo_json(with_effect({"warnings": plan.warnings, "action": plan.action,
                            "entry": plan.entry.to_json()}, effect, dry_run), compact)


@vault.command("migrate-frontmatter")
@click.option("--dryRun", "dry_run", is_flag=True, help="Report which notes would be rewritten and what would move into document.json, writing nothing.")
@compact_option
def vault_migrate_frontmatter_cmd(dry_run, compact):
    """Move per-ingest fields (_version, _content_sha256, ...) out of every note's frontmatter into its staging document.json -- once.

    Notes keep only `_artmind_id` and `_domain` (spec 2026-09-26 R6); older
    artmind also wrote `_version`, `_content_sha256`, `_source_sha256`,
    `_source_commit`, `_ingested_at`, `_source_path`, `_source_type` and
    `_status` on every ingest. This copies each into the note's staging
    folder (`.artmind/data/kg/<domain>/<note>/document.json`) where that key
    is absent, then rewrites the note without them -- body, your own keys,
    their order and line endings untouched. Converted binaries' markdown
    (`.artmind/data/documents/markdowns/`) is migrated the same way.

    Pause Obsidian Git's auto commit-and-sync first (the command reminds
    you), then commit the result as one change. Idempotent and resumable:
    re-run it after an interruption. A note with no staging folder keeps its
    fields (they still work) and is listed under `skipped`, as is any note
    that cannot be migrated safely (unreadable frontmatter, a BOM, a copy that
    shares another note's `_artmind_id`, a symlink out of the vault); it is
    left untouched and the run carries on. Refuses while a merge/rebase is in
    progress, the ingest worker is running, or the vault is not a git repo.
    Writes no git and no graph.
    """
    _setup_logger()
    from artmind import vault as vault_mod
    from artmind.frontmatter_migration import PAUSE_NOTICE, MigrationError, migrate

    try:
        vault_dir = vault_mod.resolve_vault()
    except vault_mod.VaultError as e:
        raise click.ClickException(str(e))
    if vault_dir is None:
        raise click.ClickException(
            "Not inside an artmind vault.\n"
            "  cd into one, or run `artmind init` to make this directory a vault."
        )
    click.echo(PAUSE_NOTICE, err=True)
    try:
        result = migrate(vault_dir, dry_run=dry_run)
    except MigrationError as e:
        raise click.ClickException(str(e))
    _echo_json(result, compact)


# ── artmind setup ──────────────────────────────────────────────────────────────


@cli.command("init")
@click.argument("directory", type=click.Path(file_okay=False), default=".")
@click.option("--force", is_flag=True, help="Also overwrite the vault's schemas and meta.yaml with the packaged versions "
              "(refused if any has uncommitted changes).")
@click.option("--schema", "schema_names", multiple=True,
              help="With --force: refresh only this packaged schema (repeatable, comma-splittable; adds it if absent), e.g. personal_journal.")
@dry_run_option("List every file, link and plugin copy it would write, and the registry entry; "
                "write nothing (not with --force)", legacy=False)
@compact_option
def init(directory: str, force: bool, schema_names: tuple[str, ...], dry_run: bool, compact: bool):
    """Make DIRECTORY (default: the current one) an artmind vault, or bring an existing one up to date.

    The vault is your Obsidian vault, your git repo and your artmind knowledge
    base at once — `git init` for knowledge. Everything artmind knows about it
    lives in `.artmind/` inside it, and every command run from anywhere beneath
    it anchors here (docs/vault.md). Idempotent: re-run it after upgrading
    artmind to refresh the .gitignore block, skills and Obsidian plugin.

    To create a new vault from scratch -- Neo4j instance, GitHub repo and
    Obsidian plugins included -- use `artmind vault new NAME`, which runs this
    underneath.

    A vault's schemas are yours, so a plain `init` never overwrites one. After
    upgrading artmind, `init --force` replaces the vault's schemas and meta.yaml
    with the packaged versions (`--schema NAME` limits it to chosen schemas),
    discarding any local edits to them. It refuses unless git can restore every
    file it would change, so commit first and review the result with `git diff`.
    Notes already ingested are not re-read under a changed schema (an unchanged
    note takes the metadata-only fast path): re-extract them with
    `artmind ingest async|sync <folder> --reextract`.

    It also registers the vault in this machine's vault registry
    (~/.artmind/vaults.yaml), allocating its serve and admin-ui ports and writing
    them into its config.env; re-running it adopts a vault made before the
    registry existed. `--dryRun` lists all of it and writes nothing.
    """
    from artmind.setup import SOURCE_CHECKOUT_MESSAGE, is_artmind_source, refresh_vault_domains, scaffold_vault

    names = [n.strip() for item in schema_names for n in item.split(",") if n.strip()]
    if names and not force:
        raise click.UsageError("--schema only applies together with --force.")
    if dry_run and force:
        raise click.UsageError("--dryRun does not cover --force; run `artmind init --dryRun` on its own.")

    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise click.ClickException(f"{root} does not exist.")
    if is_artmind_source(root):
        # Before `git init` / scaffolding: nothing may be written into the repo.
        raise click.ClickException(SOURCE_CHECKOUT_MESSAGE.format(root=root))
    if dry_run:
        _init_dry_run(root, compact)
        return

    git_initialised = False
    if not (root / ".git").exists():
        # The vault IS a repo: document identity, history, and the ingest
        # cursor all key off it.
        result = subprocess.run(
            ["git", "init", "-q"], cwd=root, capture_output=True, text=True
        )
        if result.returncode != 0:
            raise click.ClickException(f"git init failed: {result.stderr.strip()}")
        git_initialised = True

    try:
        summary = scaffold_vault(root)
    except Exception as e:
        raise click.ClickException(str(e))

    refreshed = None
    if force:
        try:
            refreshed = refresh_vault_domains(root, names or None)
        except ValueError as e:
            raise click.ClickException(str(e))

    registry, registry_warnings = _init_register(root)

    click.echo(f"Vault:    {summary['vault']}", err=True)
    if git_initialised:
        click.echo("Git:      initialised", err=True)
    click.echo(f"Schemas:  {', '.join(summary['schemas']) or '(none)'}", err=True)
    if refreshed is not None:
        click.echo(
            f"Refreshed: {', '.join(refreshed['updated']) or '(nothing changed)'}"
            + (f"; added {', '.join(refreshed['added'])}" if refreshed["added"] else "")
            + (f"; {len(refreshed['unchanged'])} already current" if refreshed["unchanged"] else ""), err=True
        )
        if refreshed["updated"]:
            click.echo("          review with `git diff .artmind/domains`, then commit; then re-extract affected notes "
                "with `artmind ingest async <folder> --reextract`.", err=True)
    click.echo(f"Skills:   {len(summary['skills'])} linked", err=True)
    plugin = summary.get("obsidian_plugin") or {}
    plugin_status = plugin.get("status")
    reload_hint = " -- reload it in Obsidian (or restart Obsidian)"
    if plugin_status == "installed":
        enabled = " and enabled" if plugin.get("enabled") == "added" else ""
        click.echo(f"Plugin:   artmind {plugin['version']} installed{enabled} in .obsidian/plugins/artmind/{reload_hint}", err=True)
    elif plugin_status == "updated":
        click.echo(f"Plugin:   artmind {plugin['previous']} -> {plugin['version']}{reload_hint}", err=True)
    elif plugin_status == "current":
        click.echo(f"Plugin:   artmind {plugin['version']} (current)", err=True)
    elif plugin_status == "no_obsidian":
        click.echo("Plugin:   skipped -- no .obsidian/ yet; open this folder as a vault in Obsidian once, then re-run `artmind init`", err=True)
    elif plugin_status == "not_packaged":
        click.echo("Plugin:   skipped -- this artmind build has no Obsidian plugin (`just obsidian-plugin-build` in the checkout)", err=True)
    if plugin.get("enabled") == "failed":
        click.echo("          could not read .obsidian/community-plugins.json -- enable artmind in Obsidian's settings", err=True)
    click.echo(f"Manifest: {root / '.artmind' / 'vault.yaml'}", err=True)
    vault_id = summary.get("vault_id")
    if vault_id and summary.get("vault_id_minted"):
        click.echo(
            f"Vault id: {vault_id} (new -- let Obsidian Git commit "
            ".artmind/vault.yaml before running `artmind init` in another clone)", err=True
        )
    elif vault_id:
        click.echo(f"Vault id: {vault_id}", err=True)
    if registry["action"] == "failed":
        click.echo(f"Registry: not registered -- {registry_warnings[0]}", err=True)
    else:
        ports = registry["ports"]
        click.echo(f"Registry: {registry['name']} ({registry['action']}) -- serve {ports['serve']}, "
                   f"admin-ui {ports['admin_ui']}", err=True)

    machine_config = summary.get("machine_config", {})
    action = machine_config.get("action")
    machine_path = machine_config.get("path")
    if action == "migrated":
        click.echo(f"Machine:  migrated {machine_config['source']} -> {machine_path}", err=True)
    elif action == "seeded":
        click.echo(
            f"Machine:  seeded {machine_path} from env.example defaults —"
            f" review it (LLM provider, API key, embedding model)", err=True
        )
    elif action == "missing":
        click.echo(
            f"\nWarning: {machine_path} does not exist yet. This is the ONE file shared"
            f" by every vault on this machine (LLM provider, API key, embedding model —"
            f" docs/vault.md, \"Machine-level config\"); without it, this vault has no"
            f" configured LLM at all and extraction will fail with no explanation."
            f" Create it from artmind/env.example's machine-level keys"
            f" (ARTMIND_KG_LLM_*, ARTMIND_OPENROUTER_API_KEY, ARTMIND_KG_EMBEDDINGS_*, ...).", err=True
        )

    click.echo(
        f"\nNext:\n"
        f"  $EDITOR {root / '.artmind' / 'config.env'}   # Neo4j connection, if not set yet\n"
        f"  artmind setup                                  # graph constraints + indexes\n"
        f"  $EDITOR {root / '.artmind' / 'vault.yaml'}   # map folders to domains\n"
        f"  artmind ingest async .                         # ingest this vault's documents\n"
        f"\nCreating a new vault from scratch? `artmind vault new NAME` does all of this,\n"
        f"plus the Neo4j instance, a private GitHub repo and the Obsidian plugins.", err=True
    )
    _echo_json({
        "warnings": registry_warnings,
        "vault": str(summary["vault"]),
        "git_initialised": git_initialised,
        "schemas": list(summary["schemas"]),
        "refreshed": refreshed,
        "skills": len(summary["skills"]),
        "obsidian_plugin": plugin_status,
        "vault_id": vault_id,
        "machine_config": action,
        "manifest": str(root / ".artmind" / "vault.yaml"),
        "registry": registry,
        "next": "artmind setup",
    }, compact)


def _registry_summary(plan) -> dict:
    return {"action": plan.action, "name": plan.entry.name,
            "ports": {"serve": plan.entry.serve, "admin_ui": plan.entry.admin_ui},
            "config_lines": plan.config_lines}


def _init_register(root: Path) -> tuple[dict, list[str]]:
    """Register the vault `init` just scaffolded. A refusal (a name taken by another
    vault, an adopted port already allocated) is a warning naming the fix, never a
    failed `init`: the vault is made either way."""
    from artmind import vault_registry as vr

    try:
        return _registry_summary(vr.register(root)), []
    except vr.RegistryError as e:
        return {"action": "failed"}, [f"{e} (then re-run `artmind init`)"]


def _init_dry_run(root: Path, compact: bool) -> None:
    """`init --dryRun` (registry plan A2): what a real run would write, nothing written."""
    from artmind import vault as vault_mod
    from artmind import vault_registry as vr
    from artmind.setup import plan_scaffold_vault

    try:
        planned = plan_scaffold_vault(root)
    except (ValueError, vault_mod.VaultError) as e:
        raise click.ClickException(str(e))
    if not (root / ".git").exists():
        planned.insert(0, f"git init {root}")
    warnings: list[str] = []
    if vault_mod.is_vault(root):
        try:
            registry = _registry_summary(vr.register(root, dry_run=True))
        except vr.RegistryError as e:
            registry, warnings = {"action": "failed"}, [str(e)]
    else:
        registry = _planned_new_registration(root)
    if registry.get("config_lines") and registry["action"] != "unchanged":
        planned.append(f"write {', '.join(registry['config_lines'])} into {root / '.artmind' / 'config.env'}")
    for line in planned:
        click.echo(f"  {line}", err=True)
    click.echo("Dry run: nothing was written." if planned else "Dry run: nothing would change.", err=True)
    _echo_json({"warnings": warnings, "dry_run": True, "vault": str(root), "planned": planned,
                "registry": registry, "next": None if not planned else f"artmind init {shlex.quote(str(root))}"},
               compact)


def _planned_new_registration(root: Path) -> dict:
    """The entry a not-yet-scaffolded directory would get: the same name and allocation
    rules as `vault_registry.register`, without the vault it needs to exist."""
    from artmind import vault_registry as vr

    entries = vr.load()
    if root.name in {e.name for e in entries}:
        return {"action": "failed"}
    used = {p for e in entries for p in (e.serve, e.admin_ui)}
    serve = vr.allocate_port(base=vr.SERVE_DEFAULT, used=used)
    admin = vr.allocate_port(base=vr.ADMIN_UI_DEFAULT, used=used | {serve})
    return {"action": "registered", "name": root.name, "ports": {"serve": serve, "admin_ui": admin},
            "config_lines": [f"{vr.SERVE_PORT_ENV}={serve}", f"{vr.ADMIN_UI_PORT_ENV}={admin}"]}


@cli.group("skills")
def skills_group():
    """Agent skills for folders outside a vault.

    `install` copies the skills meant for a project folder's own agent (`artmind-search`,
    `artmind-baseline`) into it. Vaults and the run folder get theirs from `init` and `setup`.
    """


@skills_group.command("install")
@click.option("--dir", "target_dir", type=click.Path(exists=True, file_okay=False, path_type=Path),
              default=None, help="The project folder [default: the current folder]; never a vault.")
@dry_run_option("List the skill folders it would copy; write nothing", legacy=False)
@compact_option
def skills_install(target_dir: "Path | None", dry_run: bool, compact: bool) -> None:
    """Copy the project-folder skills into DIR/.claude/skills/ (Claude Code and opencode read it).

    The set is every packaged skill whose frontmatter says `audience: project`. Refuses inside
    a vault (its agent uses the vault's own links) and refuses when one of those skill folders
    already exists there, so nothing is overwritten. Remove one by deleting its folder.
    """
    from artmind.cli_conventions import Change, Effect, with_effect
    from artmind.setup import PACKAGE_SKILLS_DIR, PROJECT_AUDIENCE, skill_audience
    from artmind.vault import find_vault

    folder = (target_dir or Path.cwd()).resolve()
    vault = find_vault(folder)
    if vault is not None:
        raise click.ClickException(
            f"{folder} is inside the vault {vault}: its agent gets skills from `artmind init` there; "
            "install into a project folder outside every vault")
    skills = sorted(s for s in PACKAGE_SKILLS_DIR.iterdir()
                    if s.is_dir() and skill_audience(s) == PROJECT_AUDIENCE)
    dest_root = folder / ".claude" / "skills"
    present = [s.name for s in skills if (dest_root / s.name).exists()]
    if present:
        raise click.ClickException(
            f"{', '.join(str(dest_root / n) for n in present)} already exist(s); nothing was copied. "
            "Delete the folder to reinstall (your edits in it would be lost)")
    names = [s.name for s in skills]
    effect = Effect(
        summary=f"Copy {len(names)} skill folder(s) into {dest_root}",
        changes=[Change("skill_install", len(names), [str(dest_root / n) for n in names])],
        reversible=True, undo=f"rm -rf {' '.join(shlex.quote(str(dest_root / n)) for n in names)}",
        travels=False, records=[])
    if not dry_run:
        ignore = shutil.ignore_patterns("__pycache__", ".DS_Store")
        for s in skills:
            shutil.copytree(s, dest_root / s.name, ignore=ignore)
    _echo_json(with_effect({
        "command": "skills install", "warnings": [],
        "next": None if dry_run else "restart the folder's agent so it loads the new skills",
        "dir": str(folder), "skills_dir": str(dest_root), "installed": names,
    }, effect, dry_run), compact)


@cli.command("setup")
@compact_option
def setup(compact: bool):
    """Initialize SQLite tables and Neo4j constraints/indexes (idempotent)."""
    try:
        result = setup_all()
        click.echo("SQLite:               " + result["sqlite"], err=True)
        click.echo("Neo4j constraints:    " + ", ".join(result["neo4j_constraints"]), err=True)
        click.echo("Neo4j indexes:        " + ", ".join(result["neo4j_indexes"]), err=True)
        click.echo("Neo4j vector indexes: " + ", ".join(result["neo4j_vector_indexes"]), err=True)
        click.echo("Neo4j fulltext indexes: " + ", ".join(result.get("neo4j_fulltext_indexes", [])), err=True)
        if result.get("legacy_chunk_vectors"):
            click.echo("Legacy chunk vectors: " + result["legacy_chunk_vectors"]["report"].removeprefix("legacy chunk vectors: "), err=True)
        if result.get("topic_page_graph_copy"):
            click.echo("Topic page graph copy: " + result["topic_page_graph_copy"]["report"].removeprefix("topic page graph copy: "), err=True)
        click.echo("\nSetup complete.", err=True)
    except Exception as e:
        raise click.ClickException(str(e))
    legacy = result.get("legacy_chunk_vectors")
    _echo_json({
        "sqlite": result["sqlite"],
        "neo4j_constraints": list(result["neo4j_constraints"]),
        "neo4j_indexes": list(result["neo4j_indexes"]),
        "neo4j_vector_indexes": list(result["neo4j_vector_indexes"]),
        "neo4j_fulltext_indexes": list(result.get("neo4j_fulltext_indexes", [])),
        "legacy_chunk_vectors": legacy["report"].removeprefix("legacy chunk vectors: ") if legacy else None,
        "topic_page_graph_copy": (result["topic_page_graph_copy"]["report"].removeprefix("topic page graph copy: ")
                                  if result.get("topic_page_graph_copy") else None),
    }, compact)


# Data-model gate (spec 2026-11-15 §8.1): every WRITE_COMMANDS entry refuses an
# unmigrated vault; every other command warns once. Machine-only writes (the vault
# registry) touch no vault data and are not gated. Must stay last, after every
# command is registered.
from artmind.cli_conventions import GATED_EXTRA, MACHINE_WRITES, WRITE_COMMANDS  # noqa: E402

_data_model.gate_commands(cli, (set(WRITE_COMMANDS) - MACHINE_WRITES) | GATED_EXTRA)

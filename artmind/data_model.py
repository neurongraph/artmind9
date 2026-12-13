"""The data-model gate (spec 2026-11-15 §8.1).

Two records say which model a vault's data is at, because the data lives in two
places that are migrated separately:

* the run folder's ``data_model.yaml`` -- committed with the vault, it describes
  the committed files (staging, curation, ``same_as.yaml``);
* a ``(:DataModel {id: 'artmind', version})`` node in this machine's Neo4j graph.

Every write path calls :func:`require_current`; read paths call
:func:`warn_if_behind`. The gate is not temporal-specific: a later migration pack
bumps ``CURRENT`` and reuses it. A read never writes either record.
"""
from __future__ import annotations

import datetime
import functools
import os
import sys
import tempfile
import time
from pathlib import Path

import click
import yaml

from paths import CURATION_DIR, DATA_MODEL_FILE, DB_PATH, KG_DIR, SAME_AS_FILE as _SAME_AS_FILE

#: 1 = the original pipeline; 2 = built by the schema-led pipeline. No migration ships: a
#: version-1 vault is replaced by a new v2 vault (`vault new`, `vault carry-over`).
CURRENT = 2
#: Days after `cutover` that a replaced v1 vault's refusal says it is read-only.
READ_ONLY_DAYS = 30
MODEL_FILE: Path = DATA_MODEL_FILE
SAME_AS_FILE: Path = _SAME_AS_FILE
#: Key on the root click context's meta: the behind-message a read carries into its JSON `warnings`.
WARNING_META = "artmind.data_model_warning"
GRAPH_TIMEOUT_S = 2.0
#: A graph that is not known to be current (behind, or unreachable) is re-read after this long.
GRAPH_RETRY_S = 30.0
_clock = time.monotonic

_warned = False
_graph_cache: dict = {}


class DataModelBehind(click.ClickException):
    """A write was attempted on data the code cannot read."""


# ── the committed file ───────────────────────────────────────────────────────

def _write_record(model_file: Path, record: dict) -> None:
    model_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=model_file.parent, prefix=".data_model.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            yaml.safe_dump(record, fh)
        os.replace(tmp, model_file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_record(model_file: Path) -> dict:
    try:
        data = yaml.safe_load(Path(model_file).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def stamp_to(model_file: Path, version: int) -> None:
    """Write `version` to `model_file` atomically (temp file beside it, `os.replace`).
    A `successor` / `cutover` already in the file is kept."""
    record = _read_record(model_file)
    record = {k: v for k, v in record.items() if k in ("successor", "cutover")}
    _write_record(model_file, {"version": int(version), **record})


def _set_key(key: str, value: str, model_file: Path | None = None) -> None:
    target = MODEL_FILE if model_file is None else Path(model_file)
    record = _read_record(target)
    state, version = _file_state(target)
    if state != "ok":
        raise click.ClickException(f"{target} is {state}; cannot record the {key}.")
    record["version"] = version
    record[key] = value
    _write_record(target, record)


def set_successor(path, model_file: Path | None = None) -> None:
    """Record the v2 vault being built to replace this one (keeps `version`; atomic).
    `model_file` names another vault's `data_model.yaml` (`vault carry-over` writes the v1 vault's)."""
    _set_key("successor", str(path), model_file)


def set_cutover(date) -> None:
    """Record the day this vault was replaced by its successor (`YYYY-MM-DD` or a date;
    keeps `version`; atomic)."""
    day = date if isinstance(date, datetime.date) else datetime.date.fromisoformat(str(date))
    _set_key("cutover", day.isoformat())


def replacement() -> tuple[str | None, datetime.date | None]:
    """`(successor, cutover)` from the committed file; None for each that is absent or unreadable."""
    record = _read_record(MODEL_FILE)
    successor = record.get("successor")
    cutover = record.get("cutover")
    if isinstance(cutover, str):
        try:
            cutover = datetime.date.fromisoformat(cutover)
        except ValueError:
            cutover = None
    elif isinstance(cutover, datetime.datetime):
        cutover = cutover.date()
    elif not isinstance(cutover, datetime.date):
        cutover = None
    return (str(successor) if successor else None), cutover


def _today() -> datetime.date:
    return datetime.date.today()


def stamp(version: int) -> None:
    """Record `version` as the committed data's model."""
    stamp_to(MODEL_FILE, version)


def is_fresh(model_file: Path | None = None, db_path: Path | None = None, kg_dir: Path | None = None,
             same_as: Path | None = None, curation_dir: Path | None = None) -> bool:
    """True when the vault holds nothing a model could apply to: no record, no registry,
    no staged folder (`kg/<domain>/<doc>`), no `same_as.yaml`, no curation record. A vault
    cloned to a second machine has the committed ones of these but not the (gitignored)
    registry, so it is not fresh."""
    model_file = MODEL_FILE if model_file is None else model_file
    db_path = DB_PATH if db_path is None else db_path
    kg_dir = KG_DIR if kg_dir is None else kg_dir
    same_as = SAME_AS_FILE if same_as is None else same_as
    curation_dir = CURATION_DIR if curation_dir is None else curation_dir
    if Path(model_file).exists() or Path(db_path).exists() or Path(same_as).exists():
        return False
    if Path(kg_dir).is_dir() and any(Path(kg_dir).glob("*/*")):
        return False
    if Path(curation_dir).is_dir() and any(Path(curation_dir).iterdir()):
        return False
    return True


def _file_state(model_file: Path | None = None) -> tuple[str, int]:
    """`("ok", n)`, `("malformed", 0)` or `("absent", 0)`; never writes."""
    model_file = MODEL_FILE if model_file is None else Path(model_file)
    if not model_file.exists():
        return "absent", 0
    try:
        data = yaml.safe_load(model_file.read_text(encoding="utf-8")) or {}
        return "ok", int(data["version"])
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError):
        return "malformed", 0


def recorded() -> int:
    """The model version the committed data is at: `CURRENT` for a fresh vault, else the
    file's version (0 when absent or unreadable). Never writes."""
    state, version = _file_state()
    if state == "absent":
        return CURRENT if is_fresh() else 0
    return version


def stamp_if_fresh(model_file: Path, db_path: Path, **paths: Path) -> None:
    """Stamp `model_file` current when the vault is fresh (see :func:`is_fresh`)."""
    if is_fresh(model_file, db_path, **paths):
        stamp_to(model_file, CURRENT)


# ── the graph's marker ───────────────────────────────────────────────────────

_READ_MARKER = "MATCH (m:DataModel {id: 'artmind'}) RETURN m.version AS version"
_POPULATED = ("RETURN EXISTS { MATCH (n) WHERE n:Document OR n:DocumentHistory OR n:Entity } "
              "AS populated")
_WRITE_MARKER = "MERGE (m:DataModel {id: 'artmind'}) SET m.version = $version"


def stamp_graph(session, version: int) -> None:
    """Record `version` as this graph's model (the pack's stamp step calls this)."""
    session.run(_WRITE_MARKER, version=int(version)).consume()
    _graph_cache.update(version=int(version), at=_clock())


def _open_session():
    from artmind.graph_query import neo4j_session

    return neo4j_session(timeout=GRAPH_TIMEOUT_S, quiet=True)


def read_graph_version(stamp_fresh: bool = False) -> int | None:
    """The graph's model: the marker's version; `CURRENT` for a graph with no
    Document/DocumentHistory/Entity nodes (marked at once when `stamp_fresh`); 0 for a
    populated graph without a marker; None when the graph cannot be reached (the command's
    own store check reports that). Only a current graph is cached for the process; 0 and
    None are re-read after `GRAPH_RETRY_S`, so a migration done by another process, or a
    Neo4j that comes back, is picked up by a long-lived daemon."""
    cached = _graph_cache.get("version", "unset")
    if cached == CURRENT or (cached != "unset" and _clock() - _graph_cache["at"] < GRAPH_RETRY_S):
        return cached
    try:
        with _open_session() as session:
            row = session.run(_READ_MARKER).single()
            marked = row is not None and row["version"] is not None
            if marked:
                version = int(row["version"])
            elif session.run(_POPULATED).single()["populated"]:
                version = 0
            else:
                version = CURRENT
                if stamp_fresh:
                    stamp_graph(session, CURRENT)
                    marked = True
    except Exception:  # noqa: BLE001 - unreachable store: unknown, not behind
        _graph_cache.update(version=None, at=_clock())
        return None
    if version != CURRENT or marked:  # an unmarked fresh graph is not remembered as current
        _graph_cache.update(version=version, at=_clock())
    return version


#: What to say when data is behind: the one-off migration to model 1 was removed (sunset).
_NO_MIGRATION = ("This artmind no longer carries the migration to that model; migrate it with an "
                 "artmind release from before the temporal_v1 sunset, or build a v2 vault "
                 "(`artmind vault new`, then `artmind vault carry-over --from <this vault>`; "
                 "docs/schema-port-guide.md).")


def _parallel_run(version: int) -> bool:
    """A version-1 vault whose v2 successor is being built (no cutover yet): still live."""
    if version >= CURRENT:
        return False
    successor, cutover = replacement()
    return bool(successor) and cutover is None


def _file_problem(command: str, write: bool = True, today: datetime.date | None = None) -> str | None:
    state, version = _file_state()
    if state == "malformed":
        return (f"{command}: data_model.yaml is unreadable. Restore it from git.")
    if state == "absent":
        version = CURRENT if is_fresh() else 0
    if version > CURRENT:
        return (f"{command}: this vault's data is at model {version}, newer than this artmind "
                f"(model {CURRENT}). Upgrade artmind.")
    if version < CURRENT:
        successor, cutover = replacement()
        if successor and cutover is None:
            if write:
                return None  # v1 is still the live vault while v2 is built
            return (f"{command}: this vault is at model {version}; a v2 vault is being built at "
                    f"{successor}.")
        if successor and cutover is not None:
            until = cutover + datetime.timedelta(days=READ_ONLY_DAYS)
            text = f"{command}: this vault was replaced by {successor} on {cutover.isoformat()}"
            if not write:
                return text + "; write there."
            text += "; write there"
            if (today or _today()) <= until:
                text += f" (read-only until {until.isoformat()})"
            return text
        return (f"{command}: this vault's data is at model {version}, the code needs {CURRENT}. "
                f"{_NO_MIGRATION}")
    return None


def _graph_problem(command: str, version: int | None) -> str | None:
    if version is None or version == CURRENT:
        return None
    if version > CURRENT:
        return (f"{command}: this graph's data is at model {version}, newer than this artmind "
                f"(model {CURRENT}). Upgrade artmind.")
    return (f"{command}: this graph's data is at model {version}, the code needs {CURRENT}. "
            f"{_NO_MIGRATION}")


def _dry_run() -> bool:
    ctx = click.get_current_context(silent=True)
    return bool(ctx is not None and ctx.params.get("dry_run"))


def require_current(command: str, *, stamp_fresh: bool = True, dry_run: bool | None = None) -> None:
    """Refuse a write when the committed data or this graph predates the code. A first
    write on a truly fresh vault (or graph) records `CURRENT`; a dry run stamps nothing,
    and neither does `stamp_fresh=False` (a restore or import brings data of unknown model)."""
    problem = _file_problem(command)
    if problem:
        raise DataModelBehind(problem)
    quiet = _dry_run() if dry_run is None else dry_run
    quiet = quiet or not stamp_fresh
    state, file_version = _file_state()
    if state == "ok" and _parallel_run(file_version):
        return  # the v1 vault's own graph is version 1 too; nothing to stamp
    if not quiet and state == "absent":
        stamp(CURRENT)  # is_fresh held above
    problem = _graph_problem(command, read_graph_version(stamp_fresh=not quiet))
    if problem:
        raise DataModelBehind(problem)


def warn_if_behind() -> None:
    """A read: say once on stderr (and in the command's JSON `warnings`) that the committed
    record is behind. Checks the file only (a read opens no Neo4j connection for this);
    never fails, never writes."""
    try:
        text = _file_problem("this command", write=False)
    except Exception:  # noqa: BLE001 - a warning must not break a read
        return
    if not text:
        return
    ctx = click.get_current_context(silent=True)
    if ctx is not None:
        ctx.find_root().meta[WARNING_META] = text
    global _warned
    if not _warned:
        _warned = True
        print(f"artmind: {text}", file=sys.stderr)


#: Commands exempt from the gate: a migration pack is how a vault gets current (none ships now).
EXEMPT_PREFIX = "migrate"

#: Commands that do not warn: `init` and `vault new` run before the vault they name exists, so
#: the paths here still point at the machine folder and would report its state, not the
#: vault's; both stamp a fresh vault themselves.
NO_WARNING = frozenset({"init", "vault new"})


def gate_commands(root: click.Group, write_paths) -> None:
    """Wrap every leaf command of `root`: a write path (`write_paths`, space-separated
    Click paths) calls :func:`require_current`; any other command except `migrate ...`
    calls :func:`warn_if_behind`. Group callbacks warn only when they run on their own."""
    write_paths = set(write_paths)

    def walk(group: click.Group, prefix: str) -> None:
        for name, cmd in group.commands.items():
            path = f"{prefix} {name}".strip()
            is_group = isinstance(cmd, click.Group)
            if is_group:
                walk(cmd, path)
                if not cmd.invoke_without_command:
                    continue
            if path == "migrate" or path.startswith("migrate ") or cmd.callback is None:
                continue
            if getattr(cmd.callback, "_data_model_gated", False):
                continue
            inner = cmd.callback
            if path in write_paths:
                def run(*a, _inner=inner, _path=path, **kw):
                    require_current(_path)
                    return _inner(*a, **kw)
            elif path in NO_WARNING:
                def run(*a, _inner=inner, **kw):
                    return _inner(*a, **kw)
            else:
                def run(*a, _inner=inner, _group=is_group, **kw):
                    ctx = click.get_current_context(silent=True)
                    if not (_group and ctx is not None and ctx.invoked_subcommand):
                        warn_if_behind()
                    return _inner(*a, **kw)
            run = functools.wraps(inner)(run)
            run._data_model_gated = True  # type: ignore[attr-defined]
            cmd.callback = run

    walk(root, "")

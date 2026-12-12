"""Background refresh of the `health` part (spec 2026-11-02 §4).

Only the long-lived servers (`serve`, `chat-ui`, `admin-ui`) call `enable_background()`
at start. A one-shot CLI call never does, so `schedule_health` is then a no-op and no
thread starts. Debounced: at most one rebuild per domain per `DEBOUNCE_S`.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from loguru import logger

DEBOUNCE_S = 300.0

_lock = threading.Lock()
_enabled = False
_last: dict = {}  # domain -> monotonic time of the last scheduled rebuild
_running: set = set()
_clock: Callable[[], float] = time.monotonic
_spawn: Callable[[Callable[[], None]], None] | None = None  # tests run the job inline


def enable_background() -> None:
    global _enabled
    _enabled = True


def disable_background() -> None:
    global _enabled
    _enabled = False


def enabled() -> bool:
    return _enabled


def reset(clock: Callable[[], float] | None = None, spawn=None) -> None:
    global _enabled, _clock, _spawn
    with _lock:
        _enabled = False
        _last.clear()
        _running.clear()
    _clock = clock or time.monotonic
    _spawn = spawn


def _job(domain: str) -> None:
    try:
        from artmind.catalogue import cache

        cache.rebuild([domain], ["health"])
    except Exception:
        logger.exception("catalogue: background health refresh failed for {}", domain)
    finally:
        with _lock:
            _running.discard(domain)


def schedule_health(domains) -> list:
    """Start a background `health` rebuild for each domain not rebuilt in the last
    `DEBOUNCE_S`. Returns the domains scheduled; `[]` unless `enable_background()` ran."""
    if not _enabled:
        return []
    now = _clock()
    started = []
    with _lock:
        for d in domains:
            if d in _running or now - _last.get(d, -DEBOUNCE_S) < DEBOUNCE_S:
                continue
            _last[d] = now
            _running.add(d)
            started.append(d)
    for d in started:
        if _spawn is not None:
            _spawn(lambda d=d: _job(d))
        else:
            threading.Thread(target=_job, args=(d,), name=f"catalogue-health-{d}", daemon=True).start()
    return started


# ── the daily topic plan check (spec 2026-11-10 §8.3) ─────────────────────────

TOPIC_CHECK_INTERVAL_S = 24 * 3600.0
TOPIC_CHECK_FIRST_S = 120.0
_topic_thread: threading.Thread | None = None


def start_topic_checks(auto_refresh: bool = False) -> bool:
    """Start the daily freshness check of every topic plan (no LLM); `auto_refresh` (the admin
    console only) also refreshes plans that opted in. Once per process; False if running."""
    global _topic_thread
    with _lock:
        if _topic_thread is not None and _topic_thread.is_alive():
            return False

        def loop():
            from artmind.topics import schedule

            time.sleep(TOPIC_CHECK_FIRST_S)
            while True:
                try:
                    schedule.run_once(auto_refresh=auto_refresh)
                except Exception:
                    logger.exception("topics: daily plan check failed")
                time.sleep(TOPIC_CHECK_INTERVAL_S)

        _topic_thread = threading.Thread(target=loop, name="topic-plan-checks", daemon=True)
        _topic_thread.start()
    return True


TWIN_CHECK_INTERVAL_S = 24 * 3600.0
TWIN_CHECK_FIRST_S = 600.0
TWIN_RETRY_S = 3600.0
TWIN_MIN_GAP_S = 20 * 3600.0
_twin_thread: threading.Thread | None = None
_twin_retry = threading.Event()


def _twin_stamp_path():
    import paths

    return paths.LOGS_DIR / "twin-last-swept.json"


def _twin_stamps() -> dict:
    import json

    try:
        data = json.loads(_twin_stamp_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _twin_stamp(root: str, now: float) -> None:
    import json

    stamps = {**_twin_stamps(), root: now}
    path = _twin_stamp_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(stamps), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.warning("twins: could not record the sweep time")


def run_twin_checks() -> list[str]:
    """One twin sweep (`twins.sweep`) per family root whose schema declares relationship roles, under
    an exclusive non-blocking lock file (another process sweeping: skip this pass) and skipping a root
    swept less than `TWIN_MIN_GAP_S` ago. A failure is logged and never raised; the sweep is skipped
    while the data model is behind, and while the ingest worker runs (`_twin_retry` is set so the loop
    retries after `TWIN_RETRY_S`). Returns the roots swept."""
    import fcntl

    import paths
    from artmind import data_model, twins
    from artmind.schema_validate import declares_roles, family_schema

    _twin_retry.clear()
    try:
        files = sorted(paths.DOMAIN_SCHEMAS_DIR.glob("*_schema.yaml"))
    except OSError:
        return []
    roots = sorted({f.name[: -len("_schema.yaml")].split(".", 1)[0] for f in files})
    try:
        paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        lock = open(paths.LOGS_DIR / "twin-sweep.lock", "a+")
    except OSError:
        logger.exception("twins: cannot open the lock file")
        return []
    swept: list[str] = []
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            logger.info("twins: another process is sweeping; skipped this pass")
            return []
        for root in roots:
            try:
                if not declares_roles(family_schema(root)):
                    continue
                if time.time() - float(_twin_stamps().get(root) or 0) < TWIN_MIN_GAP_S:
                    continue
                data_model.require_current("sameas twins", stamp_fresh=False)
                twins.sweep([root], dry_run=False)
                _twin_stamp(root, time.time())
                swept.append(root)
            except data_model.DataModelBehind as e:
                logger.info("twins: sweep skipped, the data model is behind ({})", e.message)
                return swept
            except twins.WorkerRunning as e:
                logger.info("twins: the ingest worker is running; this pass stops, retrying in 1 h ({})", e)
                _twin_retry.set()
                return swept
            except Exception:
                logger.exception("twins: daily sweep of {} failed", root)
    return swept


def start_twin_checks() -> bool:
    """Start the daily undated-twin sweep (links strong matches, proposes the rest; no LLM), in `serve`
    and the admin console only. Once per process; False if already running."""
    global _twin_thread
    with _lock:
        if _twin_thread is not None and _twin_thread.is_alive():
            return False

        def loop():
            time.sleep(TWIN_CHECK_FIRST_S)
            while True:
                try:
                    run_twin_checks()
                except Exception:
                    logger.exception("twins: daily sweep failed")
                time.sleep(TWIN_RETRY_S if _twin_retry.is_set() else TWIN_CHECK_INTERVAL_S)

        _twin_thread = threading.Thread(target=loop, name="twin-checks", daemon=True)
        _twin_thread.start()
    return True

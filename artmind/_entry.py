"""Lightweight console entry point for the `artmind` script.

When a `artmind serve` daemon is running, `artmind query ...` calls are proxied
to it over localhost HTTP, skipping the ~2s of heavy imports every CLI process
otherwise pays. All other commands — and query calls when no daemon is up —
fall through to the full CLI unchanged.

A daemon is used only when its `/health` names the vault this process would
resolve (or none, for both): two vaults can be open at once, and a query
answered from another vault's graph is worse than a slow one. The port tried
first is `$ARTMIND_SERVE_PORT` (default 8377); when that is not this vault's
serve, the vault's own port from its `config.env` (allocated by the machine
vault registry) is tried next, so an agent that `cd`s or sets ARTMIND_VAULT
into another vault still reaches that vault's warm serve.

This module must import stdlib only (artmind.vault is stdlib-only too); the fast
path's entire point is avoiding artmind.cli's import tree. Set
ARTMIND_NO_PROXY=1 to always run in-process.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path

from artmind.vault import VaultError, drop_inherited_config, resolve_vault, serve_port_from_config

DEFAULT_PORT = 8377
HEALTH_TIMEOUT = 0.25
QUERY_TIMEOUT = 600

#: Query-trace id sources (docs/superpowers/specs/2026-10-11-query-review-loop-design.md
#: §5.2): an explicit id, else the per-session file the admin console rewrites
#: at the start of every turn (the agent process outlives a turn, so the id
#: cannot travel in its environment).
TRACE_ID_ENV = "ARTMIND_TRACE_ID"
TRACE_CONTEXT_ENV = "ARTMIND_TRACE_CONTEXT"
#: The vault whose admin console opened the trace, set beside ARTMIND_TRACE_ID on a
#: federated sub-agent's calls (webui/subagent_trace.py): a member vault that has no
#: turn for the id records a stub naming it (traces/store.FEDERATED).
TRACE_ORIGIN_ENV = "ARTMIND_TRACE_ORIGIN"


def _trace_id() -> str | None:
    """The query-trace id this process should record under, or None. Never raises."""
    explicit = os.environ.get(TRACE_ID_ENV, "").strip()
    if explicit:
        # "-": a sub-agent tied to no turn (webui/subagent_trace.py); it must
        # not fall back to the context file, which names some other turn.
        return None if explicit == "-" else explicit
    path = os.environ.get(TRACE_CONTEXT_ENV)
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def _trace_origin() -> str | None:
    return os.environ.get(TRACE_ORIGIN_ENV, "").strip() or None


def _base_url(port: "int | str | None" = None) -> str:
    if port is None:
        port = os.environ.get("ARTMIND_SERVE_PORT", str(DEFAULT_PORT))
    return f"http://127.0.0.1:{port}"


def _same_vault(served: str | None, ours: Path | None) -> bool:
    if served is None or ours is None:
        return served is None and ours is None
    try:
        return Path(served).resolve() == ours
    except OSError:
        return False


def _served_vault(base_url: str) -> tuple[bool, str | None]:
    """(an artmind serve that names its vault answers on `base_url`, that vault).

    One that does not name its vault (it predates the field) counts as none."""
    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=HEALTH_TIMEOUT) as resp:
            health = json.loads(resp.read())
    except Exception:
        return False, None
    if not isinstance(health, dict) or health.get("service") != "artmind" or "vault" not in health:
        return False, None
    return True, health["vault"]


def _daemon_alive(base_url: str) -> bool:
    """An artmind serve for this process's vault answers on `base_url`. Silent."""
    up, served = _served_vault(base_url)
    if not up:
        return False
    try:
        return _same_vault(served, resolve_vault())
    except VaultError:
        return False


def _serve_for_this_vault() -> str | None:
    """The base URL of this process's vault's serve, or None to run in-process.

    The environment's port first (the Obsidian plugin's path, and a hand-set port);
    then the vault's own `ARTMIND_SERVE_PORT` from its config.env, whenever the first
    did not answer for this vault. An unresolvable vault (a bad ARTMIND_VAULT) runs
    in-process, where the CLI reports it."""
    try:
        ours = resolve_vault()
    except VaultError:
        return None
    first = _base_url()
    up, served = _served_vault(first)
    if up and _same_vault(served, ours):
        return first
    own = serve_port_from_config(ours) if ours is not None else None
    if own is not None and _base_url(own) != first and _daemon_alive(_base_url(own)):
        return _base_url(own)
    if up:
        fix = (
            f"no serve for it answers on its own port {own}"
            if own is not None and _base_url(own) != first
            else "give each vault its own port: `artmind init` registers it"
        )
        sys.stderr.write(
            f"artmind: the serve on {first} serves {served or 'no vault'}, "
            f"not {ours or 'this directory'}, and {fix}; running in-process.\n"
        )
    return None


def _proxy(base_url: str, args: list[str]) -> int:
    payload = json.dumps(
        {"args": args, "trace_id": _trace_id(), "trace_origin": _trace_origin(),
         "output_budget": os.environ.get("ARTMIND_OUTPUT_BUDGET")}
    ).encode()
    request = urllib.request.Request(
        f"{base_url}/query",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=QUERY_TIMEOUT) as resp:
        body = json.loads(resp.read())
    sys.stdout.write(body["output"])
    if body.get("stderr"):
        sys.stderr.write(body["stderr"])
    return body["exit_code"]


def main() -> None:
    # A port a parent artmind loaded from its own vault's config must not pick
    # the serve for this one (artmind.vault.CONFIG_KEYS_ENV).
    drop_inherited_config()
    args = sys.argv[1:]
    if args and args[0] == "query" and not os.environ.get("ARTMIND_NO_PROXY"):
        base_url = _serve_for_this_vault()
        if base_url is not None:
            try:
                sys.exit(_proxy(base_url, args))
            except Exception:
                pass  # daemon died mid-request; fall through to in-process run

    from artmind.cli import cli

    cli()

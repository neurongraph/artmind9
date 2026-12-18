"""Prefer IPv4 for outbound connections, when a network's IPv6 is broken.

On a network with an IPv6 default route that never answers, every new HTTPS
connection to a dual-stack host (the LLM gateway, huggingface.co) first waits
for the IPv6 connect to time out (about 75 s on macOS) before trying IPv4.
artmind opens a new connection per process, so each ingest step paid it
(spec `docs/superpowers/specs/2026-12-17-image-conversion-study.md`).

`ARTMIND_PREFER_IPV4` (in `config.env` or the environment):
  - unset / `0` / `off`: nothing changes (the default);
  - `1` / `on` / `all`: every host resolves to IPv4 addresses first, IPv6 kept
    as a fallback;
  - a comma-separated list of host names (`gateway.example.com,huggingface.co`):
    only those hosts, and their subdomains.

Applied once per process by `apply()`, which `paths` calls after loading the
config files, so the CLI, the ingest worker, serve and the web UIs all take it.
It reorders what `getaddrinfo` returns and never drops an address, so a host
with only IPv6 still connects. A docling subprocess is not artmind and does
not read it; it gets `HF_HUB_OFFLINE=1` instead once its models are cached
(`docling_models`).
"""

from __future__ import annotations

import os
import socket

_installed = False
_hosts: frozenset[str] | None = None  # None = every host
_original = socket.getaddrinfo


def parse(value: str | None) -> tuple[bool, frozenset[str] | None]:
    """(enabled, hosts) for a setting value; hosts None means every host."""
    v = (value or "").strip()
    if not v or v.lower() in {"0", "off", "false", "no"}:
        return False, None
    if v.lower() in {"1", "on", "true", "yes", "all"}:
        return True, None
    hosts = frozenset(h.strip().lower().rstrip(".") for h in v.split(",") if h.strip())
    return (bool(hosts), hosts or None)


def _matches(host) -> bool:
    if _hosts is None:
        return True
    if not isinstance(host, str):
        return False
    h = host.lower().rstrip(".")
    return any(h == x or h.endswith("." + x) for x in _hosts)


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    infos = _original(host, port, family, type, proto, flags)
    if family not in (0, socket.AF_UNSPEC) or not _matches(host):
        return infos
    v4 = [i for i in infos if i[0] == socket.AF_INET]
    return v4 + [i for i in infos if i[0] != socket.AF_INET] if v4 else infos


def apply(value: str | None = None) -> bool:
    """Install the preference for this process from `value` (default:
    `ARTMIND_PREFER_IPV4` in the environment). Idempotent; True when active."""
    global _installed, _hosts
    enabled, hosts = parse(os.environ.get("ARTMIND_PREFER_IPV4") if value is None else value)
    if not enabled:
        if _installed:
            socket.getaddrinfo = _original
            _installed = False
        return False
    _hosts = hosts
    if not _installed:
        socket.getaddrinfo = _getaddrinfo
        _installed = True
    return True

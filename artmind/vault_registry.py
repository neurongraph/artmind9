"""The machine vault registry: one port allocation per vault on this machine.

Spec: docs/superpowers/specs/2026-12-12-machine-vault-registry-design.md.

`~/.artmind/vaults.yaml` records, per registered vault, a unique name, its path and
`vault_id`, and the ports allocated to its `serve` and `admin-ui`. It is an
**allocation**, never a live directory: nothing here records whether a serve is up
(that is `/health`, asked at call time). Four commands write it -- `init`, `vault new`,
`vault register`, `vault deregister` -- all through `register` / `deregister` below;
`serve`, the UIs, the Obsidian plugin and federation only read it.

Registration also writes the allocated ports into the vault's own `config.env`
(`ARTMIND_SERVE_PORT`, `ARTMIND_ADMIN_UI_PORT`), the one place `serve` and `admin-ui`
already read a port from, so every reader converges on the same number. A port the
user already set there by hand is adopted, never overwritten.

Stdlib + yaml only, and no `paths` import: `setup`, the CLI and tests all import this,
and the registry lives in the machine home whatever `ARTMIND_HOME` says.
"""
from __future__ import annotations

import json
import os
import re
import socket
import tempfile
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import yaml

from artmind.vault import MANIFEST, MARKER, is_vault

#: The three command defaults, never allocated (plan A1): a UI that is not running holds
#: no listener, so without the reservation a vault registered meanwhile could take its port.
SERVE_DEFAULT, CHAT_UI_DEFAULT, ADMIN_UI_DEFAULT = 8377, 8378, 8379
RESERVED_PORTS = frozenset({SERVE_DEFAULT, CHAT_UI_DEFAULT, ADMIN_UI_DEFAULT})

SERVE_PORT_ENV = "ARTMIND_SERVE_PORT"
ADMIN_UI_PORT_ENV = "ARTMIND_ADMIN_UI_PORT"
_PORT_ENV = {"serve": SERVE_PORT_ENV, "admin_ui": ADMIN_UI_PORT_ENV}

HEALTH_TIMEOUT_S = 0.5

_HEADER = (
    "# Machine-local allocation of vault ports. Created by `artmind setup`; written only by\n"
    "# init / vault new / vault register / vault deregister. Never committed.\n"
    "# You may edit `tags` and `federation` (false opts a vault out of federated questions).\n"
)


class RegistryError(ValueError):
    """A registration that cannot be done as asked; the message names the fix."""


def registry_file() -> Path:
    """`~/.artmind/vaults.yaml`. A call-time seam (tests repoint it), and always the
    machine home, like the machine `config.env`, never a vault's `.artmind/`."""
    return Path.home() / ".artmind" / "vaults.yaml"


@dataclass(frozen=True)
class Entry:
    name: str
    vault: Path
    vault_id: str | None
    serve: int
    admin_ui: int
    tags: list[str] = field(default_factory=list)
    federation: bool = True
    registered_at: str | None = None

    def to_yaml(self) -> dict:
        return {
            "name": self.name,
            "vault": str(self.vault),
            "vault_id": self.vault_id,
            "ports": {"serve": self.serve, "admin_ui": self.admin_ui},
            "tags": list(self.tags),
            "federation": self.federation,
            "registered_at": self.registered_at,
        }

    def to_json(self) -> dict:
        return self.to_yaml()


def _entry_from(raw: object) -> Entry | None:
    if not isinstance(raw, dict):
        return None
    ports = raw.get("ports")
    try:
        name = raw["name"]
        vault = Path(str(raw["vault"])).expanduser()
        serve, admin_ui = int(ports["serve"]), int(ports["admin_ui"])
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(name, str) or not name:
        return None
    tags = raw.get("tags") or []
    return Entry(
        name=name, vault=vault,
        vault_id=str(raw["vault_id"]) if raw.get("vault_id") else None,
        serve=serve, admin_ui=admin_ui,
        tags=[str(t) for t in tags] if isinstance(tags, list) else [],
        federation=raw.get("federation") is not False,
        registered_at=str(raw["registered_at"]) if raw.get("registered_at") else None,
    )


def load() -> list[Entry]:
    """Every entry. A missing or unreadable file is an empty registry (spec R9): every
    existing behaviour then holds unchanged. An entry that cannot be read is skipped."""
    try:
        data = yaml.safe_load(registry_file().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get("vaults"), list):
        return []
    return [e for e in (_entry_from(raw) for raw in data["vaults"]) if e is not None]


def _atomic_write(path: Path, text: str) -> None:
    """temp file in the same directory + os.replace, mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(entries: list[Entry]) -> None:
    body = yaml.safe_dump({"vaults": [e.to_yaml() for e in entries]}, sort_keys=False)
    _atomic_write(registry_file(), _HEADER + body)


def ensure_file() -> bool:
    """Create an empty registry when there is none (spec R1); True if it was created.
    Never rewrites or removes an existing file, readable or not."""
    if registry_file().exists():
        return False
    save([])
    return True


# ── ports ────────────────────────────────────────────────────────────────────


def port_in_use(port: int) -> bool:
    """Something listens on 127.0.0.1:`port`. A seam: tests stub it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(HEALTH_TIMEOUT_S)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def probe_health(port: int) -> dict | None:
    """artmind's `/health` on `port`, or None when nothing artmind answers. A seam."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=HEALTH_TIMEOUT_S) as resp:
            health = json.loads(resp.read())
    except Exception:  # noqa: BLE001 - down, refused, not HTTP, not JSON: all "no answer"
        return None
    return health if isinstance(health, dict) and health.get("service") == "artmind" else None


def allocate_port(*, base: int, used: set[int], in_use=None) -> int:
    """The lowest port from `base` upward that is not reserved (plan A1), not held by
    another registry entry, and has no live listener."""
    in_use = in_use or port_in_use
    port = base
    while port in RESERVED_PORTS or port in used or in_use(port):
        port += 1
        if port > 65535:
            raise RegistryError("no free port above the defaults")
    return port


_CONFIG_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def _parse_value(raw: str) -> str:
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quote = raw[0]
        end = raw.find(quote, 1)
        return raw[1:end] if end > 0 else raw[1:]
    return raw.split("#", 1)[0].strip()


def config_port(vault_dir: Path, key: str) -> int | None:
    """`key` from the vault's `.artmind/config.env` as a port, or None when absent or
    not a port. Quotes and trailing comments are tolerated."""
    try:
        lines = (Path(vault_dir) / MARKER / "config.env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        match = _CONFIG_LINE.match(line)
        if match and match.group(1) == key:
            try:
                port = int(_parse_value(match.group(2)))
            except ValueError:
                return None
            return port if 0 < port <= 65535 else None
    return None


def _write_config_ports(vault_dir: Path, values: dict[str, int]) -> None:
    """Set each `KEY=port` in the vault's config.env: a key already present has its line
    replaced in place, a new key is appended; every other line is kept byte for byte.
    The file stays 0600 (`_atomic_write`): config.env holds the Neo4j password."""
    path = Path(vault_dir) / MARKER / "config.env"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    pending = dict(values)
    for i, line in enumerate(lines):
        match = _CONFIG_LINE.match(line)
        if match and match.group(1) in pending:
            lines[i] = f"{match.group(1)}={pending.pop(match.group(1))}\n"
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines += [f"{key}={port}\n" for key, port in pending.items()]
    _atomic_write(path, "".join(lines))


# ── register / deregister ────────────────────────────────────────────────────


@dataclass
class Plan:
    """What `register` / `deregister` did, or with `dry_run` would do."""

    entry: Entry
    action: str                      # registered | unchanged | updated | moved | deregistered
    config_lines: list[str] = field(default_factory=list)
    adopted: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


def _resolve(vault_dir: Path) -> Path:
    return Path(vault_dir).expanduser().resolve()


def _read_vault_id(root: Path) -> str | None:
    try:
        data = yaml.safe_load((root / MARKER / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if isinstance(data, dict) and data.get("vault_id") not in (None, ""):
        return str(data["vault_id"])
    return None


def find(vault_dir: Path, entries: list[Entry] | None = None) -> Entry | None:
    """The entry for `vault_dir`, by path."""
    root = _resolve(vault_dir)
    for entry in load() if entries is None else entries:
        if _resolve(entry.vault) == root:
            return entry
    return None


def _suggest_name(name: str, taken: set[str]) -> str:
    n = 2
    while f"{name}-{n}" in taken:
        n += 1
    return f"{name}-{n}"


def _check_port(port: int, others: list[Entry], *, what: str) -> None:
    for other in others:
        if port in (other.serve, other.admin_ui):
            raise RegistryError(
                f"{what} {port} is already allocated to '{other.name}' ({other.vault}); "
                f"pick another with `artmind vault register --port N`"
            )


def register(vault_dir: Path, *, name: str | None = None, port: int | None = None,
             dry_run: bool = False) -> Plan:
    """Register `vault_dir` (spec §4), or bring its entry up to date.

    The same vault -- matched by path, else by `vault_id` after a directory move -- keeps
    its entry, its ports and the user's `tags` / `federation`. Ports: an explicit `port`
    for serve; else one already set in the vault's config.env (adopted); else the existing
    entry's; else the lowest free one. The config.env lines are written only for a port
    that was allocated or chosen here, never over a hand-set value."""
    root = _resolve(vault_dir)
    if not is_vault(root):
        raise RegistryError(
            f"{root} is not an artmind vault ({root / MARKER / MANIFEST} not found). "
            f"Run `artmind init` inside it first."
        )
    entries = load()
    vault_id = _read_vault_id(root)
    existing = find(root, entries)
    moved = False
    if existing is None and vault_id:
        existing = next((e for e in entries if e.vault_id == vault_id), None)
        moved = existing is not None
    others = [e for e in entries if e is not existing]

    chosen_name = name or (existing.name if existing else root.name)
    taken = {e.name for e in others}
    if chosen_name in taken:
        raise RegistryError(
            f"'{chosen_name}' is already registered (for {next(e.vault for e in others if e.name == chosen_name)}); "
            f"choose another: `artmind vault register --name {_suggest_name(chosen_name, taken | {chosen_name})}`"
        )

    used = {p for e in others for p in (e.serve, e.admin_ui)}
    ports: dict[str, int] = {}
    adopted: set[str] = set()
    write: dict[str, int] = {}
    for key, base in (("serve", SERVE_DEFAULT), ("admin_ui", ADMIN_UI_DEFAULT)):
        env_key = _PORT_ENV[key]
        hand_set = config_port(root, env_key)
        if key == "serve" and port is not None:
            if port in RESERVED_PORTS:
                raise RegistryError(f"port {port} is reserved for a command default (8377-8379); choose another")
            _check_port(port, others, what="port")
            if port not in (hand_set, existing.serve if existing else None) and port_in_use(port):
                raise RegistryError(f"port {port} is in use by another process; choose another")
            value = port
            if hand_set != port:
                write[env_key] = port
        elif hand_set is not None:
            _check_port(hand_set, others, what=f"{env_key}={hand_set} in config.env:")
            value = hand_set
            adopted.add(key)
        elif existing is not None and getattr(existing, key) not in used:
            value = getattr(existing, key)
            write[env_key] = value
        else:
            value = allocate_port(base=base, used=used | set(ports.values()))
            write[env_key] = value
        ports[key] = value
        used.add(value)

    entry = Entry(
        name=chosen_name, vault=root, vault_id=vault_id or (existing.vault_id if existing else None),
        serve=ports["serve"], admin_ui=ports["admin_ui"],
        tags=list(existing.tags) if existing else [],
        federation=existing.federation if existing else True,
        registered_at=(existing.registered_at if existing and existing.registered_at
                       else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
    )
    if existing is None:
        action = "registered"
    elif moved:
        action = "moved"
    elif replace(existing, vault=root) == entry and not write:
        action = "unchanged"
    else:
        action = "updated"
    plan = Plan(entry=entry, action=action, adopted=adopted,
                config_lines=[f"{k}={v}" for k, v in write.items()])
    if dry_run or action == "unchanged":
        return plan
    save([*others, entry] if existing is None else [entry if e is existing else e for e in entries])
    if write:
        _write_config_ports(root, write)
    return plan


def deregister(vault_dir: Path, *, dry_run: bool = False) -> Plan:
    """Remove the entry for `vault_dir` (spec §6). The vault itself is untouched:
    deregistering is forgetting, not deleting. Warns, never fails, when a serve still
    answers on the entry's port. Works for a vault directory that no longer exists."""
    entries = load()
    entry = find(vault_dir, entries)
    if entry is None:
        raise RegistryError(f"{_resolve(vault_dir)} is not in the machine registry ({registry_file()})")
    warnings = []
    if probe_health(entry.serve) is not None:
        warnings.append(
            f"a serve still answers on {entry.serve} for '{entry.name}'; stop it, or its port may "
            f"be allocated to another vault"
        )
    if not dry_run:
        save([e for e in entries if e is not entry])
    return Plan(entry=entry, action="deregistered", warnings=warnings)

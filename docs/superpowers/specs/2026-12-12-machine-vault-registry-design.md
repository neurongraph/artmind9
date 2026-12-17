# The machine vault registry: one port allocation per machine

Date: 2026-12-12. Status: **implemented 2026-12-13** (plan `docs/superpowers/plans/2026-12-12-machine-vault-registry.md`).

Answers the user's central-registry ask (2026-12-12): `artmind` install creates a machine-wide
registry file; a vault registers itself — and its serve and admin-ui ports — when it is
initialized, with de-duplication; a deregister command removes it. User decisions: federation
is **default-in with opt-out**; existing vaults adopt by **re-running `artmind init`**; and
**`serve` is a reader, never a writer** (the write-back idea was withdrawn in review, §10).
Consumed by `2026-12-12-federated-vault-query-design.md` — rewritten 2026-12-12 around agent
orchestration (sub-agents `cd` into member vaults), which resolves members through this
registry and adds the `_entry` port amendment (§5, §9). Review against the code
2026-12-13: user decision — the plugin's own port setting is **removed**, the registry is the
one source (§5); the example and the contract-test gap corrected (§3, §8).

## 0. In one paragraph

Today every vault shares the same default serve port (8377), which is why `_entry` needs its
vault-mismatch dance, and the Obsidian plugin auto-picks a free port per open vault that can
change between sessions. The fix is one machine-local file, `~/.artmind/vaults.yaml`, created
by `setup` at install: an **allocation**, not a live directory. When a vault is initialized
(`artmind init`, `artmind vault new`, or `artmind vault register` for adoption or correction),
it is registered under a unique name with a serve port and an admin-ui port, allocated free by
checking both the registry and live listeners, and the serve port is also written into the
vault's own `config.env` — so every reader converges on one number through the fallback chain
`serve` already has. Exactly four commands write the file, all explicit and dry-runnable;
`serve`, the UIs, the plugin and federation are readers. Liveness is never stored: it is
answered by `/health` at call time, the same discover-live-never-cache-a-lie rule the
federation design uses. A vault that predates the registry simply runs `artmind init` again to
join; a vault that should not be federated opts out with `federation: false`.

## 1. Facts this design rests on (checked 2026-12-12)

| Fact | Where checked |
|---|---|
| `serve` binds `--host 127.0.0.1` by default; `--port` falls back to `ARTMIND_SERVE_PORT`, then `DEFAULT_PORT = 8377` — the same 8377 for every vault unless configured by hand | `artmind/cli.py:552-567`; `artmind/_entry.py:25` |
| The `_entry` proxy refuses another vault's serve on that shared port with the note "Give each vault its own ARTMIND_SERVE_PORT" — the manual configuration this registry automates | `artmind/_entry.py:59-92` |
| The Obsidian plugin runs one serve per open vault on an auto-picked free port, passed as `ARTMIND_SERVE_PORT`; it reuses a serve only when `/health` names its vault and stops only the pid it started | `obsidian/artmind-obsidian/src/serve.ts`, `serveDeps.ts`, `settingsTab.ts:93` |
| `config.env` is seeded only when absent, and machine config (`~/.artmind/config.env`) is read even inside a vault; config never overrides real environment variables | `artmind/setup.py`; `paths.py:104-133` |
| `vault_id` is minted once, idempotently, into each vault's `vault.yaml` | `artmind/manifest.py:245-269` |
| `ARTMIND_VAULTS_DIR` (`~/artmind_vaults`) is where `artmind vault new` places vaults; `vault new --join` reconstructs a vault on a second machine | `paths.py:162-170`; `docs/CAPABILITIES.md` |
| The chat and admin UIs each have their own shared default port today | `artmind/webui/app.py:509-539` |

Consequence: the registry only has to make explicit what is today configured by hand or by
luck. Nothing about `serve`, `_entry` or the plugin's reuse logic needs to change beyond where
the port number comes from.

## 2. Requirements

| # | Requirement |
|---|---|
| R1 | `setup` creates `~/.artmind/vaults.yaml` when absent (mode 0600); it never overwrites or removes entries |
| R2 | Exactly four writers, all explicit and dry-runnable: `vault register` / `vault deregister` are tier-1; `init` and `vault new` carry a **whole-command** `--dryRun` (decision 2026-12-12: the plan/listing is printed, nothing is written; they stay outside `WRITE_COMMANDS`, their plan text playing the effect-block role) |
| R3 | Port allocation de-duplicates against the registry **and** live listeners, and reserves the three command defaults unconditionally (serve 8377, chat-ui 8378, admin-ui 8379 — decision 2026-12-12); a port already set explicitly in the vault's `config.env` is adopted (dedup-checked), never overwritten |
| R4 | `serve`, `admin-ui`, `chat-ui`, the plugin and federation are **readers**; the registry reaches `serve` through the vault's `config.env`, the one source the command already reads |
| R5 | The registry stores allocation, never liveness; liveness comes from `/health` at call time |
| R6 | `serve` inside an unregistered vault warns once and proceeds exactly as today — never fails, never self-registers |
| R7 | A startup conflict on the allocated port fails loudly, naming the entry and the fix (`artmind vault register --port N`); it never silently migrates |
| R8 | Duplicate names are refused with a rename suggestion; `vault_id` identifies a vault across directory renames |
| R9 | A missing or corrupt registry is an **empty** registry: every existing behaviour is unchanged (honest absence) |
| R10 | Federation is default-in: entries carry `federation: true` unless opted out; a scratch vault sets `federation: false` (a `scratch` tag reads the same way to the skill) |
| R11 | CLI conventions hold: envelope, camelCase, exit codes, `--dryRun` on both write commands |

## 3. The registry file

`~/.artmind/vaults.yaml` — machine home always (the same place machine `config.env` lives,
read regardless of `ARTMIND_HOME`), never committed, never synced, no secrets, atomic writes
(temp + `os.replace`).

```yaml
# Machine-local allocation of vault ports. Created by `artmind setup`; written only by
# init / vault new / vault register / vault deregister. Never committed.
vaults:
  - name: personal              # default: the vault dir's stem; unique
    vault: ~/artmind_vaults/personal
    vault_id: 3f9c2e1a-…        # from the vault's own vault.yaml; survives dir renames
    ports:
      serve: 8380               # allocated at registration (R3); 8377-8379 are reserved
      admin_ui: 8381
    tags: [personal]
    federation: true            # default (R10); scratch vaults set false
    registered_at: 2026-12-12T10:04:00Z
```

| Line item | Written by | Notes |
|---|---|---|
| `name` | registration (dir stem) | The handle in `vault list` rows and the skill's per-vault sub-agent prompts. Duplicate stems are refused, suggesting a rename |
| `vault`, `vault_id` | registration | Path for startup hints and `/health` verification; the id survives a directory rename and lets `vault register` recognize the same vault under a new path |
| `ports.serve` | registration; corrected only by `vault register --port` | The allocation. Also written into the vault's `config.env` as `ARTMIND_SERVE_PORT` at registration (R3 adopt-or-allocate) |
| `ports.admin_ui` | registration | Same treatment for `admin-ui`'s port. Pinned 2026-12-12: `admin-ui` takes **no** env var today (`cli.py:609-611`, `--port` default 8379), so this design adds `ARTMIND_ADMIN_UI_PORT` — written into the vault's `config.env` at registration, read by the command's `--port` default |
| `tags` | you, editable | `[personal]`, `[work]`, `[scratch]` — labels the skill reads in `vault list` (skip `scratch`; prefer `work` vaults for work questions). Advisory in the orchestration design |
| `federation` | registration (default true), you | The opt-out bit (R10) — **the** documented way (decision 2026-12-12); a `scratch` tag is an alias the skill treats identically |
| `registered_at` | registration | Diagnostics for `vault list` |

Deliberately absent: hosts (loopback is implied), credentials, Neo4j URIs, domain or corpus
facts (discovered live), pids, and any liveness or `last_seen` field (R5 — every one of these
is either secret, stale by nature, or already answered better at call time).

## 4. Registration

`register(vault_dir, *, name=None, port=None, dry_run)` — one function, three callers
(`init` re-run, `vault new`, `vault register`):

1. Resolve the vault (must contain `.artmind/vault.yaml`); read or mint nothing — `vault_id`
   is *read* if present (the manifest mints it elsewhere).
2. Name: given, else the dir stem; unique across the registry (R8).
3. Serve port: `port` if given; else an existing explicit `ARTMIND_SERVE_PORT` in the vault's
   `config.env` (adopted, R3); else the lowest free port from the command's current default
   upward, skipping ports held by other registry entries, ports with a live listener, and
   the three command defaults (8377 serve, 8378 chat-ui, 8379 admin-ui — reserved
   unconditionally, decision 2026-12-12: the UIs hold no listener while down, so without
   the reservation a vault registered in that window could take their default; first
   allocation lands on 8380+). Same rule for the admin-ui port from its default upward.
4. Write the entry; write `ARTMIND_SERVE_PORT` into the vault's `config.env` only when
   adopting or allocating (never overwrite a hand-set value — it was the source of truth in
   step 3).
5. `--dryRun` (tier 1): the planned entry and the `config.env` line, `effect` with a
   `vault_registry` change, no writes.

`vault new --join` on a second machine registers with a fresh allocation — the registry is
per-machine by design, which is exactly why it is never committed.

## 5. The readers

| Reader | How |
|---|---|
| `serve` / `admin-ui` / `chat-ui` | Unchanged fallback chain (`--port` → their env var → default); the registry reaches them through the vault's `config.env`. The command never opens `vaults.yaml` |
| The Obsidian plugin | At activation, `artmind vault ports --vault <dir> --compact` gives the open vault's allocated serve port (decision 2026-12-12: one number, no list to parse in TypeScript); it starts `artmind serve` bare and health-checks on that port. **Its per-vault port setting is removed** (decision 2026-12-13): the registry wins, and a port is changed with `artmind vault register --port N`, which moves the registry entry and `config.env` together, so the plugin, a terminal in the vault and a federated member query all see the same number. A vault with no entry (`vault ports` exits 1) gets a notice naming `artmind init`, and serve is not started. Its stop-only-own-pid logic is untouched. Net change: the auto-pick logic and the port setting are deleted (amends the plugin spec 2026-09-30; `settings.ts` / `settingsTab.ts`) |
| `federation` | Reads the registry through `vault list --compact` (federation orchestration spec §3): the enlisted entries, their names and paths. The skill's sub-agents `cd` into the vaults; nothing derives a URL from the port |
| `_entry` | **Amended 2026-12-12, widened 2026-12-13** (federation orchestration spec §6): whenever the environment gives no port whose serve names the resolved vault, the proxy reads that vault's `config.env` `ARTMIND_SERVE_PORT` (stdlib parse; `_entry` stays stdlib-only) and proxies there when its `/health` names that vault. Precedence: `ARTMIND_NO_PROXY` → an env port whose serve matches the resolved vault → the vault's own allocation → in-process. An exported *foreign* port (the plugin's master port, the CLAUDE.md §5 shadowing pattern) now routes to the right serve instead of running cold; the vault guard remains the net. A port loaded from another vault's `config.env` never reaches the process (`ARTMIND_CONFIG_KEYS`, commit `7aac6b94`) |

## 6. Deregister and missing vaults

`artmind vault deregister [--vault DIR] [--dryRun]` removes the entry; it warns (never fails)
when a live serve still answers on the entry's port, and the vault itself is untouched —
deregistering is forgetting, not deleting. `vault list` warns about entries whose vault dir no
longer exists and does **not** remove them (a mounted-later cloud vault must not be erased by
a bad probe); `vault deregister` is the deliberate act.

## 7. Unregistered vaults and port conflicts

- `serve` inside a vault with no registry entry prints one warning — "this vault is not in
  the machine registry; run `artmind init` to register it" — and proceeds exactly as today
  (R6). It never writes the registry.
- `serve` finding its port already bound fails loudly (R7): names the vault's registry entry,
  the port, and what `/health` says is on it when that answers; the fix line is
  `artmind vault register --port N --vault <dir>`.

## 8. CLI surface

`artmind vault list [--compact]` (read-only: the registry plus live `/health` per entry —
one stdlib `urllib` GET per entry, 0.5 s timeout, sequential, decision 2026-12-12; a down
vault is shown `down`, never hidden),
`artmind vault ports --vault DIR [--compact]` (read-only: one number — the plugin's read
path), `artmind vault register [--vault DIR] [--name N] [--port N] [--dryRun]`,
`artmind vault deregister [--vault DIR] [--dryRun]`. `init` and `vault new` call the same
`register` function. `chat-ui` gets no allocated port (decision 2026-12-12): it typically
runs once per machine and keeps its shared default; the registry records `serve` and
`admin_ui` only. `vault list` rows carry `name`, `vault`, `ports`, `tags`, `federation`,
plus `local: true` on the caller's vault (federation plan A2, accepted 2026-12-12 — the
skill's step 0 reads exactly this and skips spawning for the local vault). Conventions:
both writers are tier-1 (`WRITE_COMMANDS`); `init` and `vault new` gain a whole-command
`--dryRun` but stay out of `WRITE_COMMANDS` (R2), so `test/test_cli_conventions.py` must be
told why — a `_READ_ONLY`-style entry with the reason, or a check that accepts a plan-text
dry run — or its walk flags them (checked 2026-12-13); one new
`EFFECT_KINDS` entry (`vault_registry`), envelope via `_echo_json`, group routed in
`COMMAND_GROUPS` under "Setup & tools" beside `vault`.

## 9. What changes where

| Change | Files | Size |
|---|---|---|
| `artmind/vault_registry.py`: load/save (atomic), validate, allocate, register, deregister; `REGISTRY_FILE` call-time seam for tests | new module | medium |
| `setup` ensures the file; `init` / `vault new` call `register`; `serve` warning + conflict message | `artmind/setup.py`, `artmind/cli.py` | medium |
| `vault list/ports/register/deregister` commands | `artmind/cli.py`, `artmind/cli_conventions.py` | small |
| `_entry` port fallback on guard mismatch (federation spec §6) | `artmind/_entry.py` + a stdlib config.env reader | small |
| Plugin reads `vault ports --vault DIR --compact` instead of auto-picking; port setting removed | `obsidian/artmind-obsidian/src/serve.ts`, `serveDeps.ts`, `settings.ts`, `settingsTab.ts` | small |
| Contract-test entry for `init` / `vault new` dry runs outside `WRITE_COMMANDS` | `test/test_cli_conventions.py` | small |
| Tests: allocation dedup (registry + live), adopt-not-overwrite, duplicate names, corrupt file → empty, deregister warning, serve warning/conflict texts, dry runs | `test/test_vault_registry*.py` | medium |

Live check: register two scratch vaults, confirm distinct ports in both `vaults.yaml` and each
`config.env`; start both serves bare (no `--port`) and confirm each answers on its allocated
port; deregister one and confirm the other is unaffected.

## 10. Rejected alternatives

| Alternative | Why not |
|---|---|
| `serve` writes its port back at startup | Withdrawn in review 2026-12-12. A temporary override (`--port`, exported env) would poison the stable allocation, and when the temporary serve dies the registry points at a dead port. Overrides stay ephemeral; the `_entry` guard (with its §5 fallback) and `vault list`'s live health probe surface the mismatch loudly |
| The registry as a live directory (pids, `last_seen`, self-healing entries) | Liveness is `/health` at call time (R5); a cached liveness field is a lie the moment it matters. Fewer writers, fewer races |
| `serve` self-registers an unregistered vault | A query daemon becoming a surprise registrar; registration is an explicit act, and `serve`'s one-line warning is the honest nudge |
| Auto-prune entries whose dir is missing | A cloud-synced vault that is momentarily unmounted would be erased by a probe; `vault list` warns, `deregister` deletes |
| A committed registry (travelling with a vault repo) | Ports are machine-local facts; a second machine would inherit wrong ports. `vault new --join` re-registers instead |
| Reserve port ranges per vault type | One free-list per command default is enough; ranges add rules without adding safety |
| Fighting an exported `ARTMIND_SERVE_PORT` | Config never overrides real env (an existing, documented rule); the `_entry` vault guard is the net, unchanged |

## 11. Open for the spec

Settled in review 2026-12-12 and folded into the body: the plugin reads
`artmind vault ports --vault DIR --compact` (§5, §8, §9); `chat-ui` gets no allocation (§8);
`federation: false` is the documented opt-out, `scratch` an alias (§3); `vault list` rows
carry `federation` and mark the local vault (§8, federation plan A2); `admin-ui`'s env var
is `ARTMIND_ADMIN_UI_PORT`, new in this design — the command takes none today (§3). Still
open:

1. Concurrent registration from two shells: atomic write + last-writer-wins is acceptable for
   a single-user machine (all four writers are interactive); revisit only if a test needs it.

# The machine vault registry — implementation plan

Date: 2026-12-12. Spec: `docs/superpowers/specs/2026-12-12-machine-vault-registry-design.md`
(decision-complete as of the same day's review). Status: **draft plan; §0 amendments
A1–A3 accepted 2026-12-12** (A2 in the reviewed form: a whole-command `--dryRun` on both
scaffolders).

Test command: `uv run --group dev pytest test/ -q -p no:cacheprovider` (full suite), or the
named files while iterating. No test touches a real serve or a real second vault: the
`/health` probe is stubbed, allocation's live-listener check is stubbed, and every registry
operation runs against a `tmp_path` file through the `REGISTRY_FILE` seam. The plugin task
runs `just obsidian-plugin-test` (vitest, synthetic fixtures only).

Sibling plans that depend on this one: `2026-12-12-federated-vault-query.md` (T2's step 0
calls `vault list`; T4's live check needs two registered scratch vaults) and
`2026-12-12-index-lite.md` (A8's cross-vault refusal reads the registry). The `_entry` port
fallback is **federation plan T1**, not a task here — but this plan's registration step is
what writes the `ARTMIND_SERVE_PORT` the fallback reads, so T4 below lands before
federation's live check.

---

## 0. Spec amendments I propose (need your yes before the tasks that depend on them)

Found while reading the code. The plan below assumes **A1–A3 are accepted**; each says what
changes if you reject it.

**A1. Port allocation skips the three command defaults, always.** The spec (§4, step 3)
allocates "the lowest free port from the command's current default upward, skipping ports
held by other registry entries and ports with a live listener". That misses a class of
collision: `chat-ui` (default 8378) and `admin-ui` (8379) hold no listener while they are
not running, so a vault registered while they are down can be allocated their default
(`app.py:42-43`; `serve`'s own 8377 is the allocation base). Proposal: allocation skips
**8377, 8378 and 8379 unconditionally** — one tuple of reserved defaults beside the
registry-and-listener checks, so a UI started later on its default never collides with an
allocation. First allocation therefore lands on 8380+. If rejected: accept the collision
(fails loudly today, R7) and document "start the UIs before registering".

**A2. `init` and `vault new` gain a whole-command `--dryRun`.** The no-flag proposal
(registration dry-runnable through `vault register --dryRun` only) was **rejected in
review 2026-12-12**. Decision: both scaffolders carry `--dryRun` covering their whole
effect — `vault new --dryRun` builds and describes its plan (the machinery already exists
pre-confirm, `cli.py:7427-7456`) and exits before the `Proceed?` confirm and any
preflight mutation; `init --dryRun` lists every file, symlink and plugin copy it would
write plus the registration, and writes nothing. Both stay outside `WRITE_COMMANDS`: no
tier-1 effect block — `vault new`'s plan description and `init`'s listing play that role —
so the convention tests are untouched. `vault register --dryRun` (T3) remains the tier-1,
effect-block form of the registry write itself.

**A3. The `/health` probe in `vault list` is stdlib and sequential.** One `urllib` GET per
entry with a 0.5 s connect+read timeout, in registry order — no `requests` dependency, no
threads. With a handful of vaults the worst case (all down) is a few seconds once per
conversation (federation spec §4.1), and a down vault is *shown* as down rather than hidden
by a timeout swallow. If rejected: parallel probes with `ThreadPoolExecutor` — faster on
many-vault machines, more machinery for a list that is short by design.

**Smaller points (I'll do these unless you say otherwise):**

- The registry file's location is machine home **always** — the same place machine
  `config.env` lives, read regardless of `ARTMIND_HOME` (spec §3; verified `paths.py:104-133`
  reads machine config.env inside a vault). T1 pins the existing seam's name rather than
  inventing a second `~/.artmind` resolver.
- `vault list` and `vault ports` work from any cwd, including outside every vault — the
  registry is machine-scoped, so unlike most commands they do not resolve a vault first
  (`vault list` marks no row `local: true` when the caller is outside a vault).
- `serve`'s conflict message (R7) names what `/health` says when it answers, and "an
  unknown process" when it does not — a bound port is not proof it is artmind
  (the web UIs already make this distinction in their own health checks).
- `vault ports --vault DIR` for an unregistered vault is a `ClickException` naming the fix
  (`artmind init`), exit 1 — honest absence, not a zero.

---

## Task order and dependencies

```
T1 vault_registry module ─► T2 read commands (list, ports) ─► T4 writers wired (setup, init, vault new, serve, admin-ui)
                        └─► T3 write commands (register, deregister) ─┘
T5 plugin reads vault ports                        (after T2; independent of T3/T4)
T6 docs, CLAUDE.md, full suite, live check         (last)
```

---

### T1. `artmind/vault_registry.py` — the module

**Files:** new `artmind/vault_registry.py`; new `test/test_vault_registry.py`.

- `REGISTRY_FILE` is a call-time seam (a function returning the path, like
  `kg_views/store.recipes_dir()`), so conftest's redirects reach it; the default resolves
  machine home through the existing seam T1 pins from `paths.py`.
- `load()` — missing or corrupt file → empty registry (R9), never raises; `save()` — atomic
  (temp + `os.replace`), mode 0600 on create.
- `allocate_port(used_registry, used_live, reserved, base)` — the lowest port from `base`
  upward skipping registry entries, live listeners and the reserved defaults (A1).
- `register(vault_dir, *, name=None, port=None, dry_run)` per spec §4: resolve the vault
  (must contain `.artmind/vault.yaml`), read `vault_id` (mint nothing), name uniqueness
  (R8, rename suggestion), adopt-or-allocate (R3: an explicit `ARTMIND_SERVE_PORT` in the
  vault's `config.env` is adopted after a dedup check, never overwritten), write the entry,
  write `ARTMIND_SERVE_PORT` / `ARTMIND_ADMIN_UI_PORT` into the vault's `config.env` only
  when adopting or allocating, return the planned entry + effect data for the dry run.
- `deregister(vault_dir)` per spec §6: remove the entry; warn (never fail) when a live
  serve answers on the entry's port.
- Stdlib + `yaml` only. No import of `artmind.cli`, `paths`-at-module-import, or anything
  heavy: `setup` and the CLI both import it.

**Failing tests first:** corrupt file → empty; save is atomic (no `.tmp` survivor, mode
0600); allocate skips registry entries, live listeners (stubbed) and the reserved defaults
(A1); adopt-not-overwrite (a hand-set `ARTMIND_SERVE_PORT` survives verbatim); duplicate
name refused with a suggestion; `vault_id` recognized across a dir rename (same id, new
path → the entry is corrected, not duplicated); dry run writes nothing.

**Verify:** `uv run --group dev pytest test/test_vault_registry.py -q -p no:cacheprovider`

---

### T2. Read commands: `vault list`, `vault ports`

**Files:** `artmind/cli.py` (the existing `vault` group, `cli.py:7390`); new
`test/test_vault_registry_cli.py`.

- `vault list [--compact]`: rows carry `name`, `vault`, `ports`, `tags`, `federation`,
  plus `local: true` on the caller's vault (spec §8); each row gains a live `health`
  field from the probe (A3: stdlib, sequential, 0.5 s timeout; `down`, `up` or
  `unknown-dir`); entries whose vault dir is missing are flagged, never removed (spec §6).
  Envelope via `_echo_json`; `warnings` carries the missing-dir notes.
- `vault ports --vault DIR [--compact]`: `{"vault": …, "ports": {"serve": N,
  "admin_ui": N}}`; unregistered vault → `ClickException` naming `artmind init` (exit 1).
- Neither command resolves a vault from cwd first (smaller point); the group is already
  routed in `COMMAND_GROUPS` (`cli.py:384`), so `test_cli_guide.py` needs only the new
  commands to appear — no routing change.

**Failing tests first:** `list` marks the caller's vault `local: true` and no other;
probe results surface per row (stubbed: up / down / unknown-dir); missing dir warns without
removing; `ports` returns both numbers; `ports` on an unregistered vault exits 1 with the
fix line; envelope shape (`command`, `warnings`, `next` first) on both.

**Verify:** `uv run --group dev pytest test/test_vault_registry_cli.py test/test_cli_conventions.py test/test_cli_guide.py -q -p no:cacheprovider`

---

### T3. Write commands: `vault register`, `vault deregister`

**Files:** `artmind/cli.py`; `artmind/cli_conventions.py` (`WRITE_COMMANDS`:
`"vault register": 1`, `"vault deregister": 1`; `EFFECT_KINDS` += `vault_registry`); new
`test/test_dry_run_vault_register.py`, `test/test_dry_run_vault_deregister.py` (the
`test/_dry_run.py` helpers).

- Both thin wrappers over T1's functions. Tier-1 dry runs: the planned entry / removal,
  the `config.env` lines, `effect` with `changes[{kind: vault_registry, …}]`,
  `records`, `reversible` (register: yes — deregister; deregister: yes — re-register),
  no LLM (`llm: {calls: 0}`).
- The real runs carry the same `effect`, computed from the plan before the work starts.

**Failing tests first:** the two dry-run tests assert no file writes (registry, config.env)
and the full effect block; the convention tests run red until both commands are listed;
real runs round-trip through a `tmp_path` registry.

**Verify:** `uv run --group dev pytest test/test_dry_run_vault_register.py test/test_dry_run_vault_deregister.py test/test_cli_conventions.py -q -p no:cacheprovider`

---

### T4. The other writers wired: `setup`, `init`, `vault new`, `serve`, `admin-ui`

**Files:** `artmind/setup.py`; `artmind/cli.py` (`init`, `vault new`, `serve`,
`admin-ui`); `artmind/vault_new.py` (plan description); tests beside each command's
existing file.

- `setup` ensures the registry file exists (mode 0600) and never touches entries (R1) —
  one call after the machine config.env seeding.
- `init` re-run calls `register()` after scaffolding, and gains a **whole-command
  `--dryRun`** (A2): the listing of files, symlinks and plugin copies it would write plus
  the registration (name, ports, `config.env` lines), nothing written. Adoption of an
  existing vault is exactly this path. `init`'s refusal inside the source checkout is
  unchanged.
- `vault new` calls `register()` in its post-`Proceed?` sequence, `describe(plan)` names
  the registration it will perform (name, port) beside the other steps, and
  `vault new --dryRun` builds and describes the plan then exits — before the confirm and
  any preflight mutation (A2).
- `serve`: the unregistered-vault warning (R6, once, stderr `artmind:` note + JSON
  `warnings`) and the loud port-conflict failure (R7, naming the entry and the fix
  `artmind vault register --port N --vault <dir>`; "an unknown process" when `/health`
  does not answer).
- `admin-ui` reads `ARTMIND_ADMIN_UI_PORT` as its `--port` default (new env var, spec §3;
  `cli.py:609-611` takes none today) — machine config.env or the vault's own, same
  precedence rules as every env read.

**Failing tests first:** `setup` on a fresh machine home creates the file, on an existing
one changes nothing; `init --dryRun` in a tmp vault lists the scaffolding and the
registration and writes nothing (registry, config.env, no files); `init` for real registers
with adopted-or-allocated ports and writes both config.env lines; `vault new --dryRun`
describes the plan (including the registration line) and creates nothing; `vault new`'s
described plan names the registration (existing `vault_new` tests extended); `serve`'s two
messages fire in exactly their cases (conflict test stubs the listener); `admin-ui --help`
shows the env var in its default.

**Verify:** `uv run --group dev pytest test/test_setup.py test/test_init.py test/test_vault_new.py test/test_serve*.py -q -p no:cacheprovider` (file names pinned to what exists at implementation)

---

### T5. The plugin reads `vault ports`

**Files:** `obsidian/artmind-obsidian/src/serve.ts`, `serveDeps.ts`, their vitest files;
`artmind/obsidian_plugin/` build refreshed by `just obsidian-plugin-build`.

- At activation: run `artmind vault ports --vault <open vault> --compact`, parse the one
  object, start `artmind serve` bare, health-check on `ports.serve`.
- The auto-pick logic **and the per-vault port setting** are deleted (decision 2026-12-13:
  the registry wins; a port changes with `artmind vault register --port N`), from
  `settings.ts` and `settingsTab.ts` too; a saved setting from an older version is ignored;
  stop-only-own-pid logic is untouched (spec §5).
- An unregistered vault (exit 1, fix line) surfaces as the plugin's existing
  "serve unavailable" state with the fix text shown — not a silent fallback to a default
  port.

**Failing tests first:** vitest cases for: registered vault → serve started on the
allocated port; unregistered vault → the fix line surfaces; a stale saved port setting is
ignored (the registry's port is used); stop still only kills the pid it started.

**Verify:** `just obsidian-plugin-test`

---

**Also in T4:** `init` and `vault new` gain `--dryRun` but stay out of `WRITE_COMMANDS`; give
`test/test_cli_conventions.py` the reason (a `_READ_ONLY`-style entry) so its walk does not
flag them (checked 2026-12-13).

### T6. Docs, CLAUDE.md, full suite, live check

**Files:** `CLAUDE.md` (one row in the repo-layout table for `artmind/vault_registry.py`;
the "Testing implications" §2 skill-delivery table is untouched — the registry is not a
skill path); `docs/CAPABILITIES.md` and `docs/INSTALL.md` (the registry file, its four
writers, the `ARTMIND_ADMIN_UI_PORT` env var); the federation plan's prerequisite note
updated to point here.

- Full suite green.
- **Live check on this machine** (the spec §9 one, expanded): register two scratch vaults,
  confirm distinct ports in `vaults.yaml` and each `config.env`; start both serves bare
  (no `--port`) and confirm each answers on its allocated port; `vault list` shows both
  `up` and marks the cwd's vault `local: true`; stop one serve and confirm `vault list`
  shows it `down` while the entry stays; deregister one and confirm the other is
  unaffected; from vault A's shell with the plugin's exported port for vault B in the
  environment, `cd` into B and confirm a query proxies to B's serve (federation spec §6 —
  this check doubles as federation T1's live verification once that code lands).

---

## Risks

1. **Concurrent registration from two shells** — accepted in the spec (§11: atomic write +
   last-writer-wins, single-user machine, all four writers interactive). Nothing to build;
   revisit only if a test needs it.
2. **The plugin change is the one task outside the hermetic suite's reach.** Mitigated by
   vitest with stubbed command output and by T6's live check; the plugin's fixtures
   regenerate only for CLI outputs that change (`vault ports` is new, so it gains a
   fixture).
3. **`serve`'s conflict failure could false-positive on a port held by a non-artmind
   process.** The message says what `/health` reports or "an unknown process" (smaller
   point) — loud and honest, never a silent migration (R7).
4. **Adopted ports can still collide across machines** (a hand-set `ARTMIND_SERVE_PORT`
   identical on two vaults is adopted on both). Dedup-checked against this machine's
   registry and listeners only; a second machine re-registers with `vault new --join` /
   `artmind init` and gets a fresh allocation there. Stated limitation, not a fix.

---

## Out of scope (spec §10, plus)

- The `_entry` port fallback — federation plan T1 (this plan's registration feeds it).
- `vault list` health-probe caching (none, by design: liveness is answered at call time).
- Any federation skill text — federation plan T2/T3.
- index-lite's cross-vault root refusal — index-lite plan (A8), reading this registry.

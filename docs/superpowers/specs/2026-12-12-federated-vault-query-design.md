# Federated vault query: agent orchestration over the machine's vaults

Date: 2026-12-12. Status: **implemented 2026-12-13** on branch `claude/access-design-set-docs-32f742` (rewritten 2026-12-12 — see the decision log; the live sub-agent check is still open).

Answers the user's master-vault ask (2026-12-12): an admin-console chat that answers questions
over every artmind vault on the machine, and a query path that works from work-project folders
outside any vault. Decision log, in order:

1. **First design (withdrawn):** a `federation` CLI group — HTTP fan-out client, budget
   split, merged orient, flattened envelopes. Recorded in §9.
2. **Failure-mode review (same day):** parallel fan-out, vault attribution, side-by-side
   results, peer-level federation all settled; budget starvation flagged as the unresolved
   problem.
3. **User decision (same day, decisive):** *"sub-agents on the client side fire queries in
   parallel… no CLI machinery at all… I don't even want routing."* Federation is **agent
   orchestration**: the console's agent spawns one sub-agent per enlisted vault, each running
   the ordinary per-vault query flow. This spec is the rewrite around that decision. The
   starvation problem is dissolved rather than solved — each sub-agent has its own context
   window and its own full output budget — and master-side routing disappears because each
   vault's agent routes domains internally with the unmodified skill.
4. **User decision (same day):** the `_entry` port fallback (§6) is in — cross-vault queries
   stay warm.
5. **Review against the code (2026-12-13):** a sub-agent inherited the master vault's
   config-file values as real environment variables, so an in-process query in member W
   used the master's graph; fixed in code the same day (commit `7aac6b94`, §1). User
   decisions folded in: sub-agents name their vault with `ARTMIND_VAULT=<path>` on every
   call instead of a one-time `cd` (§4.2); `_entry` reads the resolved vault's own port
   whenever the environment has none, not only on a guard mismatch (§6); a member vault
   records a stub turn for a trace id it has not seen, so its `traces` commands show the
   spans (§7).

Depends on `2026-12-12-machine-vault-registry-design.md` (discovery, ports, membership) and
sits beside `2026-12-12-index-lite-design.md` and `2026-12-12-work-baseline-flow-design.md`.

## 0. In one paragraph

Every artmind process resolves exactly one vault, and the admin console's agent — the operator
surface, whose Bash is deliberately unrestricted — can already run `artmind` against any
vault by naming it (`ARTMIND_VAULT`). Federation uses nothing more than that: `artmind-query`'s step 0 runs `artmind vault list --compact` (the
machine registry) and, when other enlisted vaults exist, spawns **one sub-agent per vault**.
Each sub-agent prefixes every `artmind` call with `ARTMIND_VAULT=<vault>`, so every command
it runs resolves, configures, queries and records against that vault exactly as if a person
sat inside it — its graph, its provider, its schemas, its own output budget, its own context
window. Each sub-agent answers with the *unmodified*
per-vault skill (orient, domain routing, query commands) and returns either a cited digest or
"nothing relevant". The master agent synthesizes the digests side by side, cites every source
as (vault, document), and reports disagreement between vaults rather than blending it. There
is no `artmind federation` command group, no HTTP fan-out client, no budget splitting, no
envelope merging, and no master-side routing. The only new code is the machine vault registry
(its own spec), a small `_entry` change that keeps a member query on the target vault's warm
serve (§6), a stub trace turn in member vaults (§7), and skill text. The end-user chat-ui
stays unfederated: its Bash gate allows bare `artmind` calls in its own vault only.

## 1. Facts this design rests on (checked 2026-12-12)

| Fact | Where checked |
|---|---|
| The admin profile is the operator surface: `filesystem_access=True` installs **no** Bash gate at all — no hooks; the gate narrowing Bash to bare `artmind …` exists only on the end-user chat profile (`if not profile.filesystem_access:`) | `artmind/webui/agent.py:121-124, 135`; `artmind/webui/tool_gate.py` |
| artmind never spawns sub-agents. The Claude CLI's Task mechanism does; sub-agents inherit the session cwd (artmind controls only the top-level agent's cwd) and their env | `artmind/webui/backends/claude_sdk.py:39-45, 147-152`; `artmind/webui/agent.py:231`; `subagent_trace.py` |
| Every Bash child — sub-agents included — inherits `ARTMIND_OUTPUT_BUDGET=24000` set as a default in the agent process env; there is **no aggregate budget** across a turn or across sub-agents | `agent.py:55-57`; `result_store.py:21`; checked: no cap exists |
| The trace binder stamps every sub-agent Bash call with the turn's trace id (`ARTMIND_TRACE_ID=<id>` prefix); `SubagentStart` binds `agent_id` → trace id. Claude SDK only | `artmind/webui/subagent_trace.py:10-12, 67-84`; `agent.py:224-226` |
| Vault resolution: `ARTMIND_VAULT` env → cwd walk-up for `.artmind/vault.yaml`; inside a vault, `paths.py` loads that vault's `config.env` (real env wins, `override=False`) | `artmind/vault.py:59-83`; `paths.py:33, 47-57, 105-132` |
| `_entry` decides the proxy **before** importing `artmind.cli` (stdlib-only by design); the port comes from process env only (`ARTMIND_SERVE_PORT`, default 8377); a vault-guard mismatch (serve names another vault) means in-process fallthrough with a stderr note | `artmind/_entry.py:12-23, 54-56, 59-92, 112-124` |
| The Obsidian plugin exports `ARTMIND_SERVE_PORT` (and `ARTMIND_NO_PROXY=1` on a foreign/old serve) into the admin-ui process env, which the agent and its sub-agents inherit wholesale | `obsidian/artmind-obsidian/src/serve.ts:133-137`; `adminDeps.ts:54-60`; `agent.py:94-96` |
| artmind's ACP backend has no sub-agent handling of its own (no `SubagentStart`, no task tracking) — but the **opencode V2 process it drives has native sub-agents**: built-in `general` and `explore` (`mode: subagent`), custom agents in `.opencode/agents/<name>.md` with per-agent `permissions` (e.g. deny `edit`), background child sessions with fresh context, per-agent model and a `steps` cap | grep over `artmind/webui/backends/`; `https://opencode.ai/docs/agents/` (checked 2026-12-12) |
| An in-process `artmind` command run with cwd inside vault V uses V's config, graph, provider and registry DB — the normal, existing behaviour of running any command inside a vault | `paths.py`; CLAUDE.md "Two roots" |
| **Was false until 2026-12-13, now holds:** `paths.py` loads config files into `os.environ`, so an agent spawned by vault A's admin-ui inherited A's `ARTMIND_KG_NEO4J_*` as real environment variables, which beat W's `config.env` — an in-process query in W read A's graph. Fixed: a parent names its config-loaded keys in `ARTMIND_CONFIG_KEYS` and a child drops them before loading its own config (both agent backends and the ingest worker pass it) | `paths.child_env` / `config_keys_marker`; `artmind/vault.py` `drop_inherited_config`; `test/test_config_inheritance.py`; commit `7aac6b94` |
| `resolve_vault` takes `ARTMIND_VAULT` before the cwd walk and raises when it names no vault | `artmind/vault.py` `resolve_vault` |
| Claude Code does not keep a sub-agent's `cd` between Bash calls reliably (it resets the cwd outside the session's working directories) — a one-time `cd` is not a vault selection | Claude Code Bash tool behaviour |

Consequence: everything the withdrawn design built — the fan-out client, the budget split,
the envelope merge — duplicates machinery the agent runtime already provides (parallel
sub-agents, per-agent contexts, per-command budgets). The honest federation point is the
skill, plus the small pieces of plumbing that make a member query first-class (registry
discovery, `_entry` warmth, member trace turns).

## 2. Requirements

| # | Requirement |
|---|---|
| R1 | No `artmind federation` command group. Fan-out is skill orchestration over ordinary per-vault commands |
| R2 | One vault per process, everywhere: cross-vault work happens by a fresh process with `ARTMIND_VAULT=<vault>`, never by loading two vaults into one; no config value of one vault reaches a process of another (§1, fixed 2026-12-13) |
| R3 | The `_entry` proxy and its vault guard keep their semantics, with one addition: when the environment names no port, `_entry` uses the resolved vault's own `ARTMIND_SERVE_PORT` from its `config.env` (§6) |
| R4 | An absent or down member vault is honest absence: the sub-agent returns "nothing relevant (vault down)" or the visible command failure — never a wrong answer, never a failed conversation |
| R5 | Sub-agents are **read-only** over member vaults: the contract restricts them to query commands — enforced by the runtime on opencode (the vault-reader agent definition denies `edit`, §4.4), prompt-level on the Claude SDK (they inherit the admin agent's unrestricted Bash, so the contract must state it) |
| R6 | Trace ids reach member vaults through the existing sub-agent Bash stamping; each member records its own spans in its own registry DB, under a stub turn it creates for a trace id it has not seen (§7) |
| R7 | The master synthesizes side by side: every citation names (vault, document); disagreement between vaults is reported, never blended |
| R8 | A vault with no other enlisted member behaves exactly as today; membership is default-in over the machine registry (registry spec R10) |
| R9 | Federation surfaces: any vault's admin console (peer-level, symmetric — user decision) and project folders. The end-user chat-ui is **not** federated; its Bash gate allows bare `artmind` calls in its own vault only, by design |
| R10 | CLI conventions: no new commands, writers or envelope changes beyond what the registry spec adds (`vault list/ports/register/deregister`) |

## 3. Discovery: `vault list`

`artmind vault list --compact` (registry spec §8) is the one discovery call, run once per
conversation by the skill's step 0. The payload the skill reads: `name`, `vault` (path),
`federation` (enlisted or not), and the local vault marked. Liveness, when `vault list`
includes it, is advisory — a down vault is discovered by its sub-agent and reported as honest
absence (R4), not pre-filtered. With no other enlisted vault the skill proceeds exactly as
today (R8); "kicks in only if other vaults exist" is a property of the check, not a setting.

## 4. The orchestration flow

### 4.1 Step 0 in `artmind-query`

1. `artmind vault list --compact` — learn the enlisted vaults. **Once per conversation, not
   per turn** (decision 2026-12-12): the command probes each entry's `/health` when it runs,
   there is no per-turn hook and nothing caches liveness; a serve that dies mid-conversation
   is caught by the sub-agent's honest-absence path. None besides local → stop here, exactly
   today's behaviour.
2. **Spawn one sub-agent per other enlisted vault**, in parallel (the agent runtime schedules
   them; artmind adds no concurrency machinery). Each gets the prompt contract (§4.2).
3. Answer the local vault with the normal flow, unchanged.
4. Synthesize (§4.3).

### 4.2 The sub-agent prompt contract

One template, filled per vault, kept in the skill (open point 1 decides exactly where):

> You are answering inside the artmind vault **<name>** at `<path>`. Start **every** artmind
> command with `ARTMIND_VAULT=<path>` (for example `ARTMIND_VAULT=<path> artmind query orient
> --compact`); a command without it answers from a different vault. Then
> answer this question using the artmind-query skill's flow, unchanged: orient, pick the
> domains, run the query commands, ground every claim in chunk text. You are **read-only**:
> run query commands only; never ingest, write, curate or modify anything. Return either a
> short digest of findings — every claim cited as (vault: `<name>`, document id, title) — or
> exactly `nothing relevant` when orient shows no plausible domain or the searches come back
> empty. Do not pad: an empty vault is a complete answer.

Why the contract works, fact by fact (§1): `ARTMIND_VAULT` on each command selects the vault
whatever the cwd is (a one-time `cd` would not survive Claude Code's cwd reset — decision
2026-12-13), and a mistyped path fails loudly instead of falling back; the vault's own config
is the one loaded, because the master's config-file values no longer pass to the child (§1,
fixed 2026-12-13); the admin profile installs no Bash gate, so a command naming another vault
is allowed; the trace binder still recognises the call, since its pattern accepts leading
`VAR=value` assignments (`subagent_trace._ARTMIND_CMD`); each command it runs gets the full
24,000-char output budget in
its own context; the trace stamping records its spans in the member vault's registry DB
under the conversation's trace id; and the read-only line (R5) is the guard on the
unrestricted Bash it inherits. The digest itself is **free prose** (decision 2026-12-12):
the contract pins what must appear — (vault, document id, title) per claim, or `nothing
relevant` — not the form; no structure is parsed on return.

### 4.3 Synthesis rules

- **Side by side** (user decision): the answer presents each vault's findings per vault,
  never as one blended list.
- **Every citation names (vault, document)** — document ids are content-derived and can
  collide across vaults; entity names certainly can.
- **Disagreement is reported, never blended** — two vaults' graphs are separate corpora; the
  answer says they differ rather than averaging them.
- **Follow-ups need no machinery**: the master can deepen any vault's digest itself with the
  same `ARTMIND_VAULT=<vault> artmind <query cmd>` pattern — it has the same unrestricted
  Bash. This
  replaces the withdrawn design's handle paging and `next` rewriting entirely.

### 4.4 The opencode path: sub-agents with teeth

artmind's ACP backend drives an opencode V2 subprocess, and opencode V2 has native
sub-agents: background child sessions with fresh context, launched through the `subagent`
tool — the same shape as the Claude SDK's Task mechanism, inside the process artmind
already drives (§1). Two consequences:

- **The contract ships as an agent definition, not just prompt text.** artmind already seeds
  `.opencode/` into run folders (the artmind persona); it gains
  `.opencode/agent/artmind-vault-reader.md` (source `artmind/opencode/agent/`, beside
  `artmind.md` and `artmind-admin.md`) — `mode: subagent`, the §4.2 contract as its
  system prompt — so the master asks for it by name instead of pasting the contract, and
  every vault's console gets the same definition for free.
- **The read-only rule becomes mechanical (R5).** The definition carries per-agent
  permissions — deny `edit` outright — and a `steps` cap bounds the cheap-bail cost. On the
  Claude SDK path the same rule stays prompt-level (artmind's hooks are not per-sub-agent);
  opencode enforces it in the runtime.

The `ARTMIND_VAULT=<vault>` prefix is identical on this path. The
in-line pattern — `ARTMIND_VAULT=<vault> artmind <query cmd> --shape brief --compact`, sequentially,
deepening one vault at a time — remains in the skill as the fallback for ACP agents
*without* sub-agent support (a generic ACP agent, an older opencode); it is the one place
the old starvation concern resurfaces, which is why that path mandates `--shape brief`.

To verify at implementation (open point 3): that the persona session over ACP can launch
the vault-reader subagent, and that a sub-agent's commands still resolve the trace id from
the inherited `ARTMIND_TRACE_CONTEXT` file (§7).

### 4.5 Cost guard

No routing means every federated question pays one sub-agent per enlisted vault. The
contract's cheap-bail line bounds a non-matching vault to roughly two LLM calls (orient +
judgement). With the expected two to four vaults this is accepted (user decision: no
routing). If the enlisted count grows, the guard is skill wording ("fan out only to vaults
the question plausibly touches" — which is routing, and deliberately not v1), not a CLI
constraint (open point 5).

## 5. Project folders: `artmind-search`

The user's own coding agent working in a project folder (unrestricted Bash; outside every
vault and every gate) gets a thin skill with the same shape as the console's step 0. It
fires on questions the vaults can answer from inside a work project — *"what did we promise
Client A's suppliers last quarter?"*, *"find the deck we built for their procurement team"* —
without leaving the folder. It is the read-only half of a matched pair: `artmind-baseline`
(baseline spec §3) writes into these vaults; this skill reads them back:

1. `artmind vault list --compact` — works from any cwd (machine home). No enlisted vaults →
   say so and stop.
2. Per enlisted vault: spawn sub-agents with the §4.2 contract where the host agent supports
   them (Claude Code and opencode do, §4.4), else query in-line with `ARTMIND_VAULT=<vault>` + `--shape brief`.
3. Cite (vault, document); report disagreement.

Skill delivery is settled (decision 2026-12-12): **`artmind skills install`** (baseline
plan A2) copies the skills marked `audience: project` in their frontmatter into
`<dir>/.claude/skills/` — a target both Claude Code and opencode V2 discover natively. The
marker is the whole differentiation: `init` (vault symlinks) and `setup` (run-folder
copies) skip `audience: project` skills, so the project-folder class never appears in a
vault or run-folder agent's list, and the install set is derived by scanning, never a list
in code.

## 6. Warmth: `_entry` uses the vault's own port

The gap (§1): `_entry` reads `ARTMIND_SERVE_PORT` from process env only, before any
`config.env` is loaded, and otherwise uses 8377. Since the 2026-12-13 fix a port that came
from the master's `config.env` no longer reaches a member's process at all, so a member query
from a plain admin console finds 8377 (another vault's serve, or none) and runs in-process —
correct, but cold: every cross-vault command pays Python startup and a fresh Neo4j
connection. The plugin path is the same, with the master's port *exported*: the guard
mismatches, and the query again runs cold.

The amendment (user decisions 2026-12-12 and 2026-12-13):

- `_entry` reads `ARTMIND_SERVE_PORT` from the **resolved vault's** own
  `.artmind/config.env` (a tiny stdlib parser in `artmind/vault.py`; `_entry` stays
  stdlib-only) whenever it needs a port the environment does not give it — not only on a
  guard mismatch (decision 2026-12-13: one rule, which also covers a down master serve and a
  plain terminal inside W).
- Precedence, whole chain: `ARTMIND_NO_PROXY=1` (unchanged, always wins) → an exported env
  port whose serve **matches** the resolved vault (the plugin's path and hand-set test ports
  keep working) → the resolved vault's own `ARTMIND_SERVE_PORT` from its `config.env`, used
  when its `/health` names that vault → in-process, as today. Outside any vault the chain is
  unchanged (env port, else 8377).
- Effects: the plugin's exported master port keeps serving the master's own queries; a
  member query in my_work finds my_work's serve (started bare — its port comes from its
  `config.env`, registry spec §5); an exported *foreign* port now routes to the right serve
  instead of silently running cold.
- Scope: only `query` calls proxy (unchanged); everything else always ran in-process in the
  named vault anyway.

Recorded as an amendment to the registry spec §5 as well: its "serve reaches the vault
through its `config.env`" claim now holds for the proxy, not just for `serve` itself.

## 7. Tracing

The SDK stamps sub-agent Bash calls with the turn's trace id (the stamp pattern accepts the
leading `ARTMIND_VAULT=` assignment), so every command a member vault's sub-agent runs —
proxied or in-process — records its spans in **that vault's** registry DB under the
conversation's trace id. The turn itself lives in the master's DB.

Checked 2026-12-13: a span insert does not need a `trace_turns` row (the codebase never
enables SQLite foreign keys), but every `traces` command starts from `trace_turns`, so spans
under an unknown trace id were stored and never shown. **Decision 2026-12-13: a member vault
records a stub turn.** The span writer, on a trace id with no `trace_turns` row in its DB,
first inserts one: `source: federated`, the question unknown (empty), `origin_vault` naming
the master vault when the caller passes it (`ARTMIND_TRACE_ORIGIN`, set by the master
alongside the trace id; absent → empty), `started_at` the first span's time. A later span
under the same id finds the row and adds nothing. `traces list/show` in the member then show
the spans as one turn; the master's own turn row is untouched.

Still a limitation: `traces show` in the master displays the turn but not the member-side
spans, and the admin console's "turn ran `artmind query` but has no spans" warning does not
fire for sub-agent queries recorded in another vault's DB (open point 2). On ACP there is no
sub-agent stamping — but the opencode subprocess env carries `ARTMIND_TRACE_CONTEXT` (the
backend forwards it), child sessions inherit it, and `_entry`/the CLI resolve the trace id
from that file, so an opencode sub-agent's commands should still record under the right trace
id; verify at implementation (open point 3).

## 8. What changes where

| Change | Files | Size |
|---|---|---|
| `_entry` uses the resolved vault's port (config.env reader, precedence chain) | `artmind/_entry.py` + a stdlib reader in `artmind/vault.py` | small |
| Stub trace turn for an unknown trace id (`source: federated`, `origin_vault`) | `artmind/traces/store.py` span writer; master passes `ARTMIND_TRACE_ORIGIN` | small |
| Config-file values kept out of child processes | done 2026-12-13, commit `7aac6b94` (§1) | — |
| `artmind-query` step 0: orchestration, synthesis rules, ACP fallback | `artmind/skills/artmind-query/SKILL.md` | small |
| The §4.2 prompt contract, shared by both skills | new `artmind/skills/artmind-query/references/federated-subagent.md` | small |
| `artmind-search` skill for project folders | new `artmind/skills/artmind-search/SKILL.md` | small |
| `artmind-vault-reader` subagent definition (the opencode path, §4.4) | `artmind/opencode/agent/` (seeded with the persona) | small |
| Registry, `vault list/ports/register/deregister`, plugin read path | the machine vault registry spec §9 (counted there, not here) | — |
| Tests: `_entry` chain (NO_PROXY wins; matching env port wins; no env port → vault's config port → proxy; mismatch → vault's config port; no config port → in-process; outside a vault → unchanged); stub turn (created once, not for a known id, spans then listed) | `test/test_entry_*.py`, `test/test_traces_*.py` additions | small |

Live check on this machine: register two scratch vaults, start both serves bare; from vault
A's admin console ask a question touching both; confirm each sub-agent names its vault on
every call, answers from its own vault's graph (B's `orient` shows B's domains, not A's), and
both vaults' `traces list` show the trace id (B's as a `federated` stub turn); stop B's serve
and confirm honest absence; with the plugin's exported port in the environment, run
`ARTMIND_VAULT=<B> artmind query orient` and confirm it proxies to B's serve (not in-process).

## 9. Rejected alternatives

| Alternative | Why not |
|---|---|
| **The CLI fan-out design** (`artmind federation status/orient/query/install-skill`: HTTP client, threads, budget split with a 4,000 floor, merged orient, flattened envelopes, `next` rewriting, never-truncate rules) | Withdrawn 2026-12-12 by user decision after the failure-mode review. Budget splitting starved wide surveys (24,000 ÷ N members) — the problem that could not be settled inside that design; master-side vault+domain routing was new skill burden; and the fan-out client duplicated what the agent runtime already does (parallel sub-agents, per-agent contexts, per-command budgets). Orchestration dissolves the starvation structurally, needs no routing, and deletes the code. What was lost — deterministic, hermetically testable fan-out and backend independence — is accepted: the ACP fallback is skill text (§4.4), and the remaining code (`_entry` fallback, `vault list`) is small and testable |
| Master-side routing (pick vaults per question before querying) | User decision 2026-12-12: no routing. Fan out to every enlisted vault with a cheap-bail contract; each vault's agent routes domains internally with the unmodified skill |
| A new master chat-ui app | It would duplicate `app.py`, `agent.py`, both backends, conversations, traces, hosts and help — all single-vault components — to host one feature. The admin console already hosts the orchestrating agent |
| Let `_entry` proxy to any alive serve, unconditionally | Undoes the anti-contamination guard the codebase states as a design goal. The §6 fallback still verifies the serve names the target vault before proxying |
| Two vaults in one process | `paths.py` resolves one vault at import; registry DB, config, caches and logs are all keyed to it. Naming the vault per process (`ARTMIND_VAULT`) gets isolation with no new loading code |
| Sync member vaults into one merged graph | Replication, not federation: storage doubles, per-vault temporal/supersession semantics tangle, and every vault's private corpus would live in one graph — the thing vault isolation exists to prevent |
| Federating the end-user chat-ui | Its Bash gate (bare `artmind` only, in its own vault) is a feature, not an obstacle; the federating surfaces are the operator console and project folders, whose agents are trusted with unrestricted Bash by design |
| Remote (non-loopback) members | Moot in this design — members are local directories, and there is no federation HTTP client. A network-mounted vault would work through the same `ARTMIND_VAULT` pattern wherever the mount exists; anything beyond that is out of scope |

## 10. Open for the spec

Settled in review 2026-12-12 and folded into the body: the contract lives in a shared
reference file (`references/federated-subagent.md`, §4.2); delivery is `artmind skills
install` over the `audience: project` marker (§5); digests are free prose (§4.2); `vault
list` probes `/health`, once per conversation (§3, §4.1). Still open:

1. Cost ceiling as the enlisted count grows: the guard is skill wording (§4.5), not a CLI
   constraint; revisit only if the machine grows past a handful of vaults.
2. Member-span visibility in the master's `traces show` (carried over from the withdrawn
   design's open questions). Member vaults now show their own spans under a stub turn (§7);
   the master still does not.
3. Verify on a live `opencode acp` session: the persona can launch the vault-reader
   subagent (the `subagent` permission default), and a sub-agent's `artmind` commands
   resolve the trace id from the inherited `ARTMIND_TRACE_CONTEXT` file (§4.4, §7).

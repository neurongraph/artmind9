# Federated vault query (orchestration) — implementation plan

Date: 2026-12-12. Spec: `docs/superpowers/specs/2026-12-12-federated-vault-query-design.md`
(rewritten the same day around agent orchestration — this plan replaces the withdrawn CLI
fan-out plan wholesale; nothing of it survives). Status: **draft plan; §0 amendments
A1–A3 accepted 2026-12-12**.

Test command: `uv run --group dev pytest test/ -q -p no:cacheprovider` (full suite), or the
named files while iterating. No test touches a real serve, a real second vault, or a real
sub-agent: the `_entry` work stubs the health check and the proxy, and the skill work is
text reviewed against the conventions tests.

Prerequisite outside this plan: `artmind vault list` (the machine vault registry spec §8,
`docs/superpowers/specs/2026-12-12-machine-vault-registry-design.md`, plan
`docs/superpowers/plans/2026-12-12-machine-vault-registry.md` — §0 accepted 2026-12-12) —
T2's step 0 calls it and the live check needs it. **Built 2026-12-13** (`artmind/vault_registry.py`;
rows carry A2's fields: `name`, `vault`, `vault_id`, `ports`, `tags`, `federation`,
`registered_at`, plus `local` and `health`).

---

## 0. Spec amendments I propose (need your yes before the tasks that depend on them)

Found while reading the code. The plan below assumes **A1–A3 are accepted**; each says what
changes if you reject it.

**A1. The config.env port reader lives in `artmind/vault.py`.** `_entry` must stay
stdlib-only and decides the proxy before importing `artmind.cli`, but it already imports
`artmind.vault` (`_entry.py:12-23`). Proposal: `serve_port_from_config(vault_dir) -> int |
None` in `artmind/vault.py` — a ~15-line stdlib parser for
`<vault>/.artmind/config.env`'s `ARTMIND_SERVE_PORT=` (tolerates quotes, comments, blanks;
missing/malformed → None), imported by `_entry`. If rejected: a private copy inside
`_entry.py` — duplication, but zero new public surface.

**A2. `vault list --compact` carries `federation` per entry and marks the local vault.** The
registry spec §8 defines `vault list` as "the registry plus live `/health` per entry" without
naming the payload fields the skill needs. Proposal (an amendment to the registry spec/plan,
implemented there): each row carries `name`, `vault`, `ports`, `tags`, `federation`, plus
`local: true` on the caller's vault. If rejected: the skill reads `~/.artmind/vaults.yaml`
directly (the admin agent has filesystem access) — works, but duplicates the file's parsing
in two consumers and drifts.

**A3. The sub-agent prompt contract is a reference file shared by two skills.** Spec open
point 1. Proposal: `artmind/skills/artmind-query/references/federated-subagent.md`, pointed
at by both `artmind-query`'s step 0 and `artmind-search` — one contract text, two consumers.
If rejected: inline the contract in both SKILL.md files and keep them in sync by hand.

**Smaller points (I'll do these unless you say otherwise):**

- No `COMMAND_GROUPS`, `WRITE_COMMANDS`, `EFFECT_KINDS` or envelope changes anywhere in this
  plan — there is no new command group. `test_cli_guide.py` and `test_cli_conventions.py`
  should pass untouched except for the two new/edited SKILL.md files they scan.
- The `_entry` mismatch stderr note stays on the final in-process fallthrough; the new
  fallback path (config port found, daemon matches) proxies **silently** — it is normal
  operation now, not a misconfiguration.
- The existing `_entry` tests run unmodified alongside the new ones; if any pins the exact
  mismatch flow, T1 updates it in the same commit with the reason in the test's docstring.

---

## Task order and dependencies

```
T1 _entry port fallback (independent)
T2 artmind-query step 0 + contract reference   (needs `vault list` for the live check only)
T3 artmind-search skill                        (after T2: shares the contract reference)
T4 docs, CLAUDE.md, full suite, live check     (last; needs the registry plan's vault list)
```

---

> **Updated 2026-12-13** after a review against the code (spec decision log item 5): the
> config-leak fix is already done (commit `7aac6b94`); T1 uses the vault's port whenever the
> environment has none; T2's contract names the vault with `ARTMIND_VAULT=<path>` on every
> call; new T1b adds the member-vault stub trace turn.

### T1. `_entry` uses the vault's own port — cross-vault queries stay warm

**Files:** `artmind/vault.py` (A1 reader); `artmind/_entry.py`; new
`test/test_entry_port_fallback.py`; the existing `_entry` tests.

- `serve_port_from_config(vault_dir) -> int | None` (A1): parse
  `<vault>/.artmind/config.env`; `ARTMIND_SERVE_PORT=<int>` only; whitespace, quotes and
  trailing comments tolerated; anything else → None. Stdlib only; no dotenv import
  (`_entry` must import it without loading `paths`).
- `_entry.main` restructure, preserving the current decision order and adding one step
  (spec §6):
  1. `ARTMIND_NO_PROXY=1` → in-process (unchanged, always wins).
  2. Env port (`ARTMIND_SERVE_PORT` or default): daemon alive **and** names our vault →
     proxy (unchanged — the plugin's path and hand-set test ports).
  3. **New:** whenever step 2 did not proxy — no env port set, no daemon on it, or a guard
     mismatch (decision 2026-12-13: not only the mismatch) — resolve our vault (the same
     `resolve_vault()` the guard already uses; outside any vault there is nothing to fall
     back to), read `serve_port_from_config()`; when it names a port different from the one
     just tried and a daemon there answers `/health` naming our vault → proxy to it,
     silently. With no env port set, step 2 still tries 8377 first (unchanged for a vault
     on the default).
  4. Else in-process, with the existing stderr note when the mismatch was the cause
     (unchanged).
- `_daemon_alive` gains an optional port argument (or is split into `daemon_on(port)` +
  the vault comparison) so both attempts share one health check — pick whichever touches
  the existing tests least.

**Failing tests first:** the full precedence chain — NO_PROXY wins over everything; a
matching env port proxies there and never reads config.env; a foreign env port plus a
config port whose daemon matches → proxies to the **config** port (assert the proxy target);
a foreign env port plus no config port → in-process with the note (today's behaviour); **no
env port, nothing on 8377, a config port whose daemon matches → proxies to the config port**;
an inherited port named in `ARTMIND_CONFIG_KEYS` is dropped first and never tried (the
2026-12-13 fix; `test/test_config_inheritance.py` covers the drop itself); a
config port whose daemon names a different vault → in-process; outside any vault → unchanged
(no config read, no crash); reader: missing file, missing var, malformed value, quotes,
comments → None / the value.

**Verify:** `uv run --group dev pytest test/test_entry_port_fallback.py -q -p
no:cacheprovider` plus every existing `_entry` test file (find with
`git grep -l "_entry" test/`).

---

### T1b. Member vaults record a stub turn (spec §7, decision 2026-12-13)

**Files:** `artmind/traces/store.py` (the span writer); the master-side stamp
(`artmind/webui/subagent_trace.py`) adds `ARTMIND_TRACE_ORIGIN=<master vault>` beside
`ARTMIND_TRACE_ID`; `artmind/_entry.py` forwards it to `serve` like the trace id; new
`test/test_traces_stub_turn.py`.

- In the span insert's transaction: no `trace_turns` row for `trace_id` → insert one with
  `source = 'federated'`, empty question, `started_at` = the span's `started_at`, and the
  origin vault (a new nullable column, or the existing free-text field the schema offers —
  read `trace_turns`' columns and pick the one that needs no migration if one fits).
- A known trace id adds nothing; the master's own DB always has the row, so nothing changes
  there.

**Failing tests first:** first span under an unknown id creates exactly one turn; a second
span adds none; a known id is untouched; `traces list` then shows the turn with
`source: federated`; the stamp carries `ARTMIND_TRACE_ORIGIN` only for sub-agent calls.

**Verify:** the new test file plus every `test/test_traces*.py`.

---

### T2. `artmind-query` step 0 — the orchestration

**Files:** `artmind/skills/artmind-query/SKILL.md` (one new section after the opening
orient rule); new `artmind/skills/artmind-query/references/federated-subagent.md` (A3); new
`artmind/opencode/agent/artmind-vault-reader.md` (the same contract as an opencode
subagent definition — `mode: subagent`, `permissions` denying `edit`, a `steps` cap;
seeded with the persona, spec §4.4).

- **Step 0 text** (spec §4.1): run `artmind vault list --compact` once per conversation.
  No other enlisted vault → proceed exactly as today, and say nothing about federation.
  Other enlisted vaults → spawn one sub-agent per vault, in parallel, each with the contract
  below; answer the local vault with the normal flow; then synthesize.
- **The contract reference** (spec §4.2, verbatim shape): start **every** artmind command
  with `ARTMIND_VAULT=<path>` (a one-time `cd` does not survive Claude Code's cwd reset —
  decision 2026-12-13); answer
  with the artmind-query flow unchanged; **read-only — query commands only**; return a short
  digest with every claim cited as (vault, document id, title), or exactly `nothing
  relevant`; do not pad. Plus the two operational lines: the sub-agent inherits full Bash
  (hence the read-only line is a rule of the prompt, not a gate) and a down vault is
  reported as `nothing relevant (vault down)`, never retried into a wrong answer.
- **Synthesis rules** (spec §4.3) in the master's section: side by side per vault; every
  citation names (vault, document); disagreement is reported, never blended; follow-ups use
  the same `ARTMIND_VAULT=<vault> artmind <query cmd>` pattern directly.
- **The opencode path and the no-subagent fallback** (spec §4.4) as one paragraph in the
  same step 0: on opencode, launch the `artmind-vault-reader` subagent by name (its
  definition is seeded with the persona); where the runtime has
  no sub-agents, query the other vaults in-line, sequentially, `--shape brief --compact`,
  deepening one vault at a time only when its brief result warrants it.

**Failing tests first:** none are possible for prompt text — the gate is
`test/test_cli_conventions.py` (it scans SKILL.md files for option spellings and command
names) passing with both files, plus the live check in T4. Write the contract reference
first and review it as the deliverable.

**Verify:** `uv run --group dev pytest test/test_cli_conventions.py -q -p no:cacheprovider`
and a careful read of both files against spec §4.

---

### T3. `artmind-search` — project folders

**Files:** new `artmind/skills/artmind-search/SKILL.md`.

- Frontmatter `name`/`description` modelled on `artmind-present` (the newest skill in
  `artmind/skills/`).
- The body **opens with the user-facing explanation** — when the skill fires (an example
  question like "what did we promise Client A's suppliers last quarter?"), the three steps
  in plain words, and the read-only rule stated as a rule ("you write nothing; you answer
  with citations") — so the skill is self-explanatory without the spec. Spec §5's intro is
  the draft of that opening.
- Body = spec §5's three steps: `vault list --compact` (works from any cwd); per enlisted
  vault, sub-agents with the T2 contract where the host runtime supports them, else the
  in-line `--shape brief` pattern; cite (vault, document), report disagreement.
- A header note: **delivery to a project folder is not this skill's problem** — it is
  `artmind skills install` over the `audience: project` marker (spec §5), built by the
  baseline flow plan's A2 (`docs/superpowers/plans/2026-12-12-work-baseline-flow.md`).

**Verify:** the conventions test again; read against spec §5.

---

### T4. Docs, CLAUDE.md, full suite, live check

**Files:** `CLAUDE.md` — the `artmind-query`/skills row gains the federated step 0 (one
clause), and `_entry`'s row (in the layout table) gains the port-fallback sentence. No
routing-quick-reference entry: **there is no new command**. Spec status line →
"implemented" only after your approval of A1–A3.

**Live check (this machine, not in the suite; needs the registry plan's `vault list`):**
register two scratch vaults and start both serves bare; from vault A's admin console ask a
question touching both vaults; confirm each sub-agent cds, answers from its own vault, and
both vaults' `traces list` show spans under the one trace id; stop B's serve and confirm the
honest-absence digest; with the plugin's exported port in the environment, `cd` into B from
A's agent shell and confirm the query proxies to B's serve via the fallback (watch B's serve
log, or time it against a cold run).

`uv run --group dev pytest test/ -q -p no:cacheprovider`, reported verbatim. No commit until
you ask.

---

## Open (2026-12-13)

- [ ] **Live check: a federated question on the admin console.** With two registered vaults
  (`federation: true`) and both serves up, ask one question in the admin console: step 0
  runs `vault list` once, one read-only sub-agent per other vault (`ARTMIND_VAULT=` on every
  command), answers side by side with (vault, document) citations; then `traces show` on the
  turn lists the member vault's spans under a `source: federated` stub turn. Also once from a
  project folder with `artmind-search` installed (`artmind skills install`). The port
  fallback, proxying and stub turns were checked live 2026-12-13; the agent behaviour was not.

---

## Risks

1. **The orchestration is prompt text — not hermetically testable.** The contract reference
   is the whole mechanism; a wording drift changes behaviour with no failing test.
   Mitigation: one reference file (A3), reviewed as the deliverable, and the T4 live check
   as the real gate. This is the accepted cost of the user's orchestration decision (spec
   §9, first row).
2. **Sub-agents inherit unrestricted Bash on the Claude SDK path.** The read-only rule is
   prompt-level there (spec R5); nothing mechanical stops a sub-agent from ingesting into a
   member vault. On opencode it *is* mechanical — the vault-reader definition denies `edit`
   (spec §4.4). If the SDK path ever bites, the follow-up is a per-sub-agent PreToolUse
   hook — whether the SDK supports per-agent hooks is unverified (below).
3. **Cost: one sub-agent per enlisted vault per federated question.** The contract's
   cheap-bail line bounds a non-matching vault to ~2 LLM calls; with 2–4 vaults accepted
   (user decision). Watch it if the machine grows vaults.
4. **The no-subagent fallback re-introduces shared-context starvation** (generic ACP agents
   without sub-agents; opencode itself is covered, spec §4.4). Bounded by the mandated
   `--shape brief` + selective deepening wording; nothing to test, everything
   to phrase carefully.
5. **The `_entry` fallback adds a second health check on the mismatch path** — latency
   only in the case that previously fell straight through in-process; the happy paths are
   untouched.

## Could not verify from the code

- Whether the Claude SDK supports per-sub-agent hooks or a per-sub-agent cwd (checked:
  artmind exposes no such API, and sub-agents inherit the session cwd — the design needs
  neither, but risk 2's stronger guard would).
- Whether any existing `_entry` test pins the mismatch flow exactly (T1 runs them first;
  update in-commit with a docstring reason if so).
- Where step 0's section sits in today's `artmind-query/SKILL.md` (T2 pins the insertion
  point by reading it).
- The `vault list` payload fields (owned by the registry plan, which does not exist yet —
  A2 records the requirement from this side).

## What can run in parallel

- **T1** is fully independent of T2/T3 (different files, different tests).
- **T2** then **T3** sequentially (T3 points at T2's contract reference).
- **T4** last, and only after the registry plan's `vault list` exists for the live check.

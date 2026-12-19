# Subagent activity in the chat UIs

Date: 2026-12-19. Status: **built 2026-12-19** except the drawer grouping in
§8.2 (§14). Revised the same day after an
independent review (§12) and the P0 probes (§13). Covers both agent backends (Claude SDK and opencode
over ACP). Follows `2026-12-19-federated-ui-stream-recovery-design.md` and
assumes its bounded recovery and turn-owned abort controller.

## 1. Problem

A federated admin-console turn starts one subagent per enlisted vault
(`artmind-query` step 0). Each can run for minutes, and the page shows almost
nothing while they do.

- **Claude SDK.** The SDK reports each subagent's start, progress and end
  (`TaskStartedMessage`, `TaskProgressMessage`, `TaskNotificationMessage`,
  `TaskUpdatedMessage`). `ClaudeSDKBackend.receive_events` reads them to decide
  when the turn ends (`claude_sdk.py` `observe`). `EventMapper.map`
  (`agent.py:270`) has no case for them, so none reaches the browser. The
  subagents' own stream traffic is dropped on purpose (`agent.py`
  `_map_stream_event`, `parent_tool_use_id`). A background `Agent` call returns
  "launched" at once, so its drawer card turns green ("done") while the
  subagent is still working.
- **opencode (ACP).** opencode 2.4.5 runs each subagent as a child session.
  Artmind's client does not ask for opencode's separate child notifications
  (§4.2). opencode therefore sends **all** of a child's updates into the main
  `session/update` stream as if they were the parent's. Each one is marked with
  `_meta["opencode/child-session"] = {id, parentID, depth, title?}`. For tool
  calls, `toolCallId` becomes `<childId>:<id>` and `title` becomes
  `<child title>: <title>`. `ACPEventMapper.map_update` (`acp_events.py:70`)
  ignores that marker, which has two effects:
  - child tool calls appear in the drawer mixed with the parent's, with no
    running or finished state for the subagent itself;
  - **a bug that exists today:** a child's `agent_message_chunk` and
    `agent_thought_chunk` are mapped as the parent's own text. A subagent's
    digest can be appended to the main answer as it streams, and it is then
    stored in the conversation turn and the trace answer.

The user cannot tell whether the turn is working, which vaults are still
running, or whether something has stalled. On the Claude SDK, the server's own
limit (600 s with no message while a subagent runs) ends such a turn with no
warning beforehand.

## 2. Goals

- While a turn runs, show each active subagent in the main chat: its label,
  whether it is running or finished, and a sign it is still doing something.
- Show the same thing for both backends, from **one** browser event shape.
- Keep the drawer's subagent card running until its subagent finishes.
- Warn before the Claude SDK's idle limit is likely to end the turn.
- Fix the ACP text leak in §1.
- Change nothing that traces, stored turns or replay rely on.
- Send nothing new to the browser that the drawer does not already show.

## 3. Non-goals

- Showing a subagent's own text, thinking or answer as it streams.
- Storing subagent activity in the conversation or replaying it on reopen
  (v1 is live only; §8.3).
- Changing federation, subagent prompts, or either backend's turn-end rules.
- Adding a turn timeout to the ACP backend (§10).
- Turning on opencode's child-notification capability (§4.2 says why).
- chat-ui changes beyond receiving the event: chat-ui runs no federated
  subagents today, so it renders the strip only if one ever arrives.

## 4. What each backend gives us

### 4.1 Claude SDK (claude-agent-sdk, `types.py:1081-1165`)

| Message | Fields we use | Meaning |
|---|---|---|
| `TaskStartedMessage` | `task_id`, `tool_use_id`, `description` | a subagent started; `tool_use_id` is the `Agent` call's id |
| `TaskProgressMessage` | `task_id`, `tool_use_id`, `last_tool_name`, `usage.tool_uses` | still working |
| `TaskNotificationMessage` | `task_id`, `tool_use_id`, `status` (`completed`/`failed`/`stopped`), `usage.tool_uses` | finished |
| `TaskUpdatedMessage` | `task_id`, `patch.status` (`killed`/`completed`/`failed` are final) | sometimes the only end signal. **It has no `tool_use_id`** |

`description` is the `Agent` call's own `description` argument, which the
orchestrating agent writes (for example "Read vault brain01"). `summary`,
`output_file` and `patch.error` hold the subagent's result or error text, and
are **not** used.

`TaskStarted` can arrive after the first `ResultMessage` (`claude_sdk.py:42`),
so it can come after the `Agent` call's "launched" `tool_result`. Task
messages can also arrive in the next turn if a turn ended on the idle timeout
(`claude_sdk.py:173`), or after a Stop that did not end the background tasks.

### 4.2 opencode over ACP (opencode 2.4.5, read from its bundled source)

- Without any capability flag, which is today's setup: every child update goes
  into the main stream with the `opencode/child-session` marker (`bg`, `Mr`,
  `Ws`, `la`). That covers chunks, thoughts, `tool_call` and
  `tool_call_update`.
- The parent's own subagent tool call is an ordinary `tool_call` /
  `tool_call_update` sequence with `kind: "think"` and `rawInput` keys
  `agent`, `description`, `prompt`. **It ends `completed` almost at once**
  (the probe saw 0.1 s), with `rawOutput.metadata = {sessionID, status,
  truncated}`. `metadata.sessionID` is the child session's id. Its completion
  says the child was launched, not that it finished (§13).
- opencode keeps the parent's `session/prompt` open until every child has
  finished (`ca()`), so the ACP backend never ends a turn early.
- Setting `clientCapabilities._meta["opencode/child-session-updates"] = true`
  would move child updates to a separate `opencode/session/child_update`
  notification that also carries explicit `created`/`running`/`completed`/
  `interrupted`/`failed` statuses. **We do not set it.** Child tool calls would
  then never reach `TraceRecorder`. `match_tool_ids`
  (`traces/recorder.py:226`) would lose the child's `artmind` spans, which
  would land in `unattributed_spans` (`traces/analysis.py:370`), and
  `ConversationRecorder` would stop storing the child tool blocks, so a
  replayed drawer would no longer match the live one. The marker already on the
  main-stream updates is enough for this design.

## 5. Browser event

One new SSE event type, emitted by both backends' mappers:

```
{
  "type": "subagent",
  "id": "<stable key>",          // SDK: the Agent tool_use_id. ACP: the child session id
  "tool_id": "<drawer card id>" | null,
  "label": "<≤ 80 chars>" | null,
  "status": "running" | "completed" | "failed" | "stopped" | null,
  "activity": "<tool name or kind>" | null,
  "tool_uses": <int> | null
}
```

Rules:

- One row per `id`. Repeated events update it. A `null` field keeps its
  previous value.
- **SDK id.** The mapper keeps `task_id → tool_use_id` for the turn. The id is
  `tool_use_id`, looked up by `task_id` for a `TaskUpdatedMessage`. A task
  message whose `task_id` is not in that map, and that carries no
  `tool_use_id`, is dropped.
- **ACP id.** The `opencode/child-session` marker's `id`, which equals the
  parent subagent call's `rawOutput.metadata.sessionID`. Updates with
  `depth` > 1 are folded into their depth-1 ancestor, found by walking
  `parentID` through the children seen this turn. Unknown ancestors are
  dropped.
- `activity` is a tool name on the SDK (`last_tool_name`, for example `Bash`)
  and the ACP tool `kind` (for example `execute`, `read`). It is never a tool's
  title or input: opencode titles hold the shell command, which can include the
  question text.
- `label`. SDK: `description`. ACP: the parent subagent call's
  `rawInput.description` (written by the orchestrating agent, like the SDK's),
  else the marker's `title`, else "Subagent". Cut to 80 characters. The browser renders it with `textContent` only.
- Status mapping. SDK `completed`/`failed`/`stopped` pass through, a
  `TaskUpdated` `killed` becomes `stopped`, and `TaskStarted`/`TaskProgress`
  become `running`. ACP: any child update means `running`. opencode sends no per-child end
  on the main stream, so every running ACP row becomes `completed` when the
  turn ends (`mapper.finish`). opencode keeps the turn open until every child
  has finished (§4.2), so this is when they have all ended; a child that
  failed is not told apart from one that succeeded (§10).
- No error text, summary or timestamp is sent. The browser measures elapsed
  time and silence with its own clock.

## 6. Server changes

### 6.1 Claude SDK (`agent.py` `EventMapper`)

- Add a case for the four task message types, each giving at most one
  `subagent` event, under the §5 rules. A `TaskUpdatedMessage` with no final
  status gives nothing. `tool_id` = the `Agent` `tool_use_id`.
- No `_trace` key: `TraceRecorder` ignores this event type, so the trace is
  unchanged.
- `ClaudeSDKBackend.receive_events` is unchanged. Its `observe` keeps deciding
  when the turn ends.

### 6.2 ACP (`acp_events.py` `ACPEventMapper.map_update`)

For an update carrying `_meta["opencode/child-session"]`:

- `agent_message_chunk`, `agent_thought_chunk` → **dropped**. This fixes the
  §1 leak. They must not open or close the parent's text block.
- `tool_call`, `tool_call_update` → mapped exactly as today. The trace, stored
  blocks and drawer keep them. The resulting event gains `subagent_id` (the
  depth-1 child id). In addition, one `subagent` event is sent: `activity` =
  `kind`, and `tool_uses` + 1 on each new child `tool_call`.
- The first update from a child also sends `{label, status: "running"}`.

For the parent's own tool calls: the mapper records each parent tool call
with `kind: "think"` whose `rawInput` has `agent` and `prompt`, keeping its
`description`. When that call's `tool_call_update` carries
`rawOutput.metadata.sessionID`, the mapper links that session id to the call.
It then sends `subagent {id: sessionID, tool_id: call id, label: description,
status: "running"}` right away, before the child's first update. A child
update whose marker `id` has no link still opens a row, labelled from the
marker's `title`. `mapper.finish` sends `status: "completed"` for every row
still running.

Stale events (built in P1). `_dispatch` clears `self._mapper` as soon as it
reads the `session/prompt` response, and drops `session/update` while
`_mapper` is `None`. `_finish_turn` uses the mapper it was given. Clearing it
in `_finish_turn` was not enough: the read loop can map a late update before
that task runs, and the update then lands after `_TURN_END`, where the next
turn reads it.

### 6.3 Unchanged

- `ConversationRecorder._record` and `TraceRecorder._record` ignore the
  `subagent` type. The extra `subagent_id` key on child tool events is ignored
  by both, and `match_tool_ids` still sees every child tool call. Asserted by
  tests.
- `/api/chat`'s claim, recovery and interrupt flow do not depend on the new
  event.

## 7. Browser state (`app.js`)

- **Per-turn map.** Each turn keeps `subagents: Map<id, {label, status,
  activity, toolUses, toolId, startedAt, lastSeenAt}>`. `send()` creates it.
  The summary line (§8.1) is written, and then the map cleared, **before**
  `send()`'s `finally` sets `turnEl = null`.
- **Merging events.** `handleEvent` case `subagent` merges the event into its
  row and sets `lastSeenAt = now`. An event that only ends a row this turn
  never started (status final, no row yet) is ignored, so a late event from
  the previous turn opens nothing. Any event naming a row's `tool_id`, and on
  ACP any event with a row's `subagent_id`, also refreshes `lastSeenAt`.
- **Ticker.** One `setInterval(1000)` runs while any row is running and
  re-renders the strip's times. It is cleared when the last row finishes and in
  `send()`'s `finally`.
- **Reset.** `resetView` (conversations.js) calls `chatHooks.clearSubagents()`,
  so a recovered or switched view drops the strip.
- **Late events.** Subagent events that arrive after `turn_done` but before the
  stream closes only update rows that already exist.

## 8. UI

### 8.1 Live strip

A status strip sits just above the composer (`admin.html:133`,
`index.html:81`), outside the transcript, so it neither moves nor scrolls
away:

```
⟳ 2 of 3 subagents running · 1m 40s
  ● Read vault brain01      Bash · 6 tools · 1m 40s
  ● Read vault nbs_audit    no activity for 2m 10s
  ✓ Read vault my_life      done in 48s
```

- Shown from the first `subagent` event of a turn while any row is running.
- A row is "quiet" after `SUBAGENT_QUIET_MS` (120 s, set by §9 P0) with no
  event. It then says "no activity for …" in a warning colour. On the Claude
  SDK this comes well before the server's 600 s limit, so the user can choose
  to Stop.
- Failed and stopped rows show their status. The strip never promises an
  answer; only rows are shown.
- When the turn ends (any path: `turn_done`, error, Stop, recovery), the strip
  goes away. If any subagent ran, one line is added at the bottom of the turn,
  for example "3 subagents · 2 done, 1 failed · 3m 12s". Recovery re-renders
  the stored turn, so that line is lost then (v1 limit; §8.3).
- The strip is not a live region. A visually hidden `role="status"` element
  beside it holds only "N of M subagents running", so screen readers hear
  changes in the count and never the ticking times.

### 8.2 Drawer

- A subagent card whose row is running keeps its dot `running`, and a
  `subagent` event sets a `done` dot **back** to `running`. On the SDK,
  `TaskStarted` can arrive after the "launched" result has turned it green.
  When the row ends, the dot becomes `done` or `error`.
- When the turn ends, a card whose row never got a final status (Stop, a
  dropped stream) is set to `error`, so no card is left spinning.
- **Not built in v1:** on ACP, grouping child tool cards (events with
  `subagent_id`) under their subagent's heading. They stay in the drawer's
  list as today; `subagent_id` is sent so the grouping can be added later.

### 8.3 Later, not v1

- Store a `subagents` block with each turn (label, status, duration, tool
  count), so a reopened conversation shows the summary line.
- Store `subagent_id` on child tool blocks, so replay can group them.
- Both need a conversation-store field and a recorder case. Left out until the
  live view has been used.

## 9. Plan

- **P0. Probes, before any feature code. Done 2026-12-19; results in §13.** Run one federated question over two
  vaults on each backend, from a scratch script that drives the backend class
  directly. Record each message's type and its field **names** only, as a
  synthetic fixture. Settle:
  1. whether the SDK sends `TaskStarted` for a foreground `Agent` call or only
     for background ones (if only background, the strip opens a row from the
     `Agent` `tool_call` and closes it on its `tool_result`);
  2. how often `TaskProgress` arrives, which sets `SUBAGENT_QUIET_MS`;
  3. how the ACP parent subagent tool call names its child (title,
     `rawInput`, or nothing), which decides the §6.2 link;
  4. that a child's chunks do reach the parent's answer today, captured as a
     regression fixture.
- **P1. ACP text-leak fix, its own commit. Done 2026-12-19.** `map_update`
  drops child-marked text and thought chunks before its block bookkeeping, and
  still maps child tool calls. `_dispatch` ends the turn when it reads the
  `session/prompt` response (clears `_mapper`), so an update that follows the
  response is dropped instead of being mapped into the next turn. Covered by
  mapper tests and the fake agent's `subagent` and `late` scenarios.
- **P2. Server.** The SDK mapper case; the ACP `subagent` events, the
  `subagent_id` key and the parent link. Unit tests.
- **P3. Browser.** Event handling, the strip, the drawer dot rule, the ACP
  drawer group, the summary line, `clearSubagents`.
- **P4. Check in the real admin console** on both backends through the browser
  preview, with a federated question.

## 10. Risks and open items

- **ACP rows have no separate end.** All ACP rows close together when the
  turn ends, and a failed child shows as completed. opencode's opt-in child
  notifications did not fix this in the probe (§13). A later opencode release
  may change it.
- **opencode marker contract.** `opencode/child-session` is an opencode
  extension read from its bundled code, not a published API. If it changes,
  the strip stays empty on ACP and child chunks may leak again. P1's
  regression test pins the current shape, so an opencode upgrade that changes
  it fails that test.
- **ACP has no turn timeout.** `ACPBackend.receive_events` waits for opencode
  with no limit, so a stuck child keeps the turn open until Stop. The strip
  makes this visible, and the quiet warning applies, but nothing fixes it here.
  A timeout is a separate change.
- **Stop and SDK background tasks.** Stop interrupts the turn, but it may not
  end SDK background tasks. Their late messages fall under the stale-event
  rules in §5 and §7.
- **Event volume.** `TaskProgress` and child tool calls arrive at most once
  per subagent tool call, which is small next to text deltas.
- **Privacy.** Labels come from the orchestrating agent and normally name a
  vault. Tool names and kinds are not corpus text. No subagent text, tool
  input, title, summary or error text is sent in a `subagent` event. Child
  tool cards carry what they carry today.

## 11. Tests

- SDK mapper:
  - each task message gives a `subagent` event;
  - `TaskUpdated` with no `tool_use_id` updates the right row;
  - `killed` becomes `stopped`;
  - a non-final patch gives nothing;
  - an unknown `task_id` is dropped.
- ACP mapper:
  - child chunks are dropped and do not split the parent's text block;
  - a child tool call is still mapped, carries `subagent_id`, and gives a
    `subagent` activity event;
  - depth 2 folds into depth 1;
  - a parent subagent call's `rawOutput.metadata.sessionID` links the row
    and opens it before the child's first update;
  - `finish` closes every running row as completed;
  - no update is mapped after the turn has finished.
- `fake_acp_agent.py`: child-marked updates, including chunks.
- Recorders:
  - a `subagent` event changes neither stored blocks nor trace events;
  - child tool spans are still matched by `match_tool_ids`.
- Transport harness (fake timers, including `setInterval`):
  - the strip appears, updates and disappears on `turn_done`, error, Stop and
    recovery;
  - the quiet warning appears after `SUBAGENT_QUIET_MS`;
  - the summary line is written before `turnEl` is cleared;
  - no interval outlives a turn;
  - a `subagent` event sets a done dot back to running;
  - an end-only event for an unknown row is ignored;
  - labels are rendered as text, not HTML.

## 12. Review changes (2026-12-19)

The first draft turned on opencode's `child-session-updates` capability. The
review showed that this would remove child tool calls from the main stream,
losing trace span matching and stored tool blocks (§4.2). This version keeps
that capability off and reads the existing `opencode/child-session` marker
instead. The review also confirmed the ACP text leak (§1), which is now its own
fix (§9 P1). Other changes from the review:

- the SDK id rule for `TaskUpdatedMessage`, which carries no `tool_use_id`;
- a `subagent` event can set a done dot back to running;
- stale events from a previous turn are dropped (§6.2, §7);
- no dead `_trace` key on the `subagent` event;
- no error text is forwarded;
- the order of the summary line.

## 13. Probe results (2026-12-19)

One federated question, from `my_master_index` to its one enlisted vault, on
each backend. A scratch script drove the backend class directly and recorded
message types, field names, counts and timings only: no text, titles, inputs or
ids. One run per backend, so the timings are examples, not limits.

**Claude SDK** (25 s, one subagent).

1. A foreground `Agent` call gets the full set: `TaskStarted` with the
   `Agent` `tool_use_id` (0.0 s after the call), one `TaskProgress` per
   subagent tool call (three, 1.2–3 s apart, `last_tool_name` `Skill`, `Bash`,
   `Bash`), then `TaskUpdated` (`patch` keys `end_time`, `status`; no
   `tool_use_id`) and `TaskNotification` together. So no fallback to the tool
   call is needed. The row closes once; the second final message is ignored.
2. There was one `ResultMessage`, after the task ended, so this run did not
   hit the interim-result case the backend handles.
3. Progress arrives once per subagent tool call. A subagent waiting on one
   long query sends nothing for as long as that query runs. So 120 s for
   `SUBAGENT_QUIET_MS` stays the default, as a warning, not an error.

**opencode, flag off (today's setup)** (46 s, one subagent, 41 child updates).

4. Every child update arrived on the main stream with the marker
   (`id`, `parentID`, `depth`, `title`; depth 1).
5. **The leak is real.** 16 child thought chunks (1,289 characters) and 2 child
   message chunks (130 characters) were mapped as the parent's own text and
   thinking. P1 stands.
6. The parent subagent call (`kind: "think"`) completed 0.1 s after it
   started, with `rawOutput.metadata` keys `sessionID`, `status`, `truncated`.
   The child ran on for 10 s. `metadata.sessionID` names the child; the
   call's title does not. This replaced the §6.2 link rule and the ACP end rule
   in §5.
7. The turn stayed open until well after the child's last update, as §4.2 says.

**opencode, flag on** (16 s, one subagent).

8. Child updates moved to `opencode/session/child_update` notifications (no
   `id`, so notifications, not requests), and none stayed on the main stream.
   Statuses seen: `created` and `running` only. No end status arrived before
   the turn ended. With the trace and stored-turn cost in §4.2, this confirms
   keeping the flag off.

## 14. Build notes (2026-12-19)

Built as §5-§8 say, with these changes from an independent review of the
code:

- **SDK rows only for `Agent` calls.** The SDK also sends task messages for
  background Bash and Monitor tasks. `EventMapper` opens a row only for a
  `tool_use_id` it saw as an `Agent` (or `Task`) call this turn, which also
  drops a late task message from an earlier turn.
- **ACP link in either order.** If a child speaks before its launch call
  reports the session id, the row opens from the marker; the launch then adds
  its card and label to that row, keeping its status.
- **Every subagent event keeps its row alive**, `tool_call_update` included.
- **The summary line is written even when the turn has no text** (`ensureTurn`).

Known, not changed: `ConversationRecorder` and `TraceRecorder` still treat a
child's `tool_call`/`tool_result` as they treat the parent's, so a child tool
call flushes the parent's text buffer and a child result resets the stored
answer. This predates the change and matters only if the parent writes text
while a child runs, which opencode does not do (it waits for the child).

Checked live in the admin console on both backends (one federated question
each): the strip, its counts and times, the drawer dot and the summary line.

# Federated UI Stream Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ensure a federated Claude SDK answer renders in the original admin-console turn even when background Agent task lifecycle events are delayed.

**Architecture:** The Claude SDK backend remains the source of truth for stream completion: it retains interim results while Agent work is pending and emits exactly one final `turn_done` for the resumed answer. The browser records whether that final event arrived; only after a clean SSE end without it does it make one bounded GET of the current conversation and render the matching persisted completed turn.

**Tech Stack:** Python 3.14, Claude Agent SDK, FastAPI SSE, pytest, vanilla browser JavaScript.

---

### Task 1: Specify and test delayed Agent lifecycle completion

**Files:**
- Modify: `test/test_webui_session_resume.py:313-416`
- Modify: `artmind/webui/backends/claude_sdk.py:127-200`

- [ ] **Step 1: Write the failing lifecycle test for the observed ordering**

  Add a test where Agent calls arrive, an interim result arrives before task
  notifications, task starts/completions arrive later, a post-completion status
  result arrives, and a final result follows:

  ```python
  async def test_delayed_agent_tasks_hold_status_until_resumed_answer(fake_sdk):
      backend = claude_sdk.ClaudeSDKBackend()
      backend._client.messages = [
          _agent_call("a"), _agent_call("b"), _result(num_turns=1),
          _task_started("t-a"), _task_started("t-b"),
          _agent_done("a", "t-a"), _agent_done("b", "t-b"),
          _result(num_turns=2), _result(num_turns=3),
      ]
      done = [e for e in await _events(backend) if e["type"] == "turn_done"]
      assert [e["turns"] for e in done] == [3]
  ```

- [ ] **Step 2: Run the new test to verify the unprotected ordering fails**

  Run:

  ```bash
  uv run --offline --group dev pytest -q test/test_webui_session_resume.py -k delayed_agent_tasks
  ```

  Expected: failure if the first status result is emitted as final.

- [ ] **Step 3: Implement the bounded backend state transitions**

  In `receive_events`, track `Agent` tool-call ids before their task-start
  notifications, retain a result while either known task ids or Agent ids are
  pending, and retain one status result after the final task completion:

  ```python
  if isinstance(message, ResultMessage):
      if pending or background_agents:
          held = events
          awaiting_background_followup = True
          continue
      if awaiting_background_followup:
          held = events
          awaiting_background_followup = False
          continue
      yield from events
      return
  ```

  Clear an Agent id only from its linked task notification; retain the current
  idle and follow-up grace timeout behavior that emits `held` on loss.

- [ ] **Step 4: Run all backend lifecycle tests**

  Run:

  ```bash
  uv run --offline --group dev pytest -q test/test_webui_session_resume.py
  ```

  Expected: all tests pass, including normal no-task immediate completion and
  lost-task timeout fallback.

- [ ] **Step 5: Commit the backend lifecycle change**

  ```bash
  git add artmind/webui/backends/claude_sdk.py test/test_webui_session_resume.py
  git commit -m "fix(webui): hold federated status results for final answer"
  ```

### Task 2: Add one-time persisted-turn recovery to the browser transport

**Files:**
- Modify: `artmind/webui/static/app.js:425-495`
- Modify: `test/test_webui_app.py:166-176`

- [ ] **Step 1: Write a browser transport test fixture for a clean stream without `turn_done`**

  Add a test harness that stubs `fetch`, `Response.body.getReader`, and the
  conversation GET. Assert the browser requests `/api/conversations/<id>` once,
  only after the chat stream ends without `turn_done`, and renders the completed
  matching turn rather than sending another chat request.

  ```javascript
  assert.equal(fetchCalls[0].url, "/api/chat");
  assert.equal(fetchCalls[1].url, "/api/conversations/tab-1");
  assert.equal(fetchCalls.length, 2);
  assert.match(chat.textContent, /29 silver tokens/);
  ```

- [ ] **Step 2: Run the browser transport test to verify it fails before recovery exists**

  Run the repository’s JavaScript test command for the selected harness. If no
  browser harness exists, add the smallest Vitest-compatible test alongside the
  static script and run it with the package’s existing test command.

  Expected: failure because `streamTurn` does not request the conversation after
  an incomplete clean stream.

- [ ] **Step 3: Add a bounded `recoverIncompleteTurn` helper**

  In `app.js`, have `streamTurn` return whether it saw a `turn_done` event. Add
  an async helper that captures the current `conversationId` and sent prompt,
  makes exactly one GET to `/api/conversations/${encodeURIComponent(id)}`, and
  only calls the existing `renderTurns(data.turns)` when all are true:

  ```javascript
  id === conversationId &&
  latest?.status === "done" &&
  latest?.user_text === prompt
  ```

  Call it only after a normal `streamTurn` return reporting no final event. Do
  not call it after an exception, abort, completed stream, or a changed
  conversation id.

- [ ] **Step 4: Add negative browser recovery tests**

  Cover all three no-recovery cases:

  ```javascript
  // `turn_done` was delivered: no GET /api/conversations
  // AbortError / failed stream: no GET /api/conversations
  // GET returns another prompt or the user switched conversations: no render
  ```

- [ ] **Step 5: Run JavaScript and route tests**

  Run the selected browser test command and:

  ```bash
  uv run --offline --group dev pytest -q test/test_webui_app.py
  ```

  Expected: all pass; existing SSE payload and conversation route behavior is
  unchanged.

- [ ] **Step 6: Commit the browser recovery change**

  ```bash
  git add artmind/webui/static/app.js test/test_webui_app.py <browser-test-path>
  git commit -m "fix(webui): recover a completed turn after incomplete stream"
  ```

### Task 3: Run focused integration validation and update the design record

**Files:**
- Modify: `docs/superpowers/specs/2026-12-19-federated-ui-stream-recovery-design.md`

- [ ] **Step 1: Run the focused server suite**

  ```bash
  uv run --offline --group dev pytest -q \
    test/test_webui_session_resume.py \
    test/test_webui_app.py \
    test/test_federated_contract.py \
    test/test_config_inheritance.py \
    test/test_vault_registry.py
  ```

  Expected: all pass.

- [ ] **Step 2: Check formatting and repository scope**

  ```bash
  git diff --check
  git status --short
  ```

  Expected: no whitespace errors; do not stage unrelated work, including
  `p9-vocab-review-banking.md` if it remains untracked.

- [ ] **Step 3: Record validation in the design document**

  Append a short `## Validation` section that names the offline tests run and
  states that no hosted fixture or real-vault call was made.

- [ ] **Step 4: Commit the validation record**

  ```bash
  git add docs/superpowers/specs/2026-12-19-federated-ui-stream-recovery-design.md
  git commit -m "docs: record federated stream recovery validation"
  ```

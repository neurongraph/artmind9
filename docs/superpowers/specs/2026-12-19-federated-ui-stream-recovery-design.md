# Federated UI Stream Recovery Design

## Problem

In the admin console, a Claude SDK turn that launches federated `Agent` readers
can emit an interim status result before all readers finish. The backend records
the eventual resumed answer in the conversation store, but the original browser
stream can close before that answer reaches the page. The answer then appears
only when the user sends another message or reopens the conversation.

The synthetic fixture demonstrated this failure without exposing real-vault
content: the persisted first turn contained the A and B answers, while its live
trace ended at an earlier "still running" status response.

## Goals

- Deliver the resumed final answer in the original browser turn.
- Never require a second user message to reveal a persisted completed answer.
- Preserve the current single active-turn claim and the stored conversation as
  the durable record.
- Cover the lifecycle and the browser recovery path with offline tests only.

## Non-goals

- Change federation routing, sub-agent prompts, citations, or answer content.
- Poll for sub-agent progress or issue another model request.
- Re-run the hosted synthetic rehearsal as part of this fix.

## Design

### Backend lifecycle

`ClaudeSDKBackend.receive_events()` owns the meaning of a Claude SDK result. An
`Agent` tool-use frame marks background work pending immediately, even if its
task-start notification arrives after an interim `ResultMessage`. A result
received while background work is pending is retained but does not emit
`turn_done`.

After the background task completion notifications, the first status result is
also retained; the next resumed result emits the sole `turn_done` for the
browser turn. A normal non-federated result remains final immediately. Existing
idle and follow-up grace timeouts retain the last held result as their bounded
fallback, so a lost SDK completion cannot leave a conversation claimed forever.

### Browser reconciliation guard

`app.js` tracks whether the current SSE stream delivered `turn_done`. When a
stream ends normally without one, it makes one GET request for the active
conversation only. If its latest stored turn is complete and corresponds to the
prompt just sent, the UI replaces the incomplete live rendering with the stored
turn rendering. It does not retry after an error, does not poll, and does not
make a second chat request.

The existing conversation renderer remains the sole renderer of stored turn
blocks. The recovery route therefore uses the same sanitisation and provenance
rendering as reopening a conversation, rather than parsing server-side answer
text in the transport code.

### Failure behavior

- A stream with `turn_done`: no reconciliation request.
- A stream error or cancellation: show the existing connection/error notice;
  do not claim a server result was delivered.
- A clean stream end with no completed stored matching turn: retain the live
  interim output and show no duplicate answer.
- A stale response after a new conversation or new turn: ignore it using the
  existing conversation/open sequence guards.

## Test contract

1. Claude SDK lifecycle tests model delayed `Agent` task registration,
   completion, an interim status result, and a resumed final result; exactly one
   `turn_done` is emitted and it belongs to the resumed result.
2. Normal SDK turns still end at their first result.
3. Browser transport tests assert that a turn ending without `turn_done` fetches
   the active conversation once and renders a matching completed final turn.
4. Browser transport tests assert no reconciliation after a delivered
   `turn_done`, an aborted/error stream, or a stale conversation response.

## Acceptance criteria

The prior synthetic failure sequence can be represented entirely by test
events: an interim federated status is not final, the final result reaches the
same SSE response, and the browser has a bounded recovery path if it does not.
No additional provider call, vault query, or background poll is performed.

## Validation

Focused offline validation ran:

- `node --test test/webui_app_transport.test.js`
- `uv run --offline --group dev pytest -q test/test_webui_app.py test/test_webui_session_resume.py test/test_conversations_api.py`

These checks made no hosted-fixture call and no real-vault or provider call.

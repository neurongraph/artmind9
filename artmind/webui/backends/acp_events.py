"""Maps ACP ``session/update`` notifications onto UI event dicts.

Stateful: ACP streams untyped chunk sequences with no block-stop marker, so
the mapper tracks which block kind (text/thinking) is open and emits
``block_done`` on transitions and at end of turn — ``app.js`` finalizes
markdown rendering on ``block_done``. Create one per turn.

Unknown update variants (``plan``, ``current_mode_update``, future additions)
are ignored: ACP agents may emit variants newer than this client.

A subagent's (opencode child session's) text and thought chunks are dropped;
its tool calls are mapped like the parent's, tagged with ``subagent_id``, and
never close the parent's open block. Each child update also sends one
``subagent`` row event (spec 2026-12-19 subagent activity §5, §6.2): names,
kinds and counts only. opencode sends no per-child end on this stream, so
``finish`` closes every running row.
"""

import json
from typing import Any

from artmind.webui.backends.base import UIEvent, clip, subagent_event

# opencode runs a subagent as a child session. Unless the client opts in to
# separate child notifications (artmind does not: those would take the child's
# tool calls out of traces and stored turns), it sends the child's updates on
# this stream, each marked with this _meta key.
CHILD_SESSION_META = "opencode/child-session"

_CHUNK_KINDS = {
    "agent_message_chunk": ("text", "text_delta"),
    "agent_thought_chunk": ("thinking", "thinking_delta"),
}


def _content_text(content: Any) -> str:
    """Extract plain text from an ACP ContentBlock, clipping non-text shapes."""
    if isinstance(content, dict) and content.get("type") == "text":
        return content.get("text", "")
    return clip(content)


def _tool_output(update: dict[str, Any], *, clipped: bool = True) -> str:
    """Best-effort text from a tool_call_update's content or rawOutput."""
    finish = clip if clipped else (lambda v: v if isinstance(v, str) else json.dumps(v, default=str))
    parts = []
    for item in update.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "content":
            parts.append(_content_text(item.get("content")))
        elif isinstance(item, dict) and item.get("type") == "diff":
            parts.append(f"[diff] {item.get('path', '')}")
    if parts:
        return finish("\n".join(parts))
    if "rawOutput" in update:
        return finish(update["rawOutput"])
    return ""


def child_session(update: dict[str, Any]) -> dict | None:
    """The opencode child-session marker on an update, if it is a subagent's."""
    meta = update.get("_meta")
    marker = meta.get(CHILD_SESSION_META) if isinstance(meta, dict) else None
    return marker if isinstance(marker, dict) else None


def _usage(raw: Any) -> dict:
    """Token usage from a session/prompt result's `usage` (ACP draft: inputTokens/outputTokens), if any."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for src, dst in (("inputTokens", "input_tokens"), ("outputTokens", "output_tokens"),
                     ("cachedReadTokens", "cache_read_input_tokens"),
                     ("cachedWriteTokens", "cache_creation_input_tokens")):
        if isinstance(raw.get(src), int):
            out[dst] = raw[src]
    return out


def _launch_input(raw: Any) -> bool:
    """A parent tool call that starts a subagent (opencode's `task` tool)."""
    return isinstance(raw, dict) and isinstance(raw.get("agent"), str) and "prompt" in raw


def _launched_session(update: dict[str, Any]) -> str | None:
    """The child session id a completed launch call reports."""
    output = update.get("rawOutput")
    metadata = output.get("metadata") if isinstance(output, dict) else None
    session = metadata.get("sessionID") if isinstance(metadata, dict) else None
    return session if isinstance(session, str) and session else None


# How a turn's stop reason closes the rows still running when it ends.
_FINISH_STATUS = {"cancelled": "stopped", "error": "failed"}


class ACPEventMapper:
    def __init__(self, capture: bool = False) -> None:
        self._open_block: str | None = None
        self._capture = capture
        self._launches: dict[str, str | None] = {}  # launch call id -> its description
        self._ancestor: dict[str, str] = {}  # child session id -> its depth-1 row id
        self._rows: dict[str, dict[str, Any]] = {}  # row id -> {tool_uses, open}

    def _flush_block(self) -> list[UIEvent]:
        if self._open_block is None:
            return []
        block, self._open_block = self._open_block, None
        return [{"type": "block_done", "block": block}]

    def map_update(self, update: dict[str, Any]) -> list[UIEvent]:
        kind = update.get("sessionUpdate")
        marker = child_session(update)
        opened: list[UIEvent] = []
        row = self._child_row(marker, opened) if marker is not None else None
        if kind in _CHUNK_KINDS and marker is not None:
            # A subagent's own text and thinking: never the parent's answer.
            # Dropped before the block bookkeeping, so it neither opens nor
            # closes the parent's block. It only marks its row alive.
            if row is None:
                return []
            return opened or [subagent_event(row, tool_id=None, status="running")]
        if kind in _CHUNK_KINDS:
            block, event_type = _CHUNK_KINDS[kind]
            events = [] if self._open_block == block else self._flush_block()
            self._open_block = block
            events.append(
                {"type": event_type, "text": _content_text(update.get("content"))}
            )
            return events

        # A child's tool calls never close the parent's open block.
        events = list(opened) if marker is not None else self._flush_block()
        if kind == "tool_call":
            event: UIEvent = {
                "type": "tool_call",
                "id": update.get("toolCallId", ""),
                "name": update.get("title") or update.get("kind") or "tool",
                "input": clip(update.get("rawInput", {})),
            }
            if self._capture:
                event["_trace"] = {"input": update.get("rawInput", {})}
            events.append(event)
        elif kind == "tool_call_update":
            status = update.get("status")
            if status == "in_progress" and "rawInput" in update:
                # opencode's ACP lifecycle stages tool calls: the opening
                # ``tool_call`` notification often carries only a placeholder
                # ``rawInput`` (e.g. ``{"cwd": ...}`` for bash) before the real
                # arguments resolve; this update is where the real command
                # shows up, so patch the already-rendered trace card.
                event = {
                    "type": "tool_call_update",
                    "id": update.get("toolCallId", ""),
                    "name": update.get("title") or update.get("kind") or "tool",
                    "input": clip(update["rawInput"]),
                }
                if self._capture:
                    event["_trace"] = {"input": update["rawInput"]}
                events.append(event)
                if marker is None and _launch_input(update["rawInput"]):
                    description = update["rawInput"].get("description")
                    self._launches[event["id"]] = description if isinstance(description, str) else None
            elif status in ("completed", "failed"):
                content = _tool_output(update)
                if status == "failed":
                    content = f"[failed] {content}".rstrip()
                event = {
                    "type": "tool_result",
                    "tool_id": update.get("toolCallId", ""),
                    "content": content,
                }
                if self._capture:
                    raw = _tool_output(update, clipped=False)
                    event["_trace"] = {"content": f"[failed] {raw}".rstrip() if status == "failed" else raw}
                events.append(event)
                call_id = event["tool_id"]
                session = _launched_session(update) if call_id in self._launches else None
                if session is not None:
                    # "completed" here means launched, not finished (probe §13):
                    # the row stays running until the turn ends.
                    events.extend(self._open_row(session, tool_id=call_id,
                                                 label=self._launches.pop(call_id)))
        if row is not None:
            for event in events:
                if event["type"] in ("tool_call", "tool_call_update", "tool_result"):
                    event["subagent_id"] = row
            if kind == "tool_call":
                self._rows[row]["tool_uses"] += 1
                events.append(subagent_event(row, tool_id=None, status="running",
                                             activity=update.get("kind") or None,
                                             tool_uses=self._rows[row]["tool_uses"]))
        return events

    def _open_row(self, row_id: str, *, tool_id: str | None, label: str | None) -> list[UIEvent]:
        """Start a row, once. A launch reported after the child already
        spoke links the existing row instead: its card and label, status kept."""
        if row_id in self._rows:
            if tool_id is None:
                return []
            return [subagent_event(row_id, tool_id=tool_id, label=label)]
        self._rows[row_id] = {"tool_uses": 0, "open": True}
        self._ancestor[row_id] = row_id
        return [subagent_event(row_id, tool_id=tool_id, label=label or "Subagent", status="running")]

    def _child_row(self, marker: dict[str, Any], opened: list[UIEvent]) -> str | None:
        """The depth-1 row a child update belongs to. A new depth-1 child opens
        its row, adding the event to ``opened``."""
        child_id = marker.get("id")
        if not isinstance(child_id, str) or not child_id:
            return None
        if child_id in self._ancestor:
            return self._ancestor[child_id]
        depth = marker.get("depth")
        if depth == 1 or depth is None:
            title = marker.get("title")
            opened.extend(self._open_row(child_id, tool_id=None,
                                         label=title if isinstance(title, str) else None))
            return child_id
        parent = self._ancestor.get(marker.get("parentID"))
        if parent is None:
            return None  # a nested child whose ancestor this turn never saw
        self._ancestor[child_id] = parent
        return parent

    def finish(self, stop_reason: str, duration_s: float, model: str | None = None,
               usage: dict | None = None) -> list[UIEvent]:
        """End-of-turn events once the session/prompt response resolves."""
        events = self._flush_block()
        if stop_reason == "refusal":
            events.append({"type": "error", "message": "The agent refused the request."})
        done: UIEvent = {
            "type": "turn_done",
            "turns": 1,
            "duration_s": round(duration_s, 1),
            "cost": None,  # ACP carries no cost
        }
        if self._capture:
            done["_trace"] = {"model": model, "usage": _usage(usage)}
        # opencode holds the turn open until every child has ended, so the
        # rows still running end now (spec §5: a failed child is not told
        # apart from one that succeeded).
        status = _FINISH_STATUS.get(stop_reason, "completed")
        for row_id, row in self._rows.items():
            if row["open"]:
                row["open"] = False
                events.append(subagent_event(row_id, tool_id=None, status=status))
        events.append(done)
        return events

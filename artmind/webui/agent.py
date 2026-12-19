"""Agent configuration and SDK→UI event mapping for the chat web UI.

The chat agent must NOT inherit the repo's developer environment (CLAUDE.md
graphify rules, enforcement hooks): it serves end-user Q&A, not coding. So we
enable only the artmind skills instead of loading all project settings.
"""

import os
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookMatcher,
    ResultMessage,
    StreamEvent,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from artmind.webui.backends.base import TRACE_CLIP, clip, subagent_event
from artmind.webui.profiles import AgentProfile, QA_PROFILE
from artmind.webui.tool_gate import (
    DENIED_TOOLS,
    denial_message,
    is_allowed_bash,
    is_allowed_skill_read,
    is_allowed_tool_result_read,
    rewrite_cd_command,
)
from paths import ARTMIND_AGENT_CWD, ARTMIND_HOME, PACKAGE_SKILLS_DIR

# The chat agent runs from the clean run folder (config + skills + schemas +
# logs) — not the source checkout. Its `.claude/skills/` is discovered via the
# default "project" setting source; the corpus and source tree are not present.
RUN_FOLDER = ARTMIND_HOME

# Read is allowed only inside these roots -- skill reference files are
# package assets, not vault content (docs/superpowers/specs/2026-10-02-graph-
# hierarchy-traversal-design.md §4). `RUN_FOLDER` is read fresh at hook-call
# time via a closure (not captured here) so a test can monkeypatch either
# name after import.

__all__ = ["RUN_FOLDER", "TRACE_CLIP", "clip", "agent_options", "EventMapper"]


def _budget_env(env: dict[str, str] | None) -> dict[str, str]:
    """Bounded-output margin (spec 2026-11-05-bounded-output-design.md §8).

    Defaults only: an explicit value in ``env`` or the operator's environment wins.

    Also carries the marker naming the keys this process loaded from config
    files (``paths.config_keys_marker``): the SDK merges ``env`` onto the
    inherited environment, and an ``artmind`` the agent runs after a ``cd``
    into another vault must load that vault's config, not inherit this one's.
    """
    from paths import config_keys_marker

    out = {**config_keys_marker(exclude=env or ()), **(env or {})}
    for key, value in (("BASH_MAX_OUTPUT_LENGTH", "40000"), ("ARTMIND_OUTPUT_BUDGET", "24000")):
        if key not in out and key not in os.environ:
            out[key] = value
    return out


def agent_options(
    profile: AgentProfile = QA_PROFILE,
    resume: str | None = None,
    *,
    mcp_servers: dict[str, Any] | None = None,
    allowed_tools: list[str] | None = None,
    model: str | None = None,
    fallback_model: str | None = None,
    env: dict[str, str] | None = None,
    trace_binder: Any = None,
) -> ClaudeAgentOptions:
    """Build the SDK options for a chat session.

    ``resume`` (A7 / ADR 0007): when set, the SDK resumes that prior session id
    so the conversation context survives a session refresh — the mechanism that
    lets a freshly-authored skill be picked up (skills are read only at
    session start) without losing the thread. ``fork_session`` is left at its
    default (False) so the resumed turn continues the same session id in place
    rather than branching a new one.

    ``mcp_servers`` / ``allowed_tools`` (generic in-process-tool passthrough):
    a front-end app (e.g. the canvas) may register an in-process SDK MCP server
    so the agent can call app-specific tools. Both default to ``None`` — a
    plain chat session adds nothing. ``allowed_tools`` is additive: under
    ``bypassPermissions`` every tool is already permitted, so naming the MCP
    tool here auto-approves it without narrowing the skill toolset.

    ``model`` / ``fallback_model``: left ``None`` by default, which means "the
    ``claude`` CLI's own default" — normally fine, but it can resolve to a
    model alias your account/endpoint doesn't have access to (see
    ``ARTMIND_SDK_MODEL`` in ``backends/__init__.py``), so both are exposed
    for an operator to pin explicitly.

    ``env``: extra env vars merged onto the spawned ``claude`` CLI's inherited
    process env (overriding it key-for-key — see the SDK's subprocess
    transport). Used for ``ARTMIND_SDK_BASE_URL`` (see ``backends/__init__.py``)
    to point the CLI at a custom endpoint without disturbing the process-wide
    ``ANTHROPIC_BASE_URL`` the KG pipeline also reads.

    **The grounding gate** (``docs/vault.md``): the agent's ``cwd`` is now the
    user's vault, so an ungated agent can answer by reading documents directly
    instead of through ``artmind query`` — silently losing supersession,
    materialised conflicts and chunk-level provenance. When
    ``profile.filesystem_access`` is False, this hard-disallows ``Grep``,
    ``Glob`` and ``NotebookRead`` (``artmind.webui.tool_gate.DENIED_TOOLS``
    minus ``Read``) and installs two ``PreToolUse`` hooks:

    - matched to ``Bash``, narrowing it to a single ``artmind …`` invocation,
      denying anything else with a message naming the query command to use
      instead;
    - matched to ``Read``, allowing it only when
      ``tool_gate.is_allowed_skill_read`` says the realpath'd target falls
      inside ``PACKAGE_SKILLS_DIR`` or ``RUN_FOLDER / ".claude" / "skills"`` —
      skill reference files are package assets, not vault content, so this is
      a narrow carve-out rather than a reopening of the gate (docs/superpowers/
      specs/2026-10-02-graph-hierarchy-traversal-design.md §4).

    Both are hooks and deliberately *not* a ``can_use_tool`` callback — see
    ``tool_gate.py``'s module docstring for why. Every other tool — including
    in-process MCP tools a front-end registers via ``mcp_servers`` — passes
    through untouched. An operator surface sets ``filesystem_access=True`` and
    gets neither restriction (no hooks at all), since inspecting a failed
    conversion or reading a log is legitimately its job. See ``tool_gate.py``
    for the reasoning behind the predicates themselves.

    Each ``HookMatcher`` registration is what scopes its hook to that one tool
    in the first place, so each callback ought to only ever see that tool. Both
    callbacks still check ``tool_name`` themselves and allow anything else,
    purely as defense-in-depth: live, authenticated verification that the CLI
    honours the matcher wasn't possible from this checkout's dev sandbox, so
    the redundant check stays rather than assuming.
    """
    denied_tools: list[str] = []
    hooks: dict[str, list[HookMatcher]] = {}
    if not profile.filesystem_access:
        # Read is carved out of the hard-denied set: it is gated by path via
        # the PreToolUse hook below instead. Grep/Glob/NotebookRead have no
        # such carve-out and stay hard-denied.
        denied_tools = [t for t in DENIED_TOOLS if t != "Read"]

        async def gate(input_data, tool_use_id, context):  # noqa: ANN001
            if input_data.get("tool_name") != "Bash":
                # Defense-in-depth only -- see the docstring above.
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                    }
                }
            command = (input_data.get("tool_input") or {}).get("command", "")
            rewritten = rewrite_cd_command(command, [RUN_FOLDER, ARTMIND_AGENT_CWD], cwd=RUN_FOLDER)
            if is_allowed_bash(command):
                decision, reason = "allow", None
                stamped = trace_binder.stamp(input_data, command) if trace_binder else command
                if stamped != command:
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "allow",
                            "updatedInput": {**(input_data.get("tool_input") or {}), "command": stamped},
                        }
                    }
            elif rewritten is not None:
                # `cd <cwd|vault> && artmind ...`: run the bare command instead.
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "updatedInput": {
                            **(input_data.get("tool_input") or {}),
                            "command": trace_binder.stamp(input_data, rewritten) if trace_binder else rewritten,
                        },
                    }
                }
            else:
                decision, reason = "deny", denial_message(command)
            output: dict[str, Any] = {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
            }
            if reason is not None:
                output["permissionDecisionReason"] = reason
            return {"hookSpecificOutput": output}

        async def read_gate(input_data, tool_use_id, context):  # noqa: ANN001
            if input_data.get("tool_name") != "Read":
                # Defense-in-depth only -- see the docstring above.
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                    }
                }
            file_path = (input_data.get("tool_input") or {}).get("file_path", "")
            skill_roots = [PACKAGE_SKILLS_DIR, RUN_FOLDER / ".claude" / "skills"]
            if is_allowed_skill_read(file_path, skill_roots) or is_allowed_tool_result_read(
                file_path, RUN_FOLDER
            ):
                decision, reason = "allow", None
            else:
                decision = "deny"
                reason = (
                    "Filesystem access is disabled on this surface: only skill "
                    "reference files may be read directly.\n"
                    f"Refused: {file_path}\n"
                    "Use `artmind query vector-text --shape brief --domain <d> \"<question>\"` to "
                    "search document text instead."
                )
            output = {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
            }
            if reason is not None:
                output["permissionDecisionReason"] = reason
            return {"hookSpecificOutput": output}

        hooks = {
            "PreToolUse": [
                HookMatcher(matcher="Bash", hooks=[gate]),
                HookMatcher(matcher="Read", hooks=[read_gate]),
            ]
        }

    if trace_binder is not None:
        # Sub-agents keep their starting turn's trace id (subagent_trace.py).
        hooks.setdefault("SubagentStart", []).append(HookMatcher(hooks=[trace_binder.on_subagent_start]))
        if profile.filesystem_access:  # no grounding gate to stamp inside
            hooks.setdefault("PreToolUse", []).append(HookMatcher(matcher="Bash", hooks=[trace_binder.on_bash]))

    return ClaudeAgentOptions(
        cwd=str(RUN_FOLDER),
        skills=list(profile.skills),
        system_prompt={
            "type": "preset",
            "preset": "claude_code",
            "append": profile.system_append,
        },
        env=_budget_env(env),
        permission_mode="bypassPermissions",
        thinking={"type": "enabled", "budget_tokens": 8000, "display": "summarized"},
        include_partial_messages=True,
        resume=resume,
        mcp_servers=mcp_servers or {},
        allowed_tools=allowed_tools or [],
        disallowed_tools=denied_tools,
        hooks=hooks or None,
        model=model,
        fallback_model=fallback_model,
    )


_PERSISTED_MARKER = "<persisted-output>"


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in content)
    return str(content or "")


# TaskUpdated reports the raw `killed`; the CLI maps it to `stopped` only in
# its task_notification. Other values not listed here are not final.
_TASK_FINAL_STATUS = {"completed": "completed", "failed": "failed", "stopped": "stopped",
                      "killed": "stopped"}


class EventMapper:
    """Maps one turn's SDK messages onto UI event dicts.

    Stateful: ``content_block_stop`` events only carry an index, so block
    types are remembered from ``content_block_start``. Create one per turn.
    """

    def __init__(self, capture: bool = False) -> None:
        self._block_types: dict[int, str] = {}
        # Query-trace capture (spec 2026-10-11 §5.1): add a private `_trace`
        # key with the unclipped data; TraceRecorder strips it before SSE.
        self._capture = capture
        self._model: str | None = None
        # Subagent rows: task_id -> the Agent call's tool_use_id (TaskUpdated
        # carries no tool_use_id), and the rows already closed.
        self._task_rows: dict[str, str] = {}
        self._closed_rows: set[str] = set()
        # Agent calls seen this turn: only their tasks are subagents (the SDK
        # also sends task messages for background Bash and Monitor).
        self._agent_calls: set[str] = set()

    def map(self, message: Any) -> list[dict[str, Any]]:
        if isinstance(message, (TaskStartedMessage, TaskProgressMessage,
                                TaskNotificationMessage, TaskUpdatedMessage)):
            return self._map_task(message)
        if isinstance(message, StreamEvent):
            return self._map_stream_event(message)
        if isinstance(message, AssistantMessage):
            # Normal text/thinking content already arrived via stream deltas.
            # A synthetic error response (e.g. auth failure) bypasses streaming
            # entirely, so its text is only ever available here.
            self._model = message.model or self._model
            events: list[dict[str, Any]] = []
            if message.error:
                text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
                events.append({"type": "error", "message": text or message.error})
            for b in message.content:
                if isinstance(b, ToolUseBlock):
                    if b.name in ("Agent", "Task"):
                        self._agent_calls.add(b.id)
                    event = {"type": "tool_call", "id": b.id, "name": b.name, "input": clip(b.input)}
                    if self._capture:
                        event["_trace"] = {"input": b.input, "parent_tool_id": message.parent_tool_use_id}
                    events.append(event)
            return events
        if isinstance(message, UserMessage):
            content = message.content if isinstance(message.content, list) else []
            events = []
            for b in content:
                if isinstance(b, ToolResultBlock):
                    event = {"type": "tool_result", "tool_id": b.tool_use_id, "content": clip(b.content)}
                    if _PERSISTED_MARKER in _text_of(b.content):
                        event["persisted"] = True
                    if self._capture:
                        event["_trace"] = {"content": b.content, "parent_tool_id": message.parent_tool_use_id}
                    events.append(event)
            return events
        if isinstance(message, ResultMessage):
            event = {
                "type": "turn_done",
                "turns": message.num_turns,
                "duration_s": round(message.duration_ms / 1000, 1),
                "cost": message.total_cost_usd,
            }
            if self._capture:
                event["_trace"] = {"usage": message.usage, "model": self._model, "result": message.result}
            return [event]
        return []

    def _map_task(self, message: Any) -> list[dict[str, Any]]:
        """A subagent's start, progress or end, as a `subagent` row event."""
        task_id = getattr(message, "task_id", None)
        tool_id = getattr(message, "tool_use_id", None) or self._task_rows.get(task_id)
        if not tool_id:
            return []  # no row to attach it to
        if tool_id not in self._agent_calls:
            return []  # a background Bash or Monitor task, or another turn's
        if task_id:
            self._task_rows[task_id] = tool_id
        if tool_id in self._closed_rows:
            return []  # TaskUpdated and TaskNotification both end a task
        usage = getattr(message, "usage", None) or {}
        tool_uses = usage.get("tool_uses") if isinstance(usage, dict) else None
        if isinstance(message, TaskStartedMessage):
            return [subagent_event(tool_id, tool_id=tool_id, label=message.description, status="running")]
        if isinstance(message, TaskProgressMessage):
            return [subagent_event(tool_id, tool_id=tool_id, status="running",
                                   activity=message.last_tool_name, tool_uses=tool_uses)]
        raw = message.status if isinstance(message, TaskNotificationMessage) else (
            message.status or (message.patch or {}).get("status"))
        status = _TASK_FINAL_STATUS.get(raw)
        if status is None:
            return []
        self._closed_rows.add(tool_id)
        return [subagent_event(tool_id, tool_id=tool_id, status=status, tool_uses=tool_uses)]

    def _map_stream_event(self, message: StreamEvent) -> list[dict[str, Any]]:
        if message.parent_tool_use_id:
            # Inner subagent/tool traffic; the main pane only shows the top level.
            return []
        event = message.event
        kind = event.get("type")
        if kind == "content_block_start":
            index = event.get("index", 0)
            self._block_types[index] = event.get("content_block", {}).get("type", "text")
            return []
        if kind == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta":
                return [{"type": "text_delta", "text": delta.get("text", "")}]
            if delta.get("type") == "thinking_delta":
                return [{"type": "thinking_delta", "text": delta.get("thinking", "")}]
            return []
        if kind == "content_block_stop":
            block = self._block_types.pop(event.get("index", 0), "text")
            if block in ("text", "thinking"):
                return [{"type": "block_done", "block": block}]
            return []
        return []

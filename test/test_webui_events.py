"""Unit tests for the SDK→UI event mapping. No API calls."""

from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from artmind.webui.agent import EventMapper, clip


def _stream_event(event: dict, parent_tool_use_id=None) -> StreamEvent:
    return StreamEvent(
        uuid="u1", session_id="s1", event=event, parent_tool_use_id=parent_tool_use_id
    )


def test_text_delta():
    mapper = EventMapper()
    events = mapper.map(
        _stream_event(
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "Hel"}}
        )
    )
    assert events == [{"type": "text_delta", "text": "Hel"}]


def test_thinking_delta():
    mapper = EventMapper()
    events = mapper.map(
        _stream_event(
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "hmm"}}
        )
    )
    assert events == [{"type": "thinking_delta", "text": "hmm"}]


def test_block_done_reports_block_type_from_start_event():
    mapper = EventMapper()
    mapper.map(_stream_event(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "thinking"}}))
    mapper.map(_stream_event(
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "text"}}))
    assert mapper.map(_stream_event({"type": "content_block_stop", "index": 0})) == [
        {"type": "block_done", "block": "thinking"}
    ]
    assert mapper.map(_stream_event({"type": "content_block_stop", "index": 1})) == [
        {"type": "block_done", "block": "text"}
    ]


def test_tool_use_block_stop_emits_nothing():
    mapper = EventMapper()
    mapper.map(_stream_event(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use"}}))
    assert mapper.map(_stream_event({"type": "content_block_stop", "index": 0})) == []


def test_subagent_stream_events_are_skipped():
    mapper = EventMapper()
    events = mapper.map(
        _stream_event(
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "inner"}},
            parent_tool_use_id="tool_1",
        )
    )
    assert events == []


def test_assistant_message_emits_tool_calls_only():
    # text/thinking already arrived via deltas; only ToolUseBlocks map to events
    message = AssistantMessage(
        content=[
            TextBlock(text="already streamed"),
            ToolUseBlock(id="t1", name="Bash", input={"command": "ls"}),
        ],
        model="claude-fable-5",
    )
    events = EventMapper().map(message)
    assert events == [
        {"type": "tool_call", "id": "t1", "name": "Bash",
         "input": clip({"command": "ls"})}
    ]


def test_assistant_message_with_error_emits_error_event():
    # a synthetic error response (e.g. auth failure) bypasses streaming
    # entirely, so its text must be surfaced here instead of dropped
    message = AssistantMessage(
        content=[TextBlock(text="Failed to authenticate: OAuth session expired")],
        model="<synthetic>",
        error="authentication_failed",
    )
    events = EventMapper().map(message)
    assert events == [
        {"type": "error", "message": "Failed to authenticate: OAuth session expired"}
    ]


def test_assistant_message_with_error_and_no_text_falls_back_to_error_code():
    message = AssistantMessage(content=[], model="<synthetic>", error="authentication_failed")
    events = EventMapper().map(message)
    assert events == [{"type": "error", "message": "authentication_failed"}]


def test_user_message_emits_tool_results():
    message = UserMessage(
        content=[ToolResultBlock(tool_use_id="t1", content="file1\nfile2")]
    )
    events = EventMapper().map(message)
    assert events == [
        {"type": "tool_result", "tool_id": "t1", "content": "file1\nfile2"}
    ]


def test_user_message_with_plain_string_content_emits_nothing():
    assert EventMapper().map(UserMessage(content="hello")) == []


def test_result_message_emits_turn_done():
    message = ResultMessage(
        subtype="success", duration_ms=12345, duration_api_ms=10000,
        is_error=False, num_turns=3, session_id="s1", total_cost_usd=0.0421,
    )
    events = EventMapper().map(message)
    assert events == [
        {"type": "turn_done", "turns": 3, "duration_s": 12.3, "cost": 0.0421}
    ]


def test_clip_truncates_long_values():
    long = "x" * 700
    clipped = clip(long)
    assert clipped.startswith("x" * 600)
    assert "[700 chars total]" in clipped
    assert clip("short") == "short"
    assert clip({"a": 1}) == '{"a": 1}'


def test_persisted_output_marker_flags_the_tool_result():
    message = UserMessage(content=[ToolResultBlock(
        tool_use_id="t1", content="<persisted-output>\nOutput too large. Saved to /x/tool-results/a.txt")])
    (event,) = EventMapper().map(message)
    assert event["persisted"] is True


# ── subagent activity (spec 2026-12-19 subagent activity §5, §6.1) ────────────
from claude_agent_sdk import (  # noqa: E402
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
)


def _started(task_id="t1", tool_id="agent-1", description="Read vault brain01"):
    return TaskStartedMessage(subtype="task_started", data={}, task_id=task_id, description=description,
                              uuid="u", session_id="s", tool_use_id=tool_id)


def _progress(task_id="t1", tool_id="agent-1", tool="Bash", uses=3):
    return TaskProgressMessage(subtype="task_progress", data={}, task_id=task_id, description="Read vault brain01",
                               usage={"total_tokens": 10, "tool_uses": uses, "duration_ms": 5},
                               uuid="u", session_id="s", tool_use_id=tool_id, last_tool_name=tool)


def _notified(task_id="t1", tool_id="agent-1", status="completed"):
    return TaskNotificationMessage(subtype="task_notification", data={}, task_id=task_id, status=status,
                                   output_file="/private/result", summary="the subagent's private digest",
                                   uuid="u", session_id="s", tool_use_id=tool_id,
                                   usage={"total_tokens": 10, "tool_uses": 4, "duration_ms": 5})


def _updated(task_id="t1", status="completed"):
    return TaskUpdatedMessage(subtype="task_updated", data={}, task_id=task_id,
                              patch={"status": status, "error": "private error text"}, status=status,
                              uuid="u", session_id="s")


def _with_agent(tool_id="agent-1", **kw):
    mapper = EventMapper(**kw)
    mapper.map(AssistantMessage(content=[ToolUseBlock(id=tool_id, name="Agent", input={})], model="m"))
    return mapper


def test_task_started_opens_a_subagent_row():
    assert _with_agent().map(_started()) == [{
        "type": "subagent", "id": "agent-1", "tool_id": "agent-1", "label": "Read vault brain01",
        "status": "running", "activity": None, "tool_uses": None,
    }]


def test_task_progress_reports_the_latest_tool_and_count():
    mapper = _with_agent()
    mapper.map(_started())
    assert mapper.map(_progress()) == [{
        "type": "subagent", "id": "agent-1", "tool_id": "agent-1", "label": None,
        "status": "running", "activity": "Bash", "tool_uses": 3,
    }]


def test_task_end_closes_the_row_once_and_sends_no_result_text():
    mapper = _with_agent()
    mapper.map(_started())
    # The SDK sends both at the end; TaskUpdated carries no tool_use_id.
    first = mapper.map(_updated())
    second = mapper.map(_notified())
    assert first == [{
        "type": "subagent", "id": "agent-1", "tool_id": "agent-1", "label": None,
        "status": "completed", "activity": None, "tool_uses": None,
    }]
    assert second == [], "a row closes once"
    assert "private" not in repr(first + second)


def test_notification_alone_closes_the_row_with_its_status():
    mapper = _with_agent()
    mapper.map(_started())
    [event] = mapper.map(_notified(status="failed"))
    assert (event["id"], event["status"], event["tool_uses"]) == ("agent-1", "failed", 4)
    assert "private" not in repr(event)


def test_killed_task_is_stopped():
    mapper = _with_agent()
    mapper.map(_started())
    [event] = mapper.map(_updated(status="killed"))
    assert event["status"] == "stopped"


def test_non_final_task_update_sends_nothing():
    mapper = _with_agent()
    mapper.map(_started())
    assert mapper.map(_updated(status="running")) == []


def test_task_messages_for_an_unknown_task_without_a_tool_id_are_dropped():
    assert EventMapper().map(_updated(task_id="other")) == []


def test_a_task_seen_first_by_progress_still_maps_by_its_tool_id():
    [event] = _with_agent("agent-9").map(_progress(task_id="t9", tool_id="agent-9"))
    assert (event["id"], event["status"], event["activity"]) == ("agent-9", "running", "Bash")


def test_long_labels_are_cut():
    [event] = _with_agent().map(_started(description="x" * 200))
    assert len(event["label"]) == 80


def test_subagent_events_carry_no_trace_payload():
    [event] = _with_agent(capture=True).map(_started())
    assert "_trace" not in event


def _agent_call(tool_id="agent-1", name="Agent"):
    return AssistantMessage(content=[ToolUseBlock(id=tool_id, name=name, input={})], model="m")


def test_a_background_bash_task_is_not_a_subagent():
    # The SDK sends task messages for background Bash and Monitor too; only a
    # task started by an Agent call is a subagent row.
    mapper = EventMapper()
    mapper.map(_agent_call("bash-1", name="Bash"))
    assert mapper.map(_started(tool_id="bash-1", description="Run the build")) == []
    assert mapper.map(_progress(tool_id="bash-1")) == []
    assert mapper.map(_notified(tool_id="bash-1")) == []


def test_a_task_of_a_seen_agent_call_is_a_row():
    mapper = _with_agent()
    [event] = mapper.map(_started())
    assert event["id"] == "agent-1"


def test_a_task_whose_call_this_turn_never_saw_is_not_a_row():
    # e.g. a late task message from a previous turn's subagent.
    assert EventMapper().map(_started(tool_id="agent-old")) == []

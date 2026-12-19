"""Unit tests for the ACP session/update → UI event mapper."""

from artmind.webui.backends.acp_events import ACPEventMapper


def _chunk(kind: str, text: str) -> dict:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


def test_message_chunks_stream_as_text_deltas():
    mapper = ACPEventMapper()
    assert mapper.map_update(_chunk("agent_message_chunk", "Hello ")) == [
        {"type": "text_delta", "text": "Hello "}
    ]
    assert mapper.map_update(_chunk("agent_message_chunk", "world")) == [
        {"type": "text_delta", "text": "world"}
    ]


def test_thought_chunks_stream_as_thinking_deltas():
    mapper = ACPEventMapper()
    assert mapper.map_update(_chunk("agent_thought_chunk", "hmm")) == [
        {"type": "thinking_delta", "text": "hmm"}
    ]


def test_chunk_kind_transition_closes_previous_block():
    mapper = ACPEventMapper()
    mapper.map_update(_chunk("agent_thought_chunk", "hmm"))
    events = mapper.map_update(_chunk("agent_message_chunk", "Hi"))
    assert events == [
        {"type": "block_done", "block": "thinking"},
        {"type": "text_delta", "text": "Hi"},
    ]


def test_tool_call_closes_open_text_block():
    mapper = ACPEventMapper()
    mapper.map_update(_chunk("agent_message_chunk", "Let me check"))
    events = mapper.map_update(
        {
            "sessionUpdate": "tool_call",
            "toolCallId": "call-1",
            "title": "artmind query",
            "kind": "execute",
            "rawInput": {"command": "artmind query pattern1"},
        }
    )
    assert events[0] == {"type": "block_done", "block": "text"}
    assert events[1]["type"] == "tool_call"
    assert events[1]["id"] == "call-1"
    assert events[1]["name"] == "artmind query"
    assert "pattern1" in events[1]["input"]


def test_tool_call_falls_back_to_kind_for_name():
    mapper = ACPEventMapper()
    [event] = mapper.map_update(
        {"sessionUpdate": "tool_call", "toolCallId": "c", "kind": "read"}
    )
    assert event["name"] == "read"


def test_tool_call_update_completed_maps_to_tool_result():
    mapper = ACPEventMapper()
    [event] = mapper.map_update(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "call-1",
            "status": "completed",
            "content": [
                {"type": "content", "content": {"type": "text", "text": "42 rows"}}
            ],
        }
    )
    assert event == {"type": "tool_result", "tool_id": "call-1", "content": "42 rows"}


def test_tool_call_update_failed_is_prefixed():
    mapper = ACPEventMapper()
    [event] = mapper.map_update(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "call-1",
            "status": "failed",
            "rawOutput": "command not found",
        }
    )
    assert event["content"].startswith("[failed] ")
    assert "command not found" in event["content"]


def test_tool_call_update_in_progress_without_raw_input_is_ignored():
    mapper = ACPEventMapper()
    assert (
        mapper.map_update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "call-1",
                "status": "in_progress",
            }
        )
        == []
    )


def test_tool_call_update_in_progress_with_raw_input_patches_the_card():
    # opencode stages tool calls: the opening "tool_call" often carries only a
    # placeholder rawInput (e.g. {"cwd": ...} for bash) before resolving the
    # real command on a later "in_progress" update.
    mapper = ACPEventMapper()
    [event] = mapper.map_update(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "call-1",
            "status": "in_progress",
            "title": "artmind query pattern1",
            "rawInput": {"command": "artmind query pattern1"},
        }
    )
    assert event["type"] == "tool_call_update"
    assert event["id"] == "call-1"
    assert event["name"] == "artmind query pattern1"
    assert "pattern1" in event["input"]


def test_unknown_update_variants_are_ignored():
    mapper = ACPEventMapper()
    assert mapper.map_update({"sessionUpdate": "plan", "entries": []}) == []
    assert mapper.map_update({"sessionUpdate": "brand_new_thing", "x": 1}) == []
    assert mapper.map_update({}) == []


def test_finish_flushes_open_block_and_emits_turn_done():
    mapper = ACPEventMapper()
    mapper.map_update(_chunk("agent_message_chunk", "Hi"))
    events = mapper.finish("end_turn", 2.34)
    assert events == [
        {"type": "block_done", "block": "text"},
        {"type": "turn_done", "turns": 1, "duration_s": 2.3, "cost": None},
    ]


def test_finish_on_refusal_emits_error_before_turn_done():
    mapper = ACPEventMapper()
    events = mapper.finish("refusal", 0.5)
    assert events[0]["type"] == "error"
    assert events[-1]["type"] == "turn_done"


def test_finish_carries_model_and_usage_only_when_capturing():
    mapper = ACPEventMapper(capture=True)
    done = mapper.finish("end_turn", 1.0, model="m1", usage={"inputTokens": 7, "outputTokens": 3})[-1]
    assert done["cost"] is None
    assert done["_trace"] == {"model": "m1", "usage": {"input_tokens": 7, "output_tokens": 3}}
    assert "_trace" not in ACPEventMapper().finish("end_turn", 1.0, model="m1")[-1]


# opencode runs a subagent as a child session and, unless the client opts in to
# separate child notifications, sends the child's updates on the main stream
# marked with this _meta key (probe 2026-12-19, spec 2026-12-19 subagent
# activity §13). The values here are synthetic.
def _child(update: dict, child_id: str = "ses_child", depth: int = 1) -> dict:
    meta = {"id": child_id, "parentID": "ses_parent", "depth": depth, "title": "Vault reader"}
    return {**update, "_meta": {"opencode/child-session": meta}}


def test_child_session_chunks_are_not_the_parents_text():
    mapper = ACPEventMapper()
    assert mapper.map_update(_child(_chunk("agent_message_chunk", "child digest"))) == []
    assert mapper.map_update(_child(_chunk("agent_thought_chunk", "child thinking"))) == []
    assert mapper.map_update(_child(_chunk("agent_message_chunk", "nested"), depth=2)) == []


def test_child_session_chunks_do_not_split_the_parents_open_block():
    mapper = ACPEventMapper()
    assert mapper.map_update(_chunk("agent_message_chunk", "Parent ")) == [
        {"type": "text_delta", "text": "Parent "}
    ]
    assert mapper.map_update(_child(_chunk("agent_thought_chunk", "child thinking"))) == []
    assert mapper.map_update(_child(_chunk("agent_message_chunk", "child digest"))) == []
    # The parent's text block is still open: no block_done, no new block.
    assert mapper.map_update(_chunk("agent_message_chunk", "answer")) == [
        {"type": "text_delta", "text": "answer"}
    ]
    assert mapper.finish("end_turn", 1.0)[0] == {"type": "block_done", "block": "text"}


def test_child_session_tool_calls_are_still_mapped():
    # Traces tie a child's artmind spans to these calls (match_tool_ids), and the
    # conversation stores them, so they must keep flowing as today.
    mapper = ACPEventMapper()
    [event] = mapper.map_update(_child({
        "sessionUpdate": "tool_call",
        "toolCallId": "ses_child:call-1",
        "title": "Vault reader: bash",
        "kind": "execute",
        "rawInput": {"command": "artmind query orient"},
    }))
    assert event["type"] == "tool_call"
    assert event["id"] == "ses_child:call-1"
    [result] = mapper.map_update(_child({
        "sessionUpdate": "tool_call_update",
        "toolCallId": "ses_child:call-1",
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": "ok"}}],
    }))
    assert result == {"type": "tool_result", "tool_id": "ses_child:call-1", "content": "ok"}


def test_unmarked_meta_does_not_drop_parent_chunks():
    mapper = ACPEventMapper()
    update = {**_chunk("agent_message_chunk", "Hi"), "_meta": {"other/key": {"x": 1}}}
    assert mapper.map_update(update) == [{"type": "text_delta", "text": "Hi"}]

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


def _not_subagent_rows(events):
    return [e for e in events if e["type"] != "subagent"]


def test_child_session_chunks_are_not_the_parents_text():
    # A child chunk may mark its subagent row alive, but never yields text,
    # thinking or a block boundary.
    mapper = ACPEventMapper()
    events = mapper.map_update(_child(_chunk("agent_message_chunk", "child digest")))
    events += mapper.map_update(_child(_chunk("agent_thought_chunk", "child thinking")))
    events += mapper.map_update(_child(_chunk("agent_message_chunk", "nested"), depth=2))
    assert _not_subagent_rows(events) == []
    assert not any("text" in e for e in events), "no row event carries chunk text"


def test_child_session_chunks_do_not_split_the_parents_open_block():
    mapper = ACPEventMapper()
    assert mapper.map_update(_chunk("agent_message_chunk", "Parent ")) == [
        {"type": "text_delta", "text": "Parent "}
    ]
    assert _not_subagent_rows(mapper.map_update(_child(_chunk("agent_thought_chunk", "child thinking")))) == []
    assert _not_subagent_rows(mapper.map_update(_child(_chunk("agent_message_chunk", "child digest")))) == []
    # The parent's text block is still open: no block_done, no new block.
    assert mapper.map_update(_chunk("agent_message_chunk", "answer")) == [
        {"type": "text_delta", "text": "answer"}
    ]
    assert _not_subagent_rows(mapper.finish("end_turn", 1.0))[0] == {"type": "block_done", "block": "text"}


def test_child_session_tool_calls_are_still_mapped():
    # Traces tie a child's artmind spans to these calls (match_tool_ids), and the
    # conversation stores them, so they must keep flowing as today.
    mapper = ACPEventMapper()
    [event] = _not_subagent_rows(mapper.map_update(_child({
        "sessionUpdate": "tool_call",
        "toolCallId": "ses_child:call-1",
        "title": "Vault reader: bash",
        "kind": "execute",
        "rawInput": {"command": "artmind query orient"},
    })))
    assert event["type"] == "tool_call"
    assert event["id"] == "ses_child:call-1"
    [result] = _not_subagent_rows(mapper.map_update(_child({
        "sessionUpdate": "tool_call_update",
        "toolCallId": "ses_child:call-1",
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": "ok"}}],
    })))
    assert result == {"type": "tool_result", "tool_id": "ses_child:call-1", "content": "ok",
                      "subagent_id": "ses_child"}


def test_unmarked_meta_does_not_drop_parent_chunks():
    mapper = ACPEventMapper()
    update = {**_chunk("agent_message_chunk", "Hi"), "_meta": {"other/key": {"x": 1}}}
    assert mapper.map_update(update) == [{"type": "text_delta", "text": "Hi"}]


# ── subagent rows (spec 2026-12-19 subagent activity §5, §6.2, §13) ───────────
def _subagents(events):
    return [e for e in events if e["type"] == "subagent"]


def _launch(mapper, call_id="call-task", session="ses_child", description="Read vault brain01"):
    """The parent's subagent tool call as opencode 2.4.5 sends it (probe §13)."""
    events = mapper.map_update({"sessionUpdate": "tool_call", "toolCallId": call_id, "title": "task",
                                "kind": "think", "status": "pending", "rawInput": {}})
    events += mapper.map_update({"sessionUpdate": "tool_call_update", "toolCallId": call_id, "kind": "think",
                                 "status": "in_progress", "title": "task",
                                 "rawInput": {"agent": "artmind-vault-reader", "description": description,
                                              "prompt": "the question, which must not reach a row"}})
    events += mapper.map_update({"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "completed",
                                 "content": [{"type": "content", "content": {"type": "text", "text": "launched"}}],
                                 "rawOutput": {"metadata": {"sessionID": session, "status": "running",
                                                            "truncated": False}}})
    return events


def test_a_launched_subagent_opens_its_row_before_the_child_speaks():
    mapper = ACPEventMapper()
    events = _launch(mapper)
    assert _subagents(events) == [{
        "type": "subagent", "id": "ses_child", "tool_id": "call-task", "label": "Read vault brain01",
        "status": "running", "activity": None, "tool_uses": None,
    }]
    assert "question" not in repr(_subagents(events))
    # The launch call's own events are unchanged.
    assert [e["type"] for e in events if e["type"] != "subagent"] == ["tool_call", "tool_call_update", "tool_result"]


def test_child_tool_calls_report_activity_and_count_on_the_row():
    mapper = ACPEventMapper()
    _launch(mapper)
    events = mapper.map_update(_child({"sessionUpdate": "tool_call", "toolCallId": "ses_child:c1",
                                       "title": "Vault reader: artmind query orient --compact",
                                       "kind": "execute", "rawInput": {}}))
    events += mapper.map_update(_child({"sessionUpdate": "tool_call", "toolCallId": "ses_child:c2",
                                        "title": "Vault reader: read", "kind": "read", "rawInput": {}}))
    rows = _subagents(events)
    assert [(r["id"], r["activity"], r["tool_uses"]) for r in rows] == [
        ("ses_child", "execute", 1), ("ses_child", "read", 2)]
    assert "orient" not in repr(rows), "a tool title holds the command; it never reaches a row"
    tool_calls = [e for e in events if e["type"] == "tool_call"]
    assert [e.get("subagent_id") for e in tool_calls] == ["ses_child", "ses_child"]


def test_child_updates_mark_the_row_alive_without_text():
    mapper = ACPEventMapper()
    _launch(mapper)
    events = mapper.map_update(_child(_chunk("agent_thought_chunk", "child thinking")))
    assert events == [{"type": "subagent", "id": "ses_child", "tool_id": None, "label": None,
                       "status": "running", "activity": None, "tool_uses": None}]


def test_an_unlinked_child_opens_a_row_from_its_marker():
    mapper = ACPEventMapper()
    events = mapper.map_update(_child(_chunk("agent_thought_chunk", "x"), child_id="ses_other"))
    assert _subagents(events) == [{
        "type": "subagent", "id": "ses_other", "tool_id": None, "label": "Vault reader",
        "status": "running", "activity": None, "tool_uses": None,
    }]


def test_a_nested_child_folds_into_its_depth_one_ancestor():
    mapper = ACPEventMapper()
    _launch(mapper)
    mapper.map_update(_child(_chunk("agent_thought_chunk", "x")))
    nested = {"id": "ses_grandchild", "parentID": "ses_child", "depth": 2, "title": "Inner"}
    events = mapper.map_update({"sessionUpdate": "tool_call", "toolCallId": "g:1", "kind": "execute",
                                "_meta": {"opencode/child-session": nested}})
    [row] = _subagents(events)
    assert (row["id"], row["activity"], row["tool_uses"]) == ("ses_child", "execute", 1)
    [call] = [e for e in events if e["type"] == "tool_call"]
    assert call["subagent_id"] == "ses_child"


def test_finish_closes_every_running_row():
    mapper = ACPEventMapper()
    _launch(mapper)
    _launch(mapper, call_id="call-2", session="ses_two", description="Read vault two")
    events = mapper.finish("end_turn", 2.0)
    rows = _subagents(events)
    assert {(r["id"], r["status"]) for r in rows} == {("ses_child", "completed"), ("ses_two", "completed")}
    assert events[-1]["type"] == "turn_done", "turn_done stays last"


def test_finish_after_a_cancel_closes_rows_as_stopped():
    mapper = ACPEventMapper()
    _launch(mapper)
    [row] = _subagents(mapper.finish("cancelled", 1.0))
    assert row["status"] == "stopped"


def test_a_turn_without_subagents_sends_no_rows():
    mapper = ACPEventMapper()
    mapper.map_update(_chunk("agent_message_chunk", "hi"))
    assert _subagents(mapper.finish("end_turn", 1.0)) == []


def test_a_launch_reported_after_the_child_spoke_still_links_the_row():
    # Reverse order of the probe: the child's first update arrives before the
    # launch call reports its session id.
    mapper = ACPEventMapper()
    first = _subagents(mapper.map_update(_child(_chunk("agent_thought_chunk", "x"))))
    assert [(r["tool_id"], r["label"]) for r in first] == [(None, "Vault reader")]
    linked = _subagents(_launch(mapper))
    assert linked == [{
        "type": "subagent", "id": "ses_child", "tool_id": "call-task", "label": "Read vault brain01",
        "status": None, "activity": None, "tool_uses": None,
    }], "the existing row gains its card and label; its status is kept"

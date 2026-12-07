"""State is bounded, ordered, and read-only: the cache-safety rule depends on the last part."""

from __future__ import annotations

import json

from system_one_planner.state import build_state, state_text, text_of


def messages_turn():
    return [
        {"role": "system", "content": "You are Hermes. Lots of instructions."},
        {"role": "user", "content": "old question"},
        {"role": "assistant", "content": "old answer"},
        {"role": "user", "content": "what time is it in Taipei?"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "time", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "13:04"},
    ]


def test_state_starts_at_the_newest_user_turn_and_skips_the_system_prompt():
    state = build_state(messages_turn())
    assert state["request"] == "what time is it in Taipei?"
    assert state["tool_results"] == [{"tool": "time", "result": "13:04"}]
    assert state["iteration"] == 1
    assert "Hermes" not in json.dumps(state)


def test_the_input_is_never_mutated():
    rows = messages_turn()
    before = json.dumps(rows, sort_keys=True)
    build_state(rows)
    assert json.dumps(rows, sort_keys=True) == before


def test_results_are_clipped_and_bounded():
    rows = [{"role": "user", "content": "go"}]
    for index in range(10):
        rows.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{index}", "type": "function", "function": {"name": "t", "arguments": "{}"}}]})
        rows.append({"role": "tool", "tool_call_id": f"c{index}", "content": "x" * 5000})
    state = build_state(rows, max_results=3, max_chars=100)
    assert len(state["tool_results"]) == 3
    assert all(len(row["result"]) <= 110 for row in state["tool_results"])
    assert state["iteration"] == 10


def test_content_parts_are_flattened():
    assert text_of([{"type": "text", "text": "a"}, {"type": "image_url", "image_url": "x"}, "b"]) == "a\nb"


def test_state_text_is_what_a_span_points_into():
    text = state_text(build_state(messages_turn()))
    assert "what time is it in Taipei?" in text
    assert "13:04" in text

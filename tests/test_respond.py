"""The synthetic response must be something Hermes' own transport accepts, not just a dict."""

from __future__ import annotations

import json

import pytest

from system_one_planner.respond import assistant_response, tool_call

transport_mod = pytest.importorskip("agent.transports.chat_completions")


def test_tool_call_survives_hermes_normalization():
    response = assistant_response(model="clef:27b", tool_calls=[tool_call("time", {"city": "Taipei"})])
    normalized = transport_mod.ChatCompletionsTransport().normalize_response(response)

    assert normalized.finish_reason == "tool_calls"
    assert len(normalized.tool_calls) == 1
    call = normalized.tool_calls[0]
    assert call.name == "time"
    assert call.function.name == "time"
    assert json.loads(call.function.arguments) == {"city": "Taipei"}


def test_plain_reply_is_a_stop():
    response = assistant_response(model="clef:27b", content="It is 13:04 in Taipei.")
    normalized = transport_mod.ChatCompletionsTransport().normalize_response(response)

    assert normalized.finish_reason == "stop"
    assert normalized.content == "It is 13:04 in Taipei."
    assert normalized.tool_calls is None


def test_usage_is_never_invented():
    response = assistant_response(model="clef:27b", content="ok")
    assert response.usage.prompt_tokens == 0
    assert response.usage.completion_tokens == 0
    assert response.usage.total_tokens == 0


def test_message_carries_role_and_empty_content_with_tool_calls():
    response = assistant_response(model="clef:27b", tool_calls=[tool_call("web_search", {"query": "x"})])
    message = response.choices[0].message
    assert message.role == "assistant"
    assert message.content == ""
    assert message.tool_calls[0].function.name == "web_search"

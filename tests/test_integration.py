"""Live round-trip against both real endpoints. Skipped unless S1P_LIVE=1.

Reads the same settings the plugin does, so the credential precedence is exercised too.
"""

from __future__ import annotations

import json
import os

import pytest

from system_one_planner.decisions import DecisionLog
from system_one_planner.settings import load

pytestmark = pytest.mark.skipif(os.environ.get("S1P_LIVE") != "1",
                                reason="set S1P_LIVE=1 to hit the live System One endpoints")


class Ctx:
    def get_config(self, key, default=None):
        return default


TOOLS = [
    {"type": "function", "function": {
        "name": "time", "description": "Read the current time in a zone.",
        "parameters": {"type": "object",
                       "properties": {"zone": {"type": "string", "enum": ["Taipei", "UTC"]}},
                       "required": ["zone"]}}},
    {"type": "function", "function": {
        "name": "terminal", "description": "Run a shell command.",
        "parameters": {"type": "object",
                       "properties": {"command": {"type": "string"}},
                       "required": ["command"]}}},
]


def planner():
    from system_one_planner.planner import Planner

    return Planner(load_settings=lambda: load(Ctx()), decisions=DecisionLog())


def drive(p, text):
    req = {"model": "test", "messages": [{"role": "user", "content": text}],
           "tools": json.loads(json.dumps(TOOLS))}
    seen = []
    out = p.on_llm_execution(req, lambda r: seen.append(r) or "llm",
                             api_mode="chat_completions", session_id="live", turn_id="t")
    return out, seen


@pytest.mark.integration
def test_a_clock_question_resolves_without_the_llm():
    out, seen = drive(planner(), "what time is it in Taipei?")
    assert seen == []
    call = out.choices[0].message.tool_calls[0]
    assert call.function.name == "time"
    assert json.loads(call.function.arguments)["zone"] in {"Taipei", "UTC"}


@pytest.mark.integration
def test_a_script_request_opens_the_creative_window():
    out, seen = drive(planner(), "write a python script that lists the ten largest files here")
    assert out == "llm"
    assert seen[0]["tool_choice"]["function"]["name"] == "terminal"


@pytest.mark.integration
def test_small_talk_renders():
    out, seen = drive(planner(), "thanks, that is all")
    assert out == "llm"
    assert len(seen) == 1
    assert "tool_choice" not in seen[0]

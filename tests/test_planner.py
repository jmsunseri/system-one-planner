"""The planner is inert until every precondition holds, and it never alters the request on the way out."""

from __future__ import annotations

import copy
import json

from system_one_planner.decisions import DecisionLog
from system_one_planner.planner import Planner, PLANNER_API_MODE
from system_one_planner.settings import from_mapping

TOOLS = [{"type": "function", "function": {"name": "time", "description": "Read the clock."}}]


def planner(config=None, secret="sk-ollama"):
    settings = from_mapping(config or {}, lambda name: secret if name == "SYSTEM_ONE_API_KEY" else "")
    return Planner(load_settings=lambda: settings, decisions=DecisionLog())


class Next:
    def __init__(self):
        self.calls = []

    def __call__(self, request):
        self.calls.append(copy.deepcopy(request))
        return "llm-response"


def run(planner_obj, request, **context):
    nxt = Next()
    result = planner_obj.on_llm_execution(request, nxt, **context)
    return result, nxt


def request_with_tools():
    return {"model": "gpt-x", "messages": [{"role": "user", "content": "hi"}], "tools": TOOLS}


def test_inert_outside_chat_completions():
    request = request_with_tools()
    result, nxt = run(planner(), request, api_mode="anthropic_messages")
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_inert_when_no_tools_are_offered():
    request = {"model": "gpt-x", "messages": [], "tools": []}
    result, nxt = run(planner(), request, api_mode=PLANNER_API_MODE)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_inert_without_a_decision_key():
    result, nxt = run(planner(secret=""), request_with_tools(), api_mode=PLANNER_API_MODE)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_request_is_untouched():
    request = request_with_tools()
    before = json.dumps(request, sort_keys=True)
    run(planner(), request, api_mode=PLANNER_API_MODE)
    assert json.dumps(request, sort_keys=True) == before


def test_broken_settings_never_break_the_turn():
    broken = Planner(load_settings=lambda: (_ for _ in ()).throw(RuntimeError("boom")), decisions=DecisionLog())
    result, nxt = run(broken, request_with_tools(), api_mode=PLANNER_API_MODE)
    assert result == "llm-response"
    assert len(nxt.calls) == 1

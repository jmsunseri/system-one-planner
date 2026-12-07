"""The cache contract: only the creative path changes the request, and only its tool_choice.

A prompt cache is keyed on the request bytes. If the planner rewrites `messages` or `tools` on a path
that claims to be transparent, every provider bill quietly rises and nobody sees why.
"""

from __future__ import annotations

import copy
import json

from system_one_planner.decisions import DecisionLog
from system_one_planner.derive import EXTRACT, OPAQUE, PROBE
from system_one_planner.planner import Planner
from system_one_planner.settings import from_mapping

TOOLS = [
    {"type": "function", "function": {
        "name": "time", "description": "Read the clock.",
        "parameters": {"type": "object",
                       "properties": {"zone": {"type": "string", "enum": ["Taipei"]}},
                       "required": ["zone"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Write a file.",
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                       "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "memory", "description": "Store a fact.",
        "parameters": {"type": "object",
                       "properties": {"operations": {"type": "array", "items": {"type": "object"}}},
                       "required": ["operations"]}}},
]


def cfg():
    return from_mapping({"extraction_account_id": "acct", "synthesise_only_echoable": False},
                        lambda name: {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get(name, ""))


def build(tool, extract_answers=None):
    return Planner(
        load_settings=cfg,
        decisions=DecisionLog(),
        decide_fn=lambda s, c, x: {"answers": {"needs_tool": {"noul": 0.9},
                                               "tool": {"choice": tool, "confidence": 0.9}}},
        extract_fn=lambda s, f, x, d: {"answers": extract_answers or {}},
    )


def request(text):
    return {"model": "m", "messages": [{"role": "user", "content": text}], "tools": copy.deepcopy(TOOLS)}


def drive(planner, req):
    before = json.dumps(req, sort_keys=True)
    seen = []
    planner.on_llm_execution(req, lambda r: seen.append(r) or "llm",
                             api_mode="chat_completions", session_id="s", turn_id="t")
    after = json.dumps(req, sort_keys=True)
    return seen, before, after


def test_the_render_path_passes_the_request_through_unchanged():
    seen, before, after = drive(build("time"), request("hello"))
    assert len(seen) == 1
    assert json.dumps(seen[0], sort_keys=True) == before == after


def test_the_extract_path_never_calls_the_model():
    seen, before, after = drive(build("time", {"zone": {"value": "Taipei", "p_null": 1e-6,
                                                         "confidence": 0.9}}),
                                request("what time is it in Taipei?"))
    assert seen == []
    assert before == after


def test_the_creative_path_passes_the_request_through_unchanged():
    """The creative window used to narrow tools and force tool_choice; that made the model write empty
    files before it had anything to say. Nothing is enforced when the planner cannot fill the call."""
    seen, before, after = drive(build("write_file", {"content": {"value": None, "p_null": 0.9}}),
                                request("write a script"))
    assert json.dumps(seen[0], sort_keys=True) == before == after
    assert "tool_choice" not in seen[0]

def test_no_path_mutates_the_incoming_request():
    for tool, answers in (("time", {"zone": {"value": "Taipei", "p_null": 1e-6, "confidence": 0.9}}),
                          ("write_file", {"content": {"value": None, "p_null": 0.9}}),
                          ("memory", {})):
        _seen, before, after = drive(build(tool, answers), request("do the thing"))
        assert before == after, tool


def test_every_plan_kind_is_covered_by_the_invariant_cases():
    from system_one_planner.derive import plan_tools

    kinds = {plan.kind for plan in plan_tools(TOOLS, {}).values()}
    assert kinds == {EXTRACT, PROBE, OPAQUE}

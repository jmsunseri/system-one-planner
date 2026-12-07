"""Clarification asks about what only the user knows, and never substitutes a default."""

from __future__ import annotations

import json

from system_one_planner import clarify
from system_one_planner.decisions import DecisionLog
from system_one_planner.derive import plan_tool
from system_one_planner.planner import Planner
from system_one_planner.settings import from_mapping

ZONE = {"type": "function", "function": {
    "name": "time", "description": "Read the clock.",
    "parameters": {"type": "object",
                   "properties": {"zone": {"type": "string", "enum": ["Taipei", "UTC"]},
                                  "label": {"type": "string"}},
                   "required": ["zone"]}}}

PROSE = {"type": "function", "function": {
    "name": "write_file", "description": "Write a file.",
    "parameters": {"type": "object",
                   "properties": {"path": {"type": "string"}},
                   "required": ["path"]}}}

CLARIFY = {"type": "function", "function": {
    "name": "clarify", "description": "Ask the user a question.",
    "parameters": {"type": "object", "properties": {"questions": {"type": "array"}},
                   "required": ["questions"]}}}


def test_a_generative_argument_is_never_asked_about():
    plan = plan_tool(PROSE)
    assert plan.generative == ("path",)
    assert clarify.asked_for(plan, ["path"]) == []


def test_an_enum_argument_becomes_a_choice_question():
    plan = plan_tool(ZONE)
    question = clarify.question_for(plan, "zone", {})
    assert question["choices"] == ["Taipei", "UTC"]
    assert "zone" in question["question"]


def test_a_free_field_question_repeats_what_was_understood():
    plan = plan_tool(ZONE)
    from system_one_planner.extract import normalise

    answers = normalise({"answers": {"label": {"value": "standup", "p_null": 1e-6, "confidence": 0.9}}})
    question = clarify.question_for(plan, "city", answers)
    assert "choices" not in question
    assert "standup" in question["question"]


def test_the_payload_is_one_question_per_missing_field():
    plan = plan_tool(ZONE)
    assert len(clarify.payload(plan, ["zone", "label"], {})["questions"]) == 2


def test_mode_controls_whether_the_tool_is_used():
    assert clarify.allowed("auto", True)
    assert clarify.allowed("tool", True)
    assert not clarify.allowed("auto", False)
    assert not clarify.allowed("prose", True)


def cfg(mode="auto"):
    return from_mapping(
        {"extraction_account_id": "acct", "clarify_with": mode, "synthesise_only_echoable": False},
        lambda name: {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get(name, ""),)


def run(tools, extract_answers, mode="auto"):
    planner = Planner(
        load_settings=lambda: cfg(mode),
        decisions=DecisionLog(),
        decide_fn=lambda s, c, x: {"answers": {"needs_tool": {"noul": 0.9},
                                               "tool": {"choice": "time", "confidence": 0.9}}},
        extract_fn=lambda s, f, x, d: {"answers": extract_answers},
    )
    request = {"model": "m", "messages": [{"role": "user", "content": "what time is it there?"}],
               "tools": tools}
    seen = []
    result = planner.on_llm_execution(request, lambda req: seen.append(req) or "llm",
                                      api_mode="chat_completions", session_id="s", turn_id="t")
    return result, seen


NULL_ZONE = {"zone": {"value": None, "p_null": 0.9, "confidence": 0.1}}


def test_the_planner_asks_with_the_clarify_tool_instead_of_guessing():
    result, seen = run([ZONE, CLARIFY], NULL_ZONE)
    assert seen == []
    call = result.choices[0].message.tool_calls[0]
    assert call.function.name == "clarify"
    payload = json.loads(call.function.arguments)
    assert payload["questions"][0]["choices"] == ["Taipei", "UTC"]


def test_without_the_tool_the_turn_renders_a_prose_question():
    result, seen = run([ZONE], NULL_ZONE)
    assert result == "llm"
    assert len(seen) == 1


def test_prose_mode_never_synthesises_clarify():
    result, seen = run([ZONE, CLARIFY], NULL_ZONE, mode="prose")
    assert result == "llm"
    assert len(seen) == 1


def test_a_missing_generative_argument_goes_to_the_creative_window_not_the_user():
    planner_tools = [PROSE, CLARIFY]
    planner = Planner(
        load_settings=lambda: cfg(),
        decisions=DecisionLog(),
        decide_fn=lambda s, c, x: {"answers": {"needs_tool": {"noul": 0.9},
                                               "tool": {"choice": "write_file", "confidence": 0.9}}},
        extract_fn=lambda s, f, x, d: {"answers": {}},
    )
    request = {"model": "m", "messages": [{"role": "user", "content": "write the script"}],
               "tools": planner_tools}
    seen = []
    result = planner.on_llm_execution(request, lambda req: seen.append(req) or "llm",
                                      api_mode="chat_completions", session_id="s", turn_id="t")
    assert result == "llm"
    assert "tool_choice" not in seen[0]
    assert seen[0]["tools"] == planner_tools

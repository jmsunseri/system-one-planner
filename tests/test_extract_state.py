"""The extractor reads a small, recent string — not the whole turn."""

from __future__ import annotations

import copy

from system_one_planner.decisions import DecisionLog
from system_one_planner.planner import PLANNER_API_MODE
from system_one_planner.planner import Planner
from system_one_planner.settings import from_mapping
from system_one_planner.state import extract_state, wire_state

CONFIG = {"extraction_account_id": "acct",
        "synthesise_only_echoable": False, "extract_state_chars": 240}
SECRETS = {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}
TOOLS = [{"type": "function", "function": {
    "name": "search", "description": "Search.",
    "parameters": {"type": "object",
                   "properties": {"limit": {"type": "integer"},
                                  "sort": {"type": "string", "enum": ["new", "old"]}},
                   "required": ["limit", "sort"]}}}]


def cfg():
    return from_mapping(CONFIG, lambda name: SECRETS.get(name, ""))


def test_the_extraction_state_is_the_request_the_last_reply_and_the_last_result():
    state = {
        "request": "read the config",
        "assistant_said": "I will look at the first one.",
        "tool_results": [
            {"tool": "read_file", "result": "a"},
            {"tool": "read_file", "result": "b"},
        ],
        "iteration": 2,
    }
    text = extract_state(state)
    assert "read the config" in text
    assert "Assistant said: I will look at the first one." in text
    assert "b" in text.splitlines()[-1]
    assert "\n- " not in text  # not the wire shape: one result, no list


def test_the_extraction_state_respects_its_budget():
    state = {"request": "x" * 500, "assistant_said": None, "tool_results": []}
    assert len(extract_state(state, max_chars=100)) <= 100 + len(" …[cut]")


def test_the_wire_state_stays_the_longer_thing_clef_reads():
    state = {"request": "read the config", "assistant_said": None,
             "tool_results": [{"tool": "read_file", "result": "y" * 500}]}
    assert len(extract_state(state)) < len(wire_state(state))


def test_the_planner_hands_the_extractor_the_compact_state():
    seen = {}

    def extract(state, fields, settings, reference_date):
        seen["state"] = state
        return {"answers": {"limit": {"type": "number", "value": 3, "p_null": 1e-6,
                                      "confidence": 0.99, "span": None},
                             "sort": {"type": "choice", "choice": "new", "p_null": 1e-6,
                                      "confidence": 0.99, "span": None}}}

    def decide(state, criteria, cfg):
        return {"answers": {"needs_tool": {"type": "noul", "noul": 0.97},
                            "tool": {"type": "choice", "choice": "search", "confidence": 0.95}}}

    request = {
        "model": "gpt-x",
        "messages": [
            {"role": "user", "content": "list three new items"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "z" * 5000},
        ],
        "tools": copy.deepcopy(TOOLS),
    }
    planner = Planner(load_settings=cfg, decisions=DecisionLog(), overrides={},
                       decide_fn=decide, extract_fn=extract)
    planner.on_llm_execution(request, lambda req: "downstream",
                             **{"api_mode": PLANNER_API_MODE, "session_id": "s", "turn_id": "t"})
    assert "list three new items" in seen["state"]
    assert len(seen["state"]) <= CONFIG["extract_state_chars"] + len(" …[cut]")


def test_a_single_plain_string_never_reaches_the_extractor():
    """Clairic is a second of latency and dollars; a lone string does not need it."""
    calls = []

    def extract(state, fields, settings, reference_date):
        calls.append(fields)
        return {"answers": {name: {"type": "text", "value": "date", "p_null": 1e-6,
                                   "confidence": 0.99, "span": None} for name in fields}}

    def decide(state, criteria, cfg):
        return {"answers": {"needs_tool": {"type": "noul", "noul": 0.98},
                            "tool": {"type": "choice", "choice": "terminal", "confidence": 0.9}}}

    request = {"model": "gpt-x", "messages": [{"role": "user", "content": "what time is it"}],
               "tools": [{"type": "function", "function": {
                   "name": "terminal", "description": "Run a shell command.",
                   "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                                  "required": ["command"]}}}]}
    planner = Planner(load_settings=cfg, decisions=DecisionLog(), overrides={},
                       decide_fn=decide, extract_fn=extract)
    planner.on_llm_execution(request, lambda req: "downstream",
                             **{"api_mode": PLANNER_API_MODE, "session_id": "s2", "turn_id": "t2"})
    assert calls == []
    assert "extract" not in planner.decisions.render("s2")

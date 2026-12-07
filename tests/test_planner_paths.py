"""Every planner path, with the vendor calls injected. Each test pins one branch of the loop."""

from __future__ import annotations

import copy
import json

import pytest

from system_one_planner.decisions import DecisionLog
from system_one_planner.errors import Throttled
from system_one_planner.planner import PLANNER_API_MODE, Planner
from system_one_planner.settings import from_mapping

TOOLS = [
    {"type": "function", "function": {
        "name": "time", "description": "Read the clock.",
        "parameters": {"type": "object",
                       "properties": {"zone": {"type": "string", "enum": ["local", "utc"]}},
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


def settings():
    secret = {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get
    return from_mapping({"extraction_account_id": "acct"}, lambda name: secret(name, ""), {})


def clef(tool, *, noul=0.95, confidence=0.9):
    def decide(state, criteria, cfg):
        return {"answers": {
            "needs_tool": {"type": "noul", "noul": noul},
            "tool": {"type": "choice", "choice": tool, "confidence": confidence},
        }}
    return decide


def clairic(**answers):
    def extract(state, fields, cfg, reference_date):
        return {"answers": {name: {"type": "text", "value": value, "p_null": 1e-6, "confidence": 0.99,
                                   "span": None} for name, value in answers.items()}}
    return extract


def request(text="what time is it?", tools=None):
    return {
        "model": "gpt-x",
        "messages": [{"role": "user", "content": text}],
        "tools": copy.deepcopy(TOOLS if tools is None else tools),
    }


class Next:
    def __init__(self):
        self.calls = []

    def __call__(self, req):
        self.calls.append(req)
        return "llm-response"


def run(planner, req, **context):
    nxt = Next()
    result = planner.on_llm_execution(req, nxt, **context)
    return result, nxt


def planner(decide_fn=None, extract_fn=None, overrides=None, cfg=None):
    return Planner(
        load_settings=lambda: cfg or settings(),
        decisions=DecisionLog(),
        overrides=overrides or {},
        decide_fn=decide_fn or clef("time"),
        extract_fn=extract_fn or clairic(zone="local"),
    )


CTX = {"api_mode": PLANNER_API_MODE, "session_id": "s1", "turn_id": "t1"}


def test_a_no_tool_decision_hands_the_turn_to_the_llm_untouched():
    req = request()
    result, nxt = run(planner(clef("time", noul=0.1)), req, **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1
    assert json.dumps(nxt.calls[0], sort_keys=True) == json.dumps(req, sort_keys=True)


def test_an_extractable_tool_is_called_without_the_llm():
    result, nxt = run(planner(), request(), **CTX)
    assert nxt.calls == []
    message = result.choices[0].message
    assert message.tool_calls[0].function.name == "time"
    assert json.loads(message.tool_calls[0].function.arguments) == {"zone": "local"}


def test_a_grounded_payload_is_extracted_not_written():
    text = "write hello to notes.txt"
    result, nxt = run(
        planner(clef("write_file"), clairic(path="notes.txt", content="hello")),
        request(text),
        **CTX,
    )
    assert nxt.calls == []
    assert json.loads(result.choices[0].message.tool_calls[0].function.arguments) == {
        "path": "notes.txt", "content": "hello"}


def test_an_invented_payload_opens_the_creative_window():
    text = "write a script that lists large files"
    result, nxt = run(
        planner(clef("write_file"), clairic(path="notes.txt", content="print('hi')")),
        request(text),
        **CTX,
    )
    assert result == "llm-response"
    forced = nxt.calls[0]
    assert forced["tool_choice"] == {"type": "function", "function": {"name": "write_file"}}
    assert [tool["function"]["name"] for tool in forced["tools"]] == ["write_file"]
    assert forced["messages"] == request(text)["messages"]


def test_an_opaque_tool_goes_straight_to_the_creative_window():
    result, nxt = run(planner(clef("memory")), request("remember that I like tea"), **CTX)
    assert result == "llm-response"
    assert nxt.calls[0]["tool_choice"]["function"]["name"] == "memory"


def test_low_confidence_falls_through():
    result, nxt = run(planner(clef("time", confidence=0.3)), request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_an_invented_tool_name_falls_through():
    result, nxt = run(planner(clef("delete_everything")), request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_a_vendor_failure_falls_through():
    def boom(state, criteria, cfg):
        raise Throttled("429")

    result, nxt = run(planner(boom), request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_the_iteration_cap_stops_asking():
    req = request()
    req["messages"] = [
        {"role": "user", "content": "loop"},
        *sum(([{"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "time", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": "ok"}] for i in range(6)), []),
    ]
    body = clef("time")
    result, nxt = run(planner(body), req, **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_without_an_extraction_credential_the_tool_is_not_invented():
    cfg = from_mapping({}, lambda name: "sk" if name == "SYSTEM_ONE_API_KEY" else "", {})
    result, nxt = run(planner(cfg=cfg), request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


@pytest.mark.parametrize("api_mode", ["anthropic_messages", "codex_responses", ""])
def test_other_api_modes_are_inert(api_mode):
    result, nxt = run(planner(), request(), api_mode=api_mode, session_id="s", turn_id="t")
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_no_tools_means_nothing_to_decide():
    result, nxt = run(planner(), request(tools=[]), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_a_broken_settings_read_never_breaks_the_turn():
    def explode():
        raise RuntimeError("boom")

    broken = Planner(load_settings=explode, decisions=DecisionLog())
    result, nxt = run(broken, request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_no_decision_key_means_inert():
    cfg = from_mapping({}, lambda name: "", {})
    result, nxt = run(planner(cfg=cfg), request(), **CTX)
    assert result == "llm-response"
    assert len(nxt.calls) == 1


def test_the_receipt_records_the_decision_that_was_made():
    decisions = DecisionLog()
    p = Planner(load_settings=settings, decisions=decisions, decide_fn=clef("time"),
                extract_fn=clairic(zone="Taipei"))
    run(p, request("what time is it in Taipei"), **CTX)
    [row] = decisions.recent("s1")
    assert (row.path, row.tool, row.eligibility) == ("extract", "time", "EXTRACT")
    assert row.needs_tool == pytest.approx(0.95)
    assert row.fields == ("zone",)

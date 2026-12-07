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
    # These exercise synthesis itself; the echo-only default is covered by its own test below.
    return from_mapping({"extraction_account_id": "acct", "synthesise_only_echoable": False},
                        lambda name: secret(name, ""))


def clef(tool, *, noul=0.95, confidence=0.9):
    def decide(state, criteria, cfg):
        return {"answers": {
            "needs_tool": {"type": "noul", "noul": noul},
            "tool": {"type": "choice", "choice": tool, "confidence": confidence},
        }}
    return decide


def clef_none(noul=0.05):
    """A confident no-tool verdict: clef says this turn needs no tool at all."""
    return lambda state, criteria, cfg: {"answers": {"needs_tool": {"type": "noul", "noul": noul}}}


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


def planner(decide_fn=None, extract_fn=None, overrides=None, cfg=None, gate=None):
    return Planner(
        load_settings=lambda: cfg or settings(),
        decisions=DecisionLog(),
        overrides=overrides or {},
        gate=gate,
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


def test_a_payload_is_written_by_the_model_even_when_it_is_quoted():
    """"Save the links, then say done" once produced write_file(content="done") with no model call."""
    text = "write hello to notes.txt"
    result, nxt = run(
        planner(clef("write_file"), clairic(path="notes.txt", content="hello")),
        request(text),
        **CTX,
    )
    assert result == "llm-response"
    assert nxt.calls[0]["messages"] == request(text)["messages"]


def test_an_invented_payload_opens_the_creative_window():
    text = "write a script that lists large files"
    result, nxt = run(
        planner(clef("write_file"), clairic(path="notes.txt", content="print('hi')")),
        request(text),
        **CTX,
    )
    assert result == "llm-response"
    passed = nxt.calls[0]
    assert "tool_choice" not in passed
    assert passed["tools"] == request(text)["tools"]
    assert passed["messages"] == request(text)["messages"]


def test_an_opaque_tool_goes_straight_to_the_creative_window():
    result, nxt = run(planner(clef("memory")), request("remember that I like tea"), **CTX)
    assert result == "llm-response"
    assert "tool_choice" not in nxt.calls[0]


def test_low_confidence_falls_through():
    result, nxt = run(planner(clef("time", confidence=0.05)), request(), **CTX)
    assert result == "llm-response"


def test_an_obvious_choice_from_a_twenty_way_question_is_confident_enough():
    """clef answers ~0.20 for "what time is it" -> terminal. A floor of 0.5 silenced every turn."""
    result, nxt = run(planner(clef("time", confidence=0.20)), request(), **CTX)
    assert result != "llm-response" and len(nxt.calls) == 0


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
    cfg = from_mapping({}, lambda name: "sk" if name == "SYSTEM_ONE_API_KEY" else "")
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
    cfg = from_mapping({}, lambda name: "")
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


def test_the_creative_window_releases_the_gate_so_the_model_can_use_its_own_tools():
    """A claim with nothing authorised refuses every tool the model tries — the empty-write loop."""
    from system_one_planner.gate import Gate

    gate = Gate()
    result, nxt = run(
        planner(clef("write_file"), clairic(path="notes.txt", content=None), gate=gate),
        request("write a script that lists large files"),
        **CTX,
    )
    assert result == "llm-response"
    assert gate.claimed("s1", "t1") is False  # the turn is not gated at all


def test_a_no_tool_verdict_mid_turn_does_not_gate_the_model():
    """After a tool has run, "no tool" is an opinion about finishing, not a prohibition."""
    from system_one_planner.gate import Gate

    gate = Gate()
    text = "find two articles about Taiwan and save them"
    request_ = {
        "model": "m",
        "messages": [
            {"role": "user", "content": text},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "results"},
        ],
        "tools": [{"type": "function", "function": {"name": "web_search", "description": "Search.",
                                                   "parameters": {"type": "object",
                                                                  "properties": {"query": {"type": "string"}},
                                                                  "required": ["query"]}}}],
    }
    result, nxt = run(planner(clef_none(), gate=gate), request_, **CTX)
    assert result == "llm-response"
    assert gate.claimed("s1", "t1") is False


def test_a_no_tool_verdict_never_gates_the_turn():
    """It used to claim the first frame and refuse the model's tools; that produced the empty writes."""
    from system_one_planner.gate import Gate

    gate = Gate()
    result, nxt = run(planner(clef_none(), gate=gate), request("thanks, that is all"), **CTX)
    assert result == "llm-response"
    assert gate.claimed("s1", "t1") is False


def request_after_tool(result="Sun Dec  7 20:15:02 CST 2026", tool="terminal", text="what time is it?"):
    """A turn that has already run a tool: the state the echo path sees."""
    req = request(text=text)
    req["messages"] += [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": "call_1", "type": "function",
                         "function": {"name": tool, "arguments": "{\"command\": \"date\"}"}}]},
        {"role": "tool", "tool_call_id": "call_1", "name": tool, "content": result},
    ]
    return req


def echoing_planner(**kwargs):
    cfg = from_mapping({"extraction_account_id": "acct", "echo_answer": True,
                        "synthesise_only_echoable": False},
                       lambda name: {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get(name, ""))
    return planner(clef_none(), cfg=cfg, **kwargs)


def test_a_tool_result_that_answers_the_question_ends_the_turn_without_the_llm():
    subject = echoing_planner()
    subject._driving["s1"] = True
    subject._asked["s1"] = "what time is it?"   # the planner synthesised the call that just ran
    result, nxt = run(subject, request_after_tool(), **CTX)
    assert nxt.calls == []
    assert result.choices[0].message.content == "Sun Dec  7 20:15:02 CST 2026"
    assert result.choices[0].finish_reason == "stop"


def test_echo_is_off_unless_the_setting_is_on():
    subject = planner(clef_none())
    subject._driving["s1"] = True
    subject._asked["s1"] = "what time is it?"
    result, nxt = run(subject, request_after_tool(), **CTX)
    assert result == "llm-response" and len(nxt.calls) == 1


def test_a_document_is_never_pasted_at_the_user():
    long_output = "\n".join(f"row {n}" for n in range(30))
    subject = echoing_planner()
    subject._driving["s1"] = True
    subject._asked["s1"] = "what time is it?"
    result, nxt = run(subject, request_after_tool(result=long_output), **CTX)
    assert result == "llm-response" and len(nxt.calls) == 1


def test_a_tool_that_is_not_whitelisted_is_never_echoed():
    subject = echoing_planner()
    subject._driving["s1"] = True
    subject._asked["s1"] = "what time is it?"
    result, nxt = run(subject, request_after_tool(tool="web_search"), **CTX)
    assert result == "llm-response" and len(nxt.calls) == 1


def test_an_override_supplies_the_whole_call_and_skips_the_extractor():
    called = []
    overrides = {"time": {"args": {"zone": "utc"}}}

    def extract(state, fields, cfg, reference_date):
        called.append(fields)
        return {"answers": {}}

    result, nxt = run(planner(clef("time"), extract_fn=extract, overrides=overrides), request(), **CTX)
    assert called == [] and nxt.calls == []
    assert json.loads(result.choices[0].message.tool_calls[0].function.arguments) == {"zone": "utc"}


def test_the_same_synthesised_call_is_never_made_twice():
    """Measured: clef keeps answering the original question, so `date` ran six times in a row."""
    overrides = {"time": {"args": {"zone": "utc"}}}
    cfg = from_mapping({"extraction_account_id": "acct", "echo_answer": True,
                        "synthesise_only_echoable": False},
                       lambda name: {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get(name, ""))
    subject = planner(clef("time"), cfg=cfg, overrides=overrides)
    first = run(subject, request(), **CTX)[0]
    assert first.choices[0].message.tool_calls, "the first call runs"

    after = request_after_tool(result='{"output": "2026-12-07 20:44:02 CST", "exit_code": 0, "error": null}',
                               tool="terminal")
    after["messages"][1]["tool_calls"][0]["function"]["arguments"] = json.dumps({"zone": "utc"})
    result, nxt = run(subject, after, **CTX)
    assert nxt.calls == []
    assert result.choices[0].message.content == "2026-12-07 20:44:02 CST"


def test_a_tool_that_cannot_finish_the_turn_does_not_interrupt_the_model():
    """Measured: splicing calls into a coding task cost +26% tokens and three extra model turns."""
    default = from_mapping({"extraction_account_id": "acct"},
                       {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get)
    result, nxt = run(planner(clef("time"), cfg=default), request(), **CTX)
    assert result == "llm-response" and len(nxt.calls) == 1


def test_one_decision_per_conversation_not_per_frame():
    """Hermes gives every frame a new turn id; keying on it re-asked on every frame (5 calls/task)."""
    subject = planner(clef_none())
    run(subject, request(), **CTX)
    first = run(subject, request(), **CTX)[1]
    second = run(subject, request(), **CTX)[1]
    assert len(first.calls) == 1 and len(second.calls) == 1   # passed through, not re-decided


def test_a_later_frame_of_the_same_request_does_not_ask_again():
    """Three paid decisions on one coding turn: all payloads, all reaching the same conclusion."""
    subject = planner(clef_none())
    calls = []
    subject.decide_fn = lambda state, criteria, cfg: (calls.append(1), {"answers": {}})[1]
    run(subject, request(), **CTX)
    run(subject, request(), **CTX)
    assert len(calls) == 1, "the same request twice is one decision"


def test_no_decision_is_paid_when_no_tool_could_be_called_without_the_model():
    """The three slow rows were one paid call each on turns where the planner could not act."""
    def never(state, criteria, cfg):
        raise AssertionError("the decision must not be asked")

    tools = [{"type": "function", "function": {
        "name": "terminal", "description": "Run a shell command.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                       "required": ["command"]}}}]
    subject = planner(never)
    result, nxt = run(subject, request(tools=tools), **CTX)
    assert result == "llm-response" and len(nxt.calls) == 1


def test_a_canonical_call_earns_a_decision():
    tools = [{"type": "function", "function": {
        "name": "terminal", "description": "Run a shell command.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                       "required": ["command"]}}}]
    subject = planner(clef("terminal"), overrides={"terminal": {"args": {"command": "date"}}})
    result, nxt = run(subject, request(tools=tools), **CTX)
    assert result != "llm-response" and len(nxt.calls) == 0

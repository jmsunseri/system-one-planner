"""The gate authorises the planner's own calls and never blocks the model's."""

from __future__ import annotations

from system_one_planner.gate import Gate
from system_one_planner.plugin import make_tool_execution
from system_one_planner.respond import tool_call


class Next:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        return "tool-result"


def call(gate, tool, *, session="s1", turn="t1"):
    nxt = Next()
    result = make_tool_execution(gate)(tool, {"a": 1}, nxt, session_id=session, turn_id=turn)
    return result, nxt


def test_an_unclaimed_turn_is_never_touched():
    result, nxt = call(Gate(), "terminal")
    assert result == "tool-result"
    assert len(nxt.calls) == 1


def test_a_claimed_turn_never_refuses_the_models_own_tool():
    """The refusal was the bug: it told a working model to answer from results it did not have."""
    gate = Gate()
    gate.claim("s1", "t1")
    result, nxt = call(gate, "terminal")
    assert result == "tool-result"
    assert len(nxt.calls) == 1


def test_an_authorised_tool_runs_and_the_authorisation_is_consumed():
    gate = Gate()
    gate.claim("s1", "t1")
    gate.authorise("s1", "t1", "terminal")
    first, nxt = call(gate, "terminal")
    assert first == "tool-result" and len(nxt.calls) == 1
    assert gate.take("s1", "t1", "terminal") is False  # the single authorisation was used


def test_authorisation_does_not_leak_between_turns():
    gate = Gate()
    gate.claim("s1", "t1")
    gate.authorise("s1", "t1", "terminal")
    result, nxt = call(gate, "terminal", turn="t2")
    assert result == "tool-result"
    assert gate.take("s1", "t1", "terminal") is True


def test_clear_turn_releases_everything():
    gate = Gate()
    gate.claim("s1", "t1")
    gate.authorise("s1", "t1", "time")
    gate.clear_turn("s1", "t1")
    assert not gate.claimed("s1", "t1")
    assert call(gate, "time")[0] == "tool-result"


def test_planner_claims_and_authorises_on_the_extract_path():
    from system_one_planner.decisions import DecisionLog
    from system_one_planner.planner import Planner
    from system_one_planner.settings import from_mapping

    gate = Gate()
    cfg = from_mapping({"extraction_account_id": "acct", "synthesise_only_echoable": False},
                       lambda n: {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}.get(n, ""))
    tools = [{"type": "function", "function": {
        "name": "time", "description": "Read the clock.",
        "parameters": {"type": "object",
                       "properties": {"zone": {"type": "string", "enum": ["local"]}},
                       "required": ["zone"]}}}]
    planner = Planner(
        load_settings=lambda: cfg,
        decisions=DecisionLog(),
        gate=gate,
        decide_fn=lambda s, c, x: {"answers": {"needs_tool": {"noul": 0.9},
                                               "tool": {"choice": "time", "confidence": 0.9}}},
        extract_fn=lambda s, f, x, d: {"answers": {"zone": {"value": "local", "p_null": 1e-6,
                                                            "confidence": 0.9}}},
    )
    request = {"model": "m", "messages": [{"role": "user", "content": "what time is it?"}], "tools": tools}
    planner.on_llm_execution(request, lambda req: "llm", api_mode="chat_completions",
                             session_id="s1", turn_id="t1")
    assert gate.claimed("s1", "t1")
    assert gate.take("s1", "t1", "time") is True


def test_planner_does_not_claim_when_it_falls_through():
    from system_one_planner.decisions import DecisionLog
    from system_one_planner.planner import Planner
    from system_one_planner.settings import from_mapping

    gate = Gate()
    cfg = from_mapping({}, lambda n: "")
    planner = Planner(load_settings=lambda: cfg, decisions=DecisionLog(), gate=gate)
    request = {"model": "m", "messages": [{"role": "user", "content": "hi"}],
               "tools": [{"type": "function", "function": {"name": "time", "parameters": {}}}]}
    planner.on_llm_execution(request, lambda req: "llm", api_mode="chat_completions",
                             session_id="s1", turn_id="t1")
    assert not gate.claimed("s1", "t1")


def test_the_synthesised_call_shape_is_what_the_gate_authorises():
    """A guard on the contract the middleware relies on."""
    call = tool_call("time", {"zone": "local"})
    assert call.function["name"] == "time" if isinstance(call.function, dict) else call.function.name == "time"

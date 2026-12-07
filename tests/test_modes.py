"""The per-conversation switch: on, off, inherited by subagents, forgotten when they end."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from system_one_planner import modes as modes_mod
from system_one_planner.decisions import DecisionLog
from system_one_planner.ledger import Ledger
from system_one_planner.modes import OFF, ON, Modes
from system_one_planner.planner import PLANNER_API_MODE, Planner
from system_one_planner.plugin import make_planner_command, make_subagent_hooks, make_tool_execution
from system_one_planner.settings import from_mapping

from test_planner_paths import CTX, clairic, clef, request

CONFIG = {
    "extraction_account_id": "acct",
    "synthesise_only_echoable": False,
    "max_iterations": 6,
    "p_null_threshold": 0.15,
    "min_confidence": 0.5,
}
SECRETS = {"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}


def cfg():
    return from_mapping(CONFIG, lambda name: SECRETS.get(name, ""))


def planner(modes=None, decide_fn=None, gate=None, extract_fn=None):
    return Planner(
        load_settings=cfg,
        decisions=DecisionLog(),
        modes=modes,
        gate=gate,
        overrides={},
        decide_fn=decide_fn or clef("time"),
        extract_fn=extract_fn or clairic(zone="local"),
    )


class Next:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, req):
        self.calls.append(req)
        return "llm-response"


# -- the store -----------------------------------------------------------------------------------


def test_a_conversation_nobody_touched_runs_on_the_default():
    assert Modes().get("s1") == ON
    assert Modes(default=OFF).get("s1") == OFF


def test_a_choice_is_remembered_per_conversation_and_nothing_else_moves():
    modes = Modes()
    modes.set("s1", OFF)
    assert modes.get("s1") == OFF
    assert modes.get("s2") == ON
    assert modes.explicit() == {"s1": OFF}


def test_the_mode_is_normalised_so_the_command_can_echo_what_was_stored():
    modes = Modes()
    assert modes.set("s1", "  OFF ") == OFF
    assert modes.get("s1") == OFF


def test_an_unknown_mode_is_refused_rather_than_stored():
    with pytest.raises(ValueError):
        Modes().set("s1", "maybe")
    with pytest.raises(ValueError):
        Modes(default="maybe")


def test_silence_is_not_an_inherited_choice():
    modes = Modes()
    modes.inherit("parent", "child")
    assert modes.explicit() == {}
    assert modes.get("child") == ON


def test_a_child_inherits_the_parent_choice():
    modes = Modes()
    modes.set("parent", OFF)
    modes.inherit("parent", "child")
    assert modes.get("child") == OFF


def test_a_child_is_forgotten_so_a_finished_turn_leaves_nothing_behind():
    modes = Modes()
    modes.set("parent", OFF)
    modes.inherit("parent", "child")
    modes.forget("child")
    assert modes.explicit() == {"parent": OFF}
    assert modes.get("child") == ON


def test_the_memory_is_bounded_and_drops_the_oldest_choice():
    modes = Modes(max_sessions=2)
    modes.set("a", OFF)
    modes.set("b", OFF)
    modes.set("c", OFF)
    assert set(modes.explicit()) == {"b", "c"}


# -- the middleware ------------------------------------------------------------------------------


def test_off_hands_the_request_down_untouched():
    modes = Modes()
    modes.set("s1", OFF)
    req = request()
    before = json.dumps(req, sort_keys=True)
    nxt = Next()
    assert planner(modes).on_llm_execution(req, nxt, **CTX) == "llm-response"
    assert len(nxt.calls) == 1
    assert json.dumps(nxt.calls[0], sort_keys=True) == before


def test_off_never_calls_a_decision_model():
    def decide(*_args, **_kwargs):
        raise AssertionError("the decision model must not be called while the planner is off")

    modes = Modes()
    modes.set("s1", OFF)
    nxt = Next()
    planner(modes, decide_fn=decide).on_llm_execution(request(), nxt, **CTX)
    assert len(nxt.calls) == 1


def test_on_plans_as_before():
    modes = Modes()
    modes.set("s1", ON)
    nxt = Next()
    result = planner(modes).on_llm_execution(request(), nxt, **(CTX | {"session_id": "s1"}))
    assert nxt.calls == []
    assert result.choices[0].message.tool_calls[0].function.name == "time"


def test_a_conversation_that_chose_off_does_not_gate_a_turn_it_planned_before():
    """Turning it off mid-turn must not leave a claim behind for the gate to enforce."""
    modes = Modes()
    gate = __import__("system_one_planner.gate", fromlist=["Gate"]).Gate()
    modes.set("s1", OFF)
    nxt = Next()
    planner(modes).on_llm_execution(request(), nxt, **CTX)
    allow = make_tool_execution(gate)
    assert allow("terminal", {"command": "ls"}, lambda args: "ran", **{"session_id": "s1", "turn_id": "t1"}) == "ran"


# -- the command ---------------------------------------------------------------------------------


def command(tmp_path, modes=None, raw=""):
    modes = modes or Modes()
    ledger = Ledger(tmp_path / "spend.sqlite")
    handler = make_planner_command(DecisionLog(), ledger, SimpleNamespace(get_config=lambda k, d=None: d), modes)
    return handler(raw, session_id="s1"), modes


def test_the_command_turns_it_off_and_says_so(tmp_path):
    text, modes = command(tmp_path, raw="off")
    assert "off" in text
    assert modes.get("s1") == OFF


def test_the_command_turns_it_back_on(tmp_path):
    modes = Modes()
    modes.set("s1", OFF)
    text, modes = command(tmp_path, modes, raw="on")
    assert "on" in text
    assert modes.get("s1") == ON


def test_status_is_honest_about_a_conversation_with_no_choice(tmp_path):
    text, _ = command(tmp_path, raw="status")
    assert "on" in text.splitlines()[0]
    assert "default" in text


def test_status_reports_the_configured_models_and_limits(tmp_path):
    text, _ = command(tmp_path, raw="status")
    assert "clef:27b" in text
    assert "clairic" in text
    assert "iterations" in text


def test_an_unknown_option_lists_the_options_instead_of_changing_anything(tmp_path):
    text, modes = command(tmp_path, raw="maybe")
    assert "Unknown option" in text
    assert modes.explicit() == {}


def test_no_argument_still_prints_the_receipt(tmp_path):
    text, modes = command(tmp_path)
    assert "No decisions" in text or "Planner" in text
    assert modes.explicit() == {}


# -- the hooks -----------------------------------------------------------------------------------


def test_a_subagent_inherits_the_choice_and_loses_it_when_it_ends():
    modes = Modes()
    modes.set("parent", OFF)
    on_start, on_stop = make_subagent_hooks(modes)
    on_start(parent_session_id="parent", child_session_id="child", child_role="worker")
    assert modes.get("child") == OFF
    on_stop(parent_session_id="parent", child_session_id="child", child_status="ok")
    assert modes.explicit() == {"parent": OFF}


def test_hooks_tolerate_a_payload_that_omits_an_id():
    modes = Modes()
    on_start, on_stop = make_subagent_hooks(modes)
    on_start()
    on_stop()
    assert modes.explicit() == {}


def test_a_subagent_of_a_conversation_that_stayed_on_is_left_on():
    modes = Modes()
    on_start, _ = make_subagent_hooks(modes)
    on_start(parent_session_id="parent", child_session_id="child")
    assert modes.explicit() == {}
    assert modes.get("child") == ON


# -- the gate must follow the decision, not the attempt -------------------------------------------


def test_a_low_confidence_tool_choice_leaves_the_model_free():
    """The bug a benchmark found: an uncertain tool choice gated the turn and refused every real call."""
    from system_one_planner.gate import Gate

    gate = Gate()
    # needs_tool is high, but the tool choice is 0.05 — below the tool-choice floor, so the planner has no opinion.
    uncertain = lambda state, criteria, cfg: {"answers": {
        "needs_tool": {"type": "noul", "noul": 0.99},
        "tool": {"type": "choice", "choice": "time", "confidence": 0.05},
    }}
    planner(gate=gate, decide_fn=uncertain).on_llm_execution(request("build me a package"), Next(), **CTX)
    assert gate.claimed("s1", "t1") is False
    allow = make_tool_execution(gate)
    assert allow("terminal", {"command": "ls"}, lambda args: "ran", **{"session_id": "s1", "turn_id": "t1"}) == "ran"


def test_a_tool_the_planner_was_not_offered_leaves_the_model_free():
    from system_one_planner.gate import Gate

    gate = Gate()
    invented = lambda state, criteria, cfg: {"answers": {
        "needs_tool": {"type": "noul", "noul": 0.99},
        "tool": {"type": "choice", "choice": "deploy", "confidence": 0.99},
    }}
    planner(gate=gate, decide_fn=invented).on_llm_execution(request("deploy it"), Next(), **CTX)
    assert gate.claimed("s1", "t1") is False


def test_a_confident_no_tool_verdict_still_leaves_the_model_free():
    """It is an opinion about finishing, and enforcing it cost more than it saved."""
    from system_one_planner.gate import Gate

    gate = Gate()
    planner(gate=gate, decide_fn=clef("time", noul=0.02)).on_llm_execution(request("hello"), Next(), **CTX)
    assert gate.claimed("s1", "t1") is False
    allow = make_tool_execution(gate)
    assert allow("terminal", {"command": "ls"}, lambda args: "ran",
                 **{"session_id": "s1", "turn_id": "t1"}) == "ran"


def test_a_vendor_failure_mid_plan_releases_the_claim():
    """An extraction that dies must hand back a free turn, not a turn where every tool is refused."""
    from system_one_planner.errors import Transient
    from system_one_planner.gate import Gate

    gate = Gate()

    def broken(*_args, **_kwargs):
        raise Transient("vendor down")

    planner(gate=gate, extract_fn=broken).on_llm_execution(request("write hello to notes.txt"), Next(), **CTX)
    assert gate.claimed("s1", "t1") is False

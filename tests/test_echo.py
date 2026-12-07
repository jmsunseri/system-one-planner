"""The echo path: when a tool result may stand in for the model's reply."""

from __future__ import annotations

from system_one_planner.echo import echoable


def state(result="2026-12-07 20:15 CST", tool="terminal", iteration=1):
    return {"iteration": iteration, "tool_results": [{"tool": tool, "result": result}]}


def test_a_short_result_from_a_whitelisted_tool_is_echoable():
    assert echoable(state()) == "2026-12-07 20:15 CST"


def test_nothing_has_run_before_the_tool_there_is_nothing_to_echo():
    assert echoable(state(iteration=0)) is None
    assert echoable({"iteration": 1, "tool_results": []}) is None


def test_a_search_result_is_not_an_answer():
    assert echoable(state(tool="web_search")) is None


def test_a_failure_is_not_an_answer():
    assert echoable(state(result='{"exit_code": 1, "output": "no such file"}')) is None
    assert echoable(state(result="Traceback (most recent call last): boom")) is None


def test_a_listing_is_not_an_answer():
    assert echoable(state(result="\n".join(str(n) for n in range(20)))) is None


def test_a_blank_result_is_not_an_answer():
    assert echoable(state(result="   ")) is None


def test_hermes_tool_envelope_is_unwrapped_not_pasted():
    """Hermes stores a tool result as {"output": ..., "exit_code": 0, "error": null}."""
    wrapped = '{"output": "2026-12-07 20:23:37 CST (+0800)", "exit_code": 0, "error": null}'
    assert echoable(state(result=wrapped)) == "2026-12-07 20:23:37 CST (+0800)"


def test_a_failed_envelope_is_not_an_answer():
    assert echoable(state(result='{"output": "boom", "exit_code": 2, "error": "x"}')) is None

"""One clef request carries both questions; parsing is strict about an invented tool name."""

from __future__ import annotations

from system_one_planner.decide import GATE_ID, CHOICE_ID, parse, questions

CRITERIA = {"time": "Read the clock.", "web_search": "Search the web."}


def answers(noul=0.9, choice="time", confidence=0.8, probabilities=None):
    return {
        "answers": {
            GATE_ID: {"type": "noul", "noul": noul},
            CHOICE_ID: {
                "type": "choice",
                "choice": choice,
                "confidence": confidence,
                "probabilities": probabilities if probabilities is not None else {choice: confidence},
            },
        }
    }


def test_questions_carry_the_gate_and_every_offered_tool():
    body = questions(CRITERIA)
    assert body[GATE_ID]["type"] == "noul"
    assert body[CHOICE_ID]["type"] == "choice"
    assert body[CHOICE_ID]["criteria"] == CRITERIA


def test_parse_reads_the_documented_answer_shape():
    decision = parse(answers(), CRITERIA)
    assert decision.needs_tool == 0.9
    assert decision.tool == "time"
    assert decision.confidence == 0.8
    assert decision.probabilities == {"time": 0.8}
    assert decision.wants_tool


def test_an_invented_tool_is_no_tool():
    decision = parse(answers(choice="delete_everything"), CRITERIA)
    assert decision.tool is None
    assert not decision.wants_tool


def test_a_no_answer_is_no_tool():
    decision = parse(answers(noul=0.2), CRITERIA)
    assert decision.needs_tool == 0.2
    assert not decision.wants_tool


def test_missing_fields_never_raise():
    decision = parse({}, CRITERIA)
    assert decision.needs_tool == 0.0
    assert decision.tool is None
    assert decision.confidence == 0.0

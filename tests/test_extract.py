"""Answers become arguments only when clairic is confident, and generative arguments must be grounded."""

from __future__ import annotations

from system_one_planner.derive import plan_tool
from system_one_planner.extract import arguments, grounded, needs_llm, normalise, usable

TOOL = {
    "type": "function",
    "function": {
        "name": "write_file",
        "description": "Write a file.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
}


def body(**values):
    """One clairic answer per field: ``value`` plus ``p_null`` and ``confidence``."""
    return {"answers": {name: {"type": "text", "value": value, "p_null": 1e-6, "confidence": 0.99}
                        for name, value in values.items()}}


def test_normalise_reads_the_documented_answer_shape():
    answers = normalise({"answers": {"path": {"type": "text", "value": "a.txt", "p_null": 2e-6,
                                              "confidence": 0.98, "span": [3, 8]}}})
    assert answers["path"].value == "a.txt"
    assert answers["path"].span == (3, 8)
    assert answers["path"].present


def test_a_null_answer_is_not_usable():
    answers = normalise({"answers": {"content": {"type": "text", "value": None, "p_null": 0.9,
                                                "confidence": 0.99}}})
    assert not usable(answers["content"], p_null_threshold=0.15, min_confidence=0.5)


def test_grounding_accepts_a_span_or_a_verbatim_value():
    answers = normalise({"answers": {
        "a": {"value": "notes.txt", "p_null": 1e-6, "confidence": 0.9},
        "b": {"value": "hello", "p_null": 1e-6, "confidence": 0.9},
        "c": {"value": "rm -rf /", "p_null": 1e-6, "confidence": 0.9},
    }})
    text = "write hello to notes.txt"
    assert grounded(answers["a"], text)
    assert grounded(answers["b"], text)
    assert not grounded(answers["c"], text)


def test_generative_arguments_are_never_taken_from_the_extractor():
    """Even a quoted payload is the model's: "then say done" became a 4-byte file, written thrice."""
    plan = plan_tool(TOOL)
    answers = normalise(body(path="notes.txt", content="print('hi')"))
    args, missing, _dropped = arguments(plan, answers, "write print('hi') to notes.txt",
                                        p_null_threshold=0.15, min_confidence=0.5)
    assert args == {}
    assert missing == ["path", "content"]


def test_an_invented_payload_is_reported_missing():
    plan = plan_tool(TOOL)
    answers = normalise(body(path="notes.txt", content="print('hi')"))
    args, missing, _dropped = arguments(plan, answers, "write the script to notes.txt",
                                        p_null_threshold=0.15, min_confidence=0.5)
    assert args == {}
    assert missing == ["path", "content"]
    assert needs_llm(plan, missing)


def test_an_optional_argument_that_is_not_text_is_taken_or_dropped():
    tool = {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file.",
            "parameters": {"type": "object",
                           "properties": {"path": {"type": "string"},
                                          "offset": {"type": "integer"}},
                           "required": ["path"]},
        },
    }
    plan = plan_tool(tool)
    answers = normalise({"answers": {
        "path": {"value": "a.txt", "p_null": 1e-6, "confidence": 0.9},
        "offset": {"value": None, "p_null": 0.9, "confidence": 0.9},
    }})
    args, missing, dropped = arguments(plan, answers, "read a.txt", p_null_threshold=0.15,
                                       min_confidence=0.5)
    assert args == {}                    # path is text, so it belongs to the model
    assert missing == ["path"]
    assert dropped == ["offset"]


def test_an_empty_string_is_not_a_filled_argument():
    """Clairic returns "" with confidence when the field is absent; the model must write it instead."""
    from system_one_planner.extract import Answer, usable

    blank = Answer(value="", null_probability=0.0, confidence=0.99, span=None, raw={})
    assert usable(blank, p_null_threshold=0.15, min_confidence=0.5) is False
    spaced = Answer(value="   ", null_probability=0.0, confidence=0.99, span=None, raw={})
    assert usable(spaced, p_null_threshold=0.15, min_confidence=0.5) is False
    real = Answer(value="hi", null_probability=0.0, confidence=0.99, span=None, raw={})
    assert usable(real, p_null_threshold=0.15, min_confidence=0.5) is True


def test_a_generative_value_the_assistant_wrote_is_not_an_instruction():
    """The model said "done"; that is not a payload the planner may write on its behalf."""
    from system_one_planner.derive import plan_tool
    from system_one_planner.extract import Answer, arguments

    plan = plan_tool({"name": "write_file", "description": "Write a file.",
                      "parameters": {"type": "object",
                                     "properties": {"path": {"type": "string"},
                                                    "content": {"type": "string"}},
                                     "required": ["path", "content"]}})
    answers = {
        "path": Answer(value="/tmp/u.md", null_probability=0.0, confidence=0.99, span=None, raw={}),
        "content": Answer(value="done", null_probability=0.0, confidence=0.99, span=None, raw={}),
    }
    turn = "user: save two links\\nassistant: done\\ntool: ok"
    args, missing, _dropped = arguments(plan, answers, turn, p_null_threshold=0.15,
                                        min_confidence=0.5,
                                        user_text="save two links to /tmp/u.md")
    assert args.get("path") is None
    assert "content" not in args and missing == ["path", "content"]

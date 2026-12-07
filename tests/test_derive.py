"""Derivation: every assertion here is a rule the planner depends on, not an example."""

from __future__ import annotations

import json

from system_one_planner.derive import (
    EXTRACT,
    OPAQUE,
    PROBE,
    field_kind,
    field_spec,
    first_sentence,
    plan_tool,
    plan_tools,
    tool_criteria,
)


def tool(name="t", props=None, required=(), description="Does a thing."):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props or {}, "required": list(required)},
        },
    }


def test_first_sentence_is_one_line_and_bounded():
    assert first_sentence("Read a file.\n\nSupports offsets.") == "Read a file."
    assert len(first_sentence("x" * 500)) == 180


def test_criteria_use_the_first_sentence_and_fall_back_to_the_name():
    criteria = tool_criteria([tool("read_file", {"path": {"type": "string"}}, ["path"],
                                   description="Read a text file. Needs a path."),
                              tool("bare", description="")])
    assert criteria["read_file"] == "Read a text file."
    assert criteria["bare"] == "bare"


def test_enum_takes_its_options_in_the_enum_key():
    spec = field_spec("action", {"type": "string", "enum": ["create", "delete"],
                                 "description": "What to do."})
    assert spec == {"type": "enum", "enum": ["create", "delete"], "instructions": "What to do."}


def test_typed_scalars_map_one_to_one():
    assert field_spec("n", {"type": "integer"})["decimals"] == 0
    assert field_spec("n", {"type": "number"})["type"] == "number"
    assert field_spec("b", {"type": "boolean"})["type"] == "boolean"
    assert field_spec("d", {"type": "string", "format": "date"})["type"] == "date"


def test_string_list_maps_and_object_does_not():
    assert field_spec("urls", {"type": "array", "items": {"type": "string"}})["type"] == "list"
    assert field_spec("params", {"type": "object"}) is None
    assert field_spec("rows", {"type": "array", "items": {"type": "object"}}) is None


def test_plain_string_is_generative_and_probe_is_the_plan():
    plan = plan_tool(tool("write_file", {"path": {"type": "string"}, "content": {"type": "string"}},
                          ["path", "content"]))
    assert plan.kind == PROBE
    assert set(plan.generative) == {"path", "content"}
    assert set(plan.fields) == {"path", "content"}


def test_all_constrained_arguments_extract_directly():
    plan = plan_tool(tool("discord", {"action": {"type": "string", "enum": ["post", "edit"]}}, ["action"]))
    assert plan.kind == EXTRACT
    assert plan.fields["action"]["type"] == "enum"


def test_required_object_makes_the_tool_opaque():
    plan = plan_tool(tool("memory", {"operations": {"type": "array", "items": {"type": "object"}}},
                          ["operations"]))
    assert plan.kind == OPAQUE
    assert plan.opaque == ("operations",)


def test_a_tool_whose_only_payload_is_optional_and_structured_is_opaque():
    plan = plan_tool(tool("todo_list", {"todos": {"type": "array", "items": {"type": "object"}},
                                        "merge": {"type": "boolean"}}, []))
    assert plan.kind == OPAQUE


def test_a_no_argument_tool_extracts_to_nothing():
    plan = plan_tool(tool("read_window_below", {}, []))
    assert plan.kind == EXTRACT
    assert plan.fields == {}


def test_optional_plain_string_does_not_demote_the_tool():
    plan = plan_tool(tool("time", {"timezone": {"type": "string"}}, []))
    assert plan.kind == EXTRACT


def test_override_marks_an_argument_generative():
    plan = plan_tool(tool("mcp_thing", {"query": {"type": "string", "enum": ["a"]}}, ["query"]),
                     {"generative": ["query"]})
    assert plan.kind == PROBE
    assert "query" in plan.generative


def test_override_field_wins_over_derivation():
    plan = plan_tool(tool("odd", {"mode": {"type": "string"}}, ["mode"]),
                     {"fields": {"mode": {"type": "enum", "enum": ["fast", "slow"]}}})
    assert plan.kind == EXTRACT
    assert plan.fields["mode"]["enum"] == ["fast", "slow"]


def test_plan_tools_skips_nameless_and_keys_by_name():
    plans = plan_tools([tool("a", {"x": {"type": "boolean"}}, ["x"]), {"type": "function", "function": {}}])
    assert list(plans) == ["a"]


def test_field_kind_follows_the_spec_that_is_actually_sent():
    assert field_kind({"type": "enum", "enum": ["a"]}) == "constrained"
    assert field_kind({"type": "number"}) == "constrained"
    assert field_kind({"type": "text"}) == "plain"


def test_one_plain_string_is_the_models_to_write():
    """Justin's rule: a single ordinary string never goes to the extractor."""
    from system_one_planner.derive import worth_extracting

    single = plan_tool({"name": "terminal", "description": "Run a shell command.",
                        "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                                       "required": ["command"]}})
    assert single is not None and worth_extracting(single) is False


def test_several_constrained_arguments_are_extracted():
    from system_one_planner.derive import worth_extracting

    pair = plan_tool({"name": "search", "description": "Search.",
                      "parameters": {"type": "object",
                                     "properties": {"limit": {"type": "integer"},
                                                    "sort": {"type": "string", "enum": ["new", "old"]}},
                                     "required": ["limit", "sort"]}})
    assert pair is not None and worth_extracting(pair) is True


def test_a_single_constrained_value_is_extracted():
    from system_one_planner.derive import worth_extracting

    counted = plan_tool({"name": "list_issues", "description": "List issues.",
                         "parameters": {"type": "object",
                                        "properties": {"limit": {"type": "integer"}},
                                        "required": ["limit"]}})
    assert counted is not None and worth_extracting(counted) is True


def test_a_plan_the_model_must_finish_is_not_worth_extracting():
    """write_file needs a payload, so filling its path buys nothing — the call cannot be synthesised."""
    from system_one_planner.derive import worth_extracting

    both_text = plan_tool({"name": "write_file", "description": "Write a file.",
                           "parameters": {"type": "object",
                                          "properties": {"path": {"type": "string"},
                                                         "content": {"type": "string"}},
                                          "required": ["path", "content"]}})
    assert both_text is not None and worth_extracting(both_text) is False

    enum_and_text = plan_tool({"name": "tag", "description": "Tag a file.",
                               "parameters": {"type": "object",
                                              "properties": {"mode": {"type": "string", "enum": ["a", "b"]},
                                                             "note": {"type": "string"}},
                                              "required": ["mode", "note"]}})
    assert enum_and_text is not None and worth_extracting(enum_and_text) is False

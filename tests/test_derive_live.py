"""The derivation against Hermes' real tool surface, so drift upstream fails here and not in a turn."""

from __future__ import annotations

import pytest

from system_one_planner.derive import EXTRACT, OPAQUE, PROBE, plan_tools

pytest.importorskip("tools.registry")


@pytest.fixture(scope="module")
def plans():
    from tools.registry import discover_builtin_tools, registry

    discover_builtin_tools()
    names = sorted(registry._tools)
    tools = [{"type": "function", "function": registry.get_schema(name) or {"name": name}} for name in names]
    return plan_tools(tools)


def test_every_tool_gets_exactly_one_plan(plans):
    assert len(plans) >= 50
    assert all(plan.name == name for name, plan in plans.items())


def test_no_tool_is_left_unclassified(plans):
    kinds = {plan.kind for plan in plans.values()}
    assert kinds <= {EXTRACT, PROBE, OPAQUE}
    assert EXTRACT in kinds and PROBE in kinds and OPAQUE in kinds


def test_the_generative_tools_are_probed_not_extracted(plans):
    for name in ("terminal", "write_file", "execute_code", "browser_exec"):
        assert plans[name].kind == PROBE, name
    assert "command" in plans["terminal"].generative
    assert "content" in plans["write_file"].generative


def test_structured_meta_tools_are_opaque(plans):
    for name in ("memory", "todo_list", "skill_manage", "delegate_task"):
        assert plans[name].kind == OPAQUE, name


def test_enum_arguments_extract_directly(plans):
    discord = plans.get("discord")
    if discord is not None:
        assert discord.kind == EXTRACT
        assert discord.fields["action"]["type"] == "enum"


def test_a_plan_never_promises_a_field_it_cannot_fill(plans):
    for plan in plans.values():
        if plan.kind == OPAQUE:
            continue
        for arg, spec in plan.fields.items():
            assert spec.get("type") in {"text", "number", "boolean", "enum", "list", "date", "datetime"}, arg

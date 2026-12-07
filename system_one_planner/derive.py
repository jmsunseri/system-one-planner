"""Derive what to ask from the tool schemas Hermes already sends. No per-tool list.

Every argument is classified by one question: can this value be a span of the request?

* constrained (``enum``, ``boolean``, ``number``, ``list``, ``date``/``datetime``) -> clairic fills it;
* a plain string -> clairic is asked and its grounding decides: a span or a low ``p_null`` means the
  value was in what the user said (extract it), an ungrounded high ``p_null`` means it must be
  composed (the tool goes to the LLM);
* an object, or an array of anything but scalars -> not extractable at all, the LLM writes it.

The field shapes below were established against the live endpoint on 2026-12-07, not from docs:
``boolean``, ``list`` (``items: "text"``) and ``number`` (``decimals``) work as written, and ``enum``
takes its options in a key called ``enum`` — ``options``, ``values``, ``choices`` and ``criteria``
all fail with HTTP 422.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

EXTRACT = "EXTRACT"  # clairic fills every required argument
PROBE = "PROBE"  # clairic tries; an ungrounded answer hands the tool to the LLM
OPAQUE = "OPAQUE"  # not extractable; the LLM writes the arguments
FIXED = "FIXED"  # the call comes from settings: no extraction, no model

MAX_CRITERION_CHARS = 180
_DATE_FORMATS = {"date": "date", "date-time": "datetime"}
_SCALAR_LIST_ITEMS = {"string": "text", "integer": "number", "number": "number"}


@dataclass(frozen=True)
class ToolPlan:
    name: str
    kind: str
    question: str
    fields: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    extractable: tuple[str, ...] = ()
    generative: tuple[str, ...] = ()
    opaque: tuple[str, ...] = ()
    fixed_args: Mapping[str, Any] = field(default_factory=dict)

    @property
    def needs_clairic(self) -> bool:
        return self.kind in (EXTRACT, PROBE) and bool(self.fields)


def first_sentence(text: str, limit: int = MAX_CRITERION_CHARS) -> str:
    clean = " ".join((text or "").split())
    head = re.split(r"(?<=[.!?])\s", clean, maxsplit=1)[0] if clean else ""
    return head[:limit]


def _function(tool: Mapping[str, Any]) -> Mapping[str, Any]:
    function = tool.get("function")
    return function if isinstance(function, Mapping) else tool


def tool_criteria(tools: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """``{name: first sentence of its description}`` for every tool offered this turn."""
    out: dict[str, str] = {}
    for tool in tools:
        function = _function(tool)
        name = function.get("name")
        if isinstance(name, str) and name and name not in out:
            description = str(function.get("description") or name)
            override = (tool.get("extraction") or {}).get("criteria") if isinstance(tool, Mapping) else None
            out[name] = str(override) if override else first_sentence(description)
    return out


def _properties(tool: Mapping[str, Any]) -> tuple[dict[str, Any], set[str]]:
    params = _function(tool).get("parameters") or {}
    properties = params.get("properties") or {}
    required = {name for name in (params.get("required") or []) if name in properties}
    return dict(properties), required


def _instructions(name: str, spec: Mapping[str, Any]) -> str:
    text = str(spec.get("description") or "").strip()
    if text:
        return first_sentence(text, limit=400)
    return f"The `{name}` value for this call."


def field_spec(name: str, spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """A clairic field for one argument, or ``None`` when it cannot be extracted."""
    schema_type = spec.get("type")
    instructions = _instructions(name, spec)
    if schema_type == "string":
        if spec.get("enum"):
            return {"type": "enum", "enum": [str(value) for value in spec["enum"]], "instructions": instructions}
        if spec.get("format") in _DATE_FORMATS:
            return {"type": _DATE_FORMATS[str(spec["format"])], "instructions": instructions}
        return {"type": "text", "instructions": instructions}
    if schema_type == "boolean":
        return {"type": "boolean", "instructions": instructions}
    if schema_type == "integer":
        return {"type": "number", "decimals": 0, "instructions": instructions}
    if schema_type == "number":
        return {"type": "number", "instructions": instructions}
    if schema_type == "array":
        items = spec.get("items") or {}
        item_type = _SCALAR_LIST_ITEMS.get(str(items.get("type")))
        if item_type:
            return {"type": "list", "items": item_type, "instructions": instructions}
    return None


_CONSTRAINED_FIELD_TYPES = {"enum", "number", "boolean", "list", "date", "time", "datetime", "duration"}


def field_kind(spec: Mapping[str, Any]) -> str:
    """``constrained`` or ``plain`` for a clairic field spec (the shape actually sent)."""
    return "constrained" if str(spec.get("type")) in _CONSTRAINED_FIELD_TYPES else "plain"


def worth_extracting(plan: ToolPlan) -> bool:
    """Justin's routing rule, as code: one ordinary string is the model's to write.

    "if the only input is an ordinary string then use an llm 100% of the time. if there are multiple
    arguments then extract." A plain string is the one kind extraction cannot add anything to when
    the user did not say it — and a single-argument tool is the shape where the extractor used to run
    for a second and then hand the value back to the model anyway.
    """
    if not plan.fields:
        return False
    if any(name in plan.generative for name in plan.required):
        # A required payload is the model's, so the call can never be synthesised: paying the extractor
        # to fill the other half buys nothing, and $0.011 a run was exactly that on the research task.
        return False
    if len(plan.required) > 1:
        return True
    if not plan.required:
        return any(name not in plan.generative for name in plan.fields)
    return any(name not in plan.generative for name in plan.required)


def plan_tool(tool: Mapping[str, Any], override: Mapping[str, Any] | None = None) -> ToolPlan:
    """One tool's plan. ``override`` is the escape hatch for a tool that lies about itself."""
    function = _function(tool)
    name = str(function.get("name") or "")
    properties, required = _properties(tool)
    override = dict(override or {})
    fixed = override.get("args")
    if isinstance(fixed, Mapping) and fixed:
        # A tool with a known call ("what time is it" is always `date`): the command lives in settings,
        # so the planner can answer with a call it never has to extract or ask the model to write.
        missing = sorted(str(arg) for arg in required if str(arg) not in fixed)
        if not missing:
            return ToolPlan(
                name=name,
                kind=FIXED,
                question=first_sentence(_function(tool).get("description") or ""),
                required=tuple(sorted(str(arg) for arg in required)),
                fixed_args={str(key): value for key, value in fixed.items()},
            )
    forced_generative = {str(arg) for arg in (override.get("generative") or [])}
    forced_fields = override.get("fields") or {}

    fields: dict[str, dict[str, Any]] = {}
    extractable: list[str] = []
    generative: list[str] = []
    opaque: list[str] = []

    for arg, spec in properties.items():
        if not isinstance(spec, Mapping):
            opaque.append(arg)
            continue
        if arg in forced_generative:
            generative.append(arg)
            continue
        if arg in forced_fields and isinstance(forced_fields[arg], Mapping):
            field_spec_value: dict[str, Any] | None = dict(forced_fields[arg])
        else:
            field_spec_value = field_spec(arg, spec)
        if field_spec_value is None:
            opaque.append(arg)
            continue
        fields[arg] = field_spec_value
        (extractable if field_kind(field_spec_value) == "constrained" else generative).append(arg)

    # Only required arguments can block a tool: an optional argument that clairic cannot ground is
    # simply dropped at runtime, which is what "optional" means. The exception is a tool whose only
    # payload is an optional structured argument (``todo_list(todos)``): nothing required means we
    # would call it with no arguments at all, so it belongs to the LLM.
    if any(arg in required for arg in opaque) or (not required and opaque):
        kind = OPAQUE
    elif any(arg in required for arg in generative):
        kind = PROBE
    else:
        kind = EXTRACT
    return ToolPlan(
        name=name,
        kind=kind,
        question=first_sentence(str(function.get("description") or name)),
        fields=fields,
        required=tuple(sorted(required)),
        extractable=tuple(extractable),
        generative=tuple(generative),
        opaque=tuple(opaque),
    )


def plan_tools(
    tools: Iterable[Mapping[str, Any]], overrides: Mapping[str, Any] | None = None
) -> dict[str, ToolPlan]:
    overrides = overrides or {}
    plans: dict[str, ToolPlan] = {}
    for tool in tools:
        name = str(_function(tool).get("name") or "")
        if not name:
            continue
        override = overrides.get(name) if isinstance(overrides.get(name), Mapping) else None
        plans[name] = plan_tool(tool, override)
    return plans

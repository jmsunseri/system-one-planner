"""Ask the user instead of inventing a value clairic could not find.

Only for arguments the user alone can supply: an enum, a date, a number. A generative argument is
never asked about — the LLM writes it (the creative window). And a field is never defaulted.
"""

from __future__ import annotations

from typing import Any, Mapping

from .extract import Answer
from .derive import ToolPlan

CLARIFY_TOOL = "clarify"


def asked_for(plan: ToolPlan, missing: list[str]) -> list[str]:
    """The missing fields that need the user: everything clairic could not fill and the LLM must not write."""
    return [name for name in missing if name not in plan.generative]


def question_for(plan: ToolPlan, name: str, answers: Mapping[str, Answer]) -> dict[str, Any]:
    options = plan.fields.get(name, {}).get("enum")
    if isinstance(options, list) and options:
        choices = [str(option) for option in options][:4]
        return {"question": f"Which {name} should I use?", "choices": choices}
    heard = [f"{field}={answer.value}" for field, answer in answers.items() if answer.value is not None]
    heard_text = f" (I understood {', '.join(heard[:3])})" if heard else ""
    return {"question": f"What should I use for {name}?{heard_text}"}


def payload(plan: ToolPlan, missing: list[str], answers: Mapping[str, Answer]) -> dict[str, Any]:
    """A tool call for Hermes' ``clarify``: structured questions, no model involved."""
    return {"questions": [question_for(plan, name, answers) for name in missing]}


def find_tool(tools: list[Mapping[str, Any]]) -> bool:
    for tool in tools:
        function = tool.get("function") if isinstance(tool, Mapping) else None
        block = function if isinstance(function, Mapping) else tool
        if block.get("name") == CLARIFY_TOOL:
            return True
    return False


def allowed(mode: str, offered: bool) -> bool:
    """``auto`` uses the clarify tool when it is offered, ``tool`` insists, ``prose`` never does."""
    return offered and mode in ("auto", "tool")

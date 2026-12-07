"""One clef request per iteration: the gate and the choice travel together.

Clef takes 1–64 questions, so "does this need a tool?" and "which tool?" cost one round-trip instead
of two, and the choice answer is simply ignored when the gate says no.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

GATE_ID = "needs_tool"
CHOICE_ID = "tool"
GATE_THRESHOLD = 0.5


@dataclass(frozen=True)
class Decision:
    needs_tool: float
    tool: str | None
    confidence: float
    probabilities: Mapping[str, float]
    raw: Mapping[str, Any]

    @property
    def wants_tool(self) -> bool:
        return self.needs_tool >= GATE_THRESHOLD and self.tool is not None


def questions(criteria: Mapping[str, str]) -> dict[str, Any]:
    return {
        GATE_ID: {
            "type": "noul",
            "instructions": (
                "Does `request` ask for an action one of the criteria tools can perform? Yes for any "
                "read, write, run, fetch or store action. No for chat, opinions or explanations."
            ),
        },
        CHOICE_ID: {
            "type": "choice",
            "instructions": (
                "Which single tool should run next to make progress on `request`? Choose one of the "
                "criteria; never invent a tool that is not listed."
            ),
            "criteria": dict(criteria),
        },
    }


def parse(body: Mapping[str, Any], criteria: Mapping[str, str]) -> Decision:
    """Read the two answers. A tool outside the offered set is treated as no tool at all."""
    answers = body.get("answers") or {}
    gate = answers.get(GATE_ID) or {}
    choice = answers.get(CHOICE_ID) or {}

    needs_tool = gate.get("noul")
    needs_tool = float(needs_tool) if isinstance(needs_tool, (int, float)) else 0.0

    tool = choice.get("choice")
    if not isinstance(tool, str) or tool not in criteria:
        tool = None
    confidence = choice.get("confidence")
    confidence = float(confidence) if isinstance(confidence, (int, float)) else 0.0
    probabilities = {
        str(name): float(value)
        for name, value in (choice.get("probabilities") or {}).items()
        if isinstance(value, (int, float))
    }
    return Decision(
        needs_tool=needs_tool,
        tool=tool,
        confidence=confidence,
        probabilities=probabilities,
        raw=dict(body),
    )

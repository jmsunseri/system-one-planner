"""Clairic answers, normalised, and the one judgement that turns them into tool arguments.

A value is used when clairic is confident it exists. A *generative* argument (a plain string the user
did not say) additionally has to be grounded — a real span of the text we sent — because an ungrounded
"answer" there is the model inventing a shell command, which is the one failure this design cannot
afford.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .derive import EXTRACT, PROBE, ToolPlan


@dataclass(frozen=True)
class Answer:
    value: Any
    null_probability: float
    confidence: float
    span: tuple[int, int] | None
    raw: Mapping[str, Any]

    @property
    def present(self) -> bool:
        return self.value is not None


def _number(value: Any, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def _span(answer: Mapping[str, Any]) -> tuple[int, int] | None:
    span = answer.get("span")
    if isinstance(span, (list, tuple)) and len(span) == 2 and all(isinstance(v, int) for v in span):
        return int(span[0]), int(span[1])
    return None


def normalise(body: Mapping[str, Any]) -> dict[str, Answer]:
    answers = body.get("answers") or {}
    out: dict[str, Answer] = {}
    for name, answer in answers.items():
        if not isinstance(answer, Mapping):
            continue
        out[str(name)] = Answer(
            value=answer.get("value"),
            null_probability=_number(answer.get("p_null"), 1.0),
            confidence=_number(answer.get("confidence"), 0.0),
            span=_span(answer),
            raw=dict(answer),
        )
    return out


def usable(answer: Answer, *, p_null_threshold: float, min_confidence: float) -> bool:
    if not answer.present:
        return False
    if answer.null_probability > p_null_threshold:
        return False
    if answer.confidence < min_confidence:
        return False
    # An empty value is not a value. Clairic will happily return "" with a high confidence when the
    # field is absent from the request; taken at face value that produced four-byte files written by
    # the planner itself, without the model ever being asked.
    if isinstance(answer.value, str) and not answer.value.strip():
        return False
    return True


def grounded(answer: Answer, text: str) -> bool:
    """A span of the text we sent, or the value appearing in it verbatim."""
    if answer.span is not None:
        start, end = answer.span
        if 0 <= start < end <= len(text):
            return True
    return isinstance(answer.value, str) and bool(answer.value) and answer.value in text


def arguments(
    plan: ToolPlan,
    answers: Mapping[str, Answer],
    text: str,
    *,
    p_null_threshold: float,
    min_confidence: float,
    user_text: str | None = None,
) -> tuple[dict[str, Any], list[str], list[str]]:
    """``(args, missing_required, dropped_optional)``.

    A constrained argument is taken when clairic is confident. A generative one must also be grounded:
    if it is not, a required one hands the tool to the LLM and an optional one is simply dropped.

    A generative value must be grounded in what the *user* said, not in the rendered turn. The turn
    carries the model's own words, so "done" from its previous reply was grounded, extracted, and
    written to the file three times over — a payload the assistant wrote is not an instruction.
    """
    reference = text if user_text is None else user_text
    args: dict[str, Any] = {}
    missing: list[str] = []
    dropped: list[str] = []
    generative = set(plan.generative)

    for name, _spec in plan.fields.items():
        answer = answers.get(name)
        # A generative value is never taken from the extractor. "Save the links, then say done" made
        # clairic answer ``content="done"`` — grounded in the request, and wrong — and the planner
        # wrote it into the file three times. Text the user did not dictate is the model's to write;
        # the planner only fills values it can quote from a closed set.
        ok = (
            answer is not None
            and name not in generative
            and usable(answer, p_null_threshold=p_null_threshold, min_confidence=min_confidence)
        )
        if ok and answer is not None:
            args[name] = answer.value
        elif name in plan.required:
            missing.append(name)
        else:
            dropped.append(name)
    return args, missing, dropped


def needs_llm(plan: ToolPlan, missing: list[str]) -> bool:
    """A missing required argument on a PROBE tool is a composition job, not a clarification."""
    return plan.kind == PROBE and bool(missing)


__all__ = ["Answer", "arguments", "grounded", "needs_llm", "normalise", "usable", "EXTRACT", "PROBE"]

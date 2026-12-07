"""The planner: one ``llm_execution`` frame per Hermes loop iteration.

Order of the checks matters, and each one falls through to Hermes' normal LLM request rather than
guessing:

1. not ``chat_completions`` -> inert (a foreign response shape is never emitted);
2. no tools offered this turn -> inert;
3. decision credential missing -> inert;
4. planner iteration budget spent -> inert;
5. clef says no tool -> inert (the LLM renders prose);
6. clef says tool + extractable -> clairic fills the arguments, the tool call is returned;
7. clef says tool + creative -> the LLM authors the payload through a forced ``tool_choice``;
8. any vendor failure -> inert, logged.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from . import settings as settings_mod
from .decisions import DecisionLog

logger = logging.getLogger(__name__)

PLANNER_API_MODE = "chat_completions"


class Planner:
    def __init__(self, *, load_settings: Callable[[], settings_mod.Settings], decisions: DecisionLog) -> None:
        self.load_settings = load_settings
        self.decisions = decisions

    def on_llm_execution(
        self, request: dict[str, Any], next_call: Callable[[dict[str, Any]], Any], **context: Any
    ) -> Any:
        if context.get("api_mode") != PLANNER_API_MODE:
            return next_call(request)
        if not (request.get("tools") or []):
            return next_call(request)
        try:
            configured = self.load_settings().decision.usable
        except Exception as error:  # a broken config read must never break a turn
            logger.warning("system-one-planner: settings unreadable (%s); falling through", error)
            return next_call(request)
        if not configured:
            return next_call(request)
        # Phase 3 replaces this fall-through with state -> clef -> clairic -> synthesized tool call.
        return next_call(request)


def make_llm_execution(ctx: Any, *, decisions: DecisionLog, **_: Any):
    planner = Planner(load_settings=lambda: settings_mod.load(ctx), decisions=decisions)
    return planner.on_llm_execution

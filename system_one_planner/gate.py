"""Per-turn authorisation for tool calls, so the renderer cannot pick a tool the planner did not choose.

Hermes sends the full tool list on the render path too — the cache-safe choice, because
``tool_choice="none"`` rewrites tool history and busts the prompt cache
(``agent/tool_history_as_text.py:32``). This gate is what makes "the LLM may not choose a tool" true
without touching the request bytes.

Only a turn the planner *claimed* is gated. A frame the planner fell through on (no key, wrong api
mode, vendor failure) leaves the turn ungated, so stock Hermes keeps working.

``Gate`` implements ``__len__``, so a fresh instance is **falsy**. Callers must test ``is not None``,
never truthiness — a truthiness check silently disabled the gate once, and the tests caught it.
"""

from __future__ import annotations

from collections import Counter
from threading import Lock

REFUSAL = "The planner did not choose a tool. Answer in prose from the results you already have."


class Gate:
    def __init__(self) -> None:
        self._refusals: dict[tuple[str, str], int] = {}
        self._allowed: dict[tuple[str, str], Counter[str]] = {}
        self._lock = Lock()

    @staticmethod
    def _key(session_id: str, turn_id: str) -> tuple[str, str]:
        return (str(session_id or ""), str(turn_id or ""))

    def claim(self, session_id: str, turn_id: str) -> None:
        """The planner owns this turn: from here, unauthorised calls are refused.

        The refusal budget resets on every claim, so it is one per planner frame (iteration), not one
        for the whole turn: a long turn must not permanently open the gate after a single stray call.
        """
        with self._lock:
            self._refusals[self._key(session_id, turn_id)] = 0

    def claimed(self, session_id: str, turn_id: str) -> bool:
        with self._lock:
            return self._key(session_id, turn_id) in self._refusals

    def authorise(self, session_id: str, turn_id: str, tool_name: str) -> None:
        with self._lock:
            self._allowed.setdefault(self._key(session_id, turn_id), Counter())[tool_name] += 1

    def take(self, session_id: str, turn_id: str, tool_name: str) -> bool:
        """Consume one authorisation. A second identical call needs a second decision."""
        with self._lock:
            bucket = self._allowed.get(self._key(session_id, turn_id))
            if not bucket or bucket[tool_name] <= 0:
                return False
            bucket[tool_name] -= 1
            return True

    def refuse(self, session_id: str, turn_id: str) -> int:
        """Count a refusal and return which one this is (1 = first)."""
        with self._lock:
            key = self._key(session_id, turn_id)
            self._refusals[key] = self._refusals.get(key, 0) + 1
            return self._refusals[key]

    def clear_turn(self, session_id: str, turn_id: str) -> None:
        with self._lock:
            self._allowed.pop(self._key(session_id, turn_id), None)
            self._refusals.pop(self._key(session_id, turn_id), None)

    def __len__(self) -> int:
        with self._lock:
            return sum(sum(bucket.values()) for bucket in self._allowed.values())

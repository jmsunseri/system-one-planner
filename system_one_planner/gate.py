"""Per-turn authorisation for the tool calls the *planner* makes, and nothing else.

Hermes sends the full tool list on every frame — the cache-safe choice, because ``tool_choice="none"``
rewrites tool history and busts the prompt cache (``agent/tool_history_as_text.py:32``). When the
planner can fill a call itself it answers with that call and authorises exactly one execution of it;
the gate is how the middleware knows an execution was the planner's rather than the model's.

It used to do more: a claimed turn refused any tool the model chose, on the theory that a confident
"no tool" should stop the model from inventing one. Every failure the benchmark found came from that
refusal — a 27B opinion about whether work was finished, enforced against a model that could see the
tool results. ``research-save`` spent four turns writing four-byte files because the refusal message
told it to answer from results it did not have. The gate now never blocks: it only says yes.

``Gate`` implements ``__len__``, so a fresh instance is **falsy**. Callers must test ``is not None``,
never truthiness — a truthiness check silently disabled the gate once, and the tests caught it.
"""

from __future__ import annotations

from collections import Counter
from threading import Lock


class Gate:
    def __init__(self) -> None:
        self._claimed: set[tuple[str, str]] = set()
        self._allowed: dict[tuple[str, str], Counter[str]] = {}
        self._lock = Lock()

    @staticmethod
    def _key(session_id: str, turn_id: str) -> tuple[str, str]:
        return (str(session_id or ""), str(turn_id or ""))

    def claim(self, session_id: str, turn_id: str) -> None:
        """The planner is answering this frame with a call of its own."""
        with self._lock:
            self._claimed.add(self._key(session_id, turn_id))

    def claimed(self, session_id: str, turn_id: str) -> bool:
        with self._lock:
            return self._key(session_id, turn_id) in self._claimed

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

    def clear_turn(self, session_id: str, turn_id: str) -> None:
        with self._lock:
            self._claimed.discard(self._key(session_id, turn_id))
            self._allowed.pop(self._key(session_id, turn_id), None)

    def __len__(self) -> int:
        with self._lock:
            return sum(sum(bucket.values()) for bucket in self._allowed.values())

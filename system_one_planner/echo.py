"""A turn that answers itself: echo the tool result instead of asking the model to repeat it.

The plugin's premise is that the LLM is for creative work. A turn that ran one tool and has nothing
left to do is not creative work — asking the model to restate ``date`` costs a round trip and, at
Hermes' prompt size, ~16k input tokens for a sentence the tool already wrote.

Three gates, because this is the one path where the plugin writes user-facing text:

- **whitelisted tools only** — a result whose text *is* the answer (a command's stdout, a file's
  contents). Never a search result the model has to read, never a written file.
- **shape** — short, single block, no failure. A 3000-line dump is a bug, not an answer.
- **clef must say "no tool" on that frame**, which is only asked once something has already run.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

# Tools whose raw result is the answer a user asked for. Kept deliberately tiny.
ECHO_TOOLS = frozenset({"terminal", "read_file", "process_manage"})

# A result longer than this is a document, not an answer; the model should summarise it.
ECHO_MAX_CHARS = 400

FAILURES = ("Traceback (most recent call last)", "\"exit_code\": 1", "\"exit_code\": 2")


def _payload_text(text: str) -> str | None:
    """The answer inside a tool envelope, or the text itself; ``None`` when it is a failure.

    Hermes wraps a tool's output as ``{"output": …, "exit_code": 0, "error": null}``. Echoing that
    envelope is noise, and its ``"error": null`` reads like a failure to anything matching on the
    word — unwrap it and judge the answer.
    """
    try:
        payload: Any = json.loads(text)
    except (ValueError, TypeError):
        return None if any(marker in text for marker in FAILURES) else text
    if not isinstance(payload, Mapping):
        return text
    if payload.get("exit_code") not in (None, 0) or payload.get("error"):
        return None
    for key in ("output", "result", "content", "stdout"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def echoable(state: Mapping[str, Any], *, allowed: frozenset[str] = ECHO_TOOLS,
             max_chars: int = ECHO_MAX_CHARS) -> str | None:
    """The last tool result, when it can stand alone as the reply. ``None`` otherwise."""
    if int(state.get("iteration") or 0) < 1:
        return None  # nothing has run: this is the model's turn to speak
    results = state.get("tool_results") or []
    if not results:
        return None
    last = results[-1]
    if str(last.get("tool") or "") not in allowed:
        return None
    text = str(last.get("result") or "").strip()
    if not text:
        return None
    answer = _payload_text(text)
    if answer is None or len(answer) > max_chars:
        return None
    if answer.count("\n") > 12:
        return None  # a table or a listing, not a sentence
    return answer

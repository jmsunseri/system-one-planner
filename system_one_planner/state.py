"""What the decision model is allowed to see: this turn's request and its tool results, nothing else.

Never the system prompt, never memory, never the skill index — those belong to the renderer, and
sending them here would make every decision pay for them. The input list is only read; the planner's
cache-safety rule is that history is append-only and this module never rewrites it.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

MAX_REQUEST_CHARS = 4000
MAX_ASSISTANT_CHARS = 1000


def text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, Mapping) and part.get("type") in (None, "text"):
                parts.append(str(part.get("text") or ""))
        return "\n".join(parts)
    return "" if content is None else str(content)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]} …[cut]"


def build_state(
    messages: Iterable[Mapping[str, Any]], *, max_results: int = 6, max_chars: int = 2000
) -> dict[str, Any]:
    """The newest user turn onwards: the request, what the assistant said, and this turn's tool results."""
    rows = list(messages)
    start = 0
    for index in range(len(rows) - 1, -1, -1):
        if rows[index].get("role") == "user" and text_of(rows[index].get("content")).strip():
            start = index
            break

    names: dict[str, str] = {}
    results: list[dict[str, str]] = []
    assistant_said: str | None = None
    iteration = 0

    for message in rows[start + 1:]:
        role = message.get("role")
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                function = (call or {}).get("function") or {}
                if function.get("name"):
                    names[str(call.get("id") or "")] = str(function["name"])
                    iteration += 1
            said = text_of(message.get("content")).strip()
            if said:
                assistant_said = _clip(said, MAX_ASSISTANT_CHARS)
        elif role == "tool":
            results.append({
                "tool": names.get(str(message.get("tool_call_id") or ""), "tool"),
                "result": _clip(text_of(message.get("content")).strip(), max_chars),
            })

    return {
        "request": _clip(text_of(rows[start].get("content")).strip(), MAX_REQUEST_CHARS),
        "assistant_said": assistant_said,
        "tool_results": results[-max_results:],
        "iteration": iteration,
    }


def state_text(state: Mapping[str, Any]) -> str:
    """The string a clairic span points into: the request plus what has come back so far."""
    parts = [str(state.get("request") or "")]
    said = state.get("assistant_said")
    if said:
        parts.append(str(said))
    for row in state.get("tool_results") or []:
        parts.append(f"[{row.get('tool')}] {row.get('result')}")
    return "\n".join(part for part in parts if part)


MAX_EXTRACT_CHARS = 2000


def extract_state(state: Mapping[str, Any], *, max_chars: int = MAX_EXTRACT_CHARS) -> str:
    """The small string clairic reads: the request, the last thing said, the last tool result.

    Extraction answers one question — which words in the request fill this argument — so the whole
    transcript is both expensive (clairic re-reads whatever it is handed, once per pass) and noisy.
    The assistant line keeps a pronoun like "that one" resolvable; the last tool result keeps a
    follow-up grounded. Older turns are dropped.
    """
    parts = [str(state.get("request") or "")]
    said = state.get("assistant_said")
    if said:
        parts.append(f"Assistant said: {said}")
    results = state.get("tool_results") or []
    if results:
        parts.append(f"[{results[-1].get('tool')}] {results[-1].get('result')}")
    return _clip("\n".join(part for part in parts if part), max_chars)


MAX_WIRE_CHARS = 8000


def wire_state(state: Mapping[str, Any]) -> str:
    """The text both models actually read.

    Clairic rejects an object state outright ("'string' not in 'object'"), and clef's gate was
    measurably worse on the same content sent as an object, so one rendered string serves both.
    """
    lines = [f"Request: {state.get('request') or ''}"]
    said = state.get("assistant_said")
    if said:
        lines.append(f"Assistant said: {said}")
    results = state.get("tool_results") or []
    if results:
        lines.append("Tool results so far:")
        lines.extend(f"- [{row.get('tool')}] {row.get('result')}" for row in results)
    else:
        lines.append("No tool has run yet.")
    return _clip("\n".join(lines), MAX_WIRE_CHARS)

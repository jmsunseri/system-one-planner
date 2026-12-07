"""Liquid's System One extractor: ``POST {base_url}/decisions/v1/systemone`` with typed questions.

Not the same contract as clairic. Liquid takes ``{model, state, questions}`` — one typed question per
argument — where clairic takes ``fields`` in its own schema. So this module is an adapter in both
directions: clairic-shaped field specs become Liquid questions on the way out, and Liquid answers are
rewritten into the clairic answer shape on the way in, so ``extract.normalise`` and every caller stay
unchanged.

Two limits are deliberate, not oversights:

* Liquid's type set is smaller (no ``list`` or ``object``), so those arguments are reported by
  :func:`unsupported` and the planner hands them to the LLM instead of sending a string where an
  array belongs;
* the response envelope and the price are **unverified** — this module has no live fixture yet. It
  parses tolerantly (``value`` or ``choice``, ``p_null`` or ``noul``) and never raises on a missing
  ``usage`` block.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from ..errors import AuthError, PlannerError, Throttled, Transient, redact
from . import http

SYSTEM_ONE_PATH = "/decisions/v1/systemone"
TIMEOUT_S = 30.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024

Post = Callable[[str, bytes, dict[str, str], float], tuple[int, dict, bytes]]

#: The field shapes Liquid documents. Anything else is reported by :func:`unsupported`.
NATIVE = {"text": "text", "enum": "choice", "number": "number", "boolean": "boolean",
          "date": "date", "datetime": "datetime"}

_FALLBACK_INSTRUCTIONS = "The `{name}` value for this call."


def unsupported(fields: Mapping[str, Any]) -> tuple[str, ...]:
    """Field names Liquid cannot fill natively — lists, objects, durations and anything unknown."""
    return tuple(
        name for name, spec in fields.items()
        if str((spec or {}).get("type") or "text") not in NATIVE
    )


def question(name: str, spec: Mapping[str, Any]) -> dict[str, Any]:
    kind = NATIVE.get(str(spec.get("type") or "text"), "text")
    asked: dict[str, Any] = {
        "type": kind,
        "instructions": str(spec.get("instructions") or _FALLBACK_INSTRUCTIONS.format(name=name)),
    }
    if kind == "choice":
        options = spec.get("enum") or []
        asked["criteria"] = {str(option): str(option) for option in options}
    decimals = spec.get("decimals")
    if kind == "number" and isinstance(decimals, int):
        asked["decimals"] = decimals
    return asked


def questions(fields: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {name: question(name, spec or {}) for name, spec in fields.items()}


def body(model: str, state: Any, fields: Mapping[str, Any]) -> dict[str, Any]:
    return {"model": model, "state": state, "questions": questions(fields)}


def _number(value: Any, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def _answer(raw: Mapping[str, Any]) -> dict[str, Any]:
    """One Liquid answer, rewritten into the clairic shape ``extract.normalise`` already reads."""
    value = raw.get("value", raw.get("choice"))
    confidence = _number(raw.get("confidence"), 1.0 if value is not None else 0.0)
    if "p_null" in raw:
        p_null = _number(raw.get("p_null"), 1.0)
    elif "noul" in raw:
        p_null = _number(raw.get("noul"), 1.0)
    else:
        p_null = 0.0 if value is not None else 1.0
    out: dict[str, Any] = {"type": raw.get("type") or "text", "value": value,
                           "p_null": p_null, "confidence": confidence}
    if isinstance(raw.get("span"), (list, tuple)):
        out["span"] = list(raw["span"])
    return out


def extract(
    *,
    base_url: str,
    api_key: str,
    model: str,
    state: Any,
    fields: Mapping[str, Any],
    reference_date: str | None = None,
    post: Post = http.post_json,
    timeout_s: float = TIMEOUT_S,
) -> dict[str, Any]:
    """One extraction request. Returns clairic-shaped ``{"answers": ...}`` plus whatever usage came back."""
    if not (base_url and api_key and model):
        raise AuthError("the Liquid extractor is not configured (base_url, model and key are required)")
    url = base_url.rstrip("/") + SYSTEM_ONE_PATH
    payload = body(model, state, fields)
    if reference_date:
        payload["reference_date"] = reference_date
    raw = json.dumps(payload, ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    last: PlannerError | None = None
    for attempt in range(2):
        status, _, content = post(url, raw, headers, timeout_s)
        if len(content) > MAX_RESPONSE_BYTES:
            raise PlannerError(f"Liquid response larger than {MAX_RESPONSE_BYTES} bytes")
        try:
            data = json.loads(content) if content else {}
        except ValueError:
            data = {}
        if status == 200 and isinstance(data, dict):
            answers = data.get("answers")
            if not isinstance(answers, dict):
                raise PlannerError("Liquid returned no answers")
            out: dict[str, Any] = {"answers": {name: _answer(raw_answer)
                                               for name, raw_answer in answers.items()
                                               if isinstance(raw_answer, Mapping)}}
            if isinstance(data.get("usage"), dict):
                out["usage"] = data["usage"]
            return out
        message = str((data.get("error") or data.get("message") or "")) if isinstance(data, dict) else ""
        if status == 429 or status >= 500:
            last = Throttled(message or f"Liquid had no capacity (HTTP {status})")
        elif status in (401, 403):
            raise AuthError(f"Liquid rejected the key (HTTP {status})")
        else:
            raise PlannerError(redact(f"Liquid returned HTTP {status}: {message or content[:200]!r}"))
    raise last or PlannerError("Liquid failed twice")


def passes_for(fields: Mapping[str, Any]) -> int:
    """Liquid's per-pass billing is unverified; one state pass is the honest estimate."""
    return 1

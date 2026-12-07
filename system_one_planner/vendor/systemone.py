"""clef over the System One contract: ``POST {base_url}/v1/systemone``.

The answer shape is keyed by question type, which a live call on 2026-12-07 confirmed::

    {"answers": {"needs_tool": {"type": "noul", "noul": 0.9904},
                 "tool": {"type": "choice", "choice": "time", "confidence": 0.7823,
                          "probabilities": {...}}},
     "usage": {"input_tokens": 243, "output_tokens": 0}}

so callers read ``answers[id]["noul"]`` and ``answers[id]["choice"]``, never ``value``.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from ..errors import AuthError, PlannerError, Throttled, Transient, redact
from . import http

SYSTEM_ONE_PATH = "/v1/systemone"
TIMEOUT_S = 20.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024

Post = Callable[[str, bytes, dict[str, str], float], tuple[int, dict, bytes]]


def body(model: str, state: Any, questions: Mapping[str, Any]) -> dict[str, Any]:
    return {"model": model, "state": state, "questions": dict(questions)}


def decide(
    *,
    base_url: str,
    model: str,
    api_key: str,
    state: Any,
    questions: Mapping[str, Any],
    post: Post = http.post_json,
    timeout_s: float = TIMEOUT_S,
) -> dict[str, Any]:
    """One decision request. Returns the provider body; raises a typed error on any failure."""
    if not (base_url and model and api_key):
        raise AuthError("the decision endpoint is not configured (base_url, model and key are required)")
    url = base_url.rstrip("/") + SYSTEM_ONE_PATH
    raw = json.dumps(body(model, state, questions), ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    status, _, content = post(url, raw, headers, timeout_s)
    if len(content) > MAX_RESPONSE_BYTES:
        raise PlannerError(f"decision response larger than {MAX_RESPONSE_BYTES} bytes")
    if status in (401, 403):
        raise AuthError(f"the decision endpoint rejected the key (HTTP {status})")
    if status == 429:
        raise Throttled("the decision endpoint is rate limited (HTTP 429)")
    if status >= 500:
        raise Transient(f"the decision endpoint failed (HTTP {status})")
    if status != 200:
        raise PlannerError(redact(f"the decision endpoint returned HTTP {status}: {content[:200]!r}"))
    try:
        data = json.loads(content)
    except ValueError as error:
        raise PlannerError(f"the decision endpoint returned invalid JSON: {error}") from None
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        raise PlannerError("the decision endpoint returned no answers")
    return data

"""clairic over Worker AI REST: ``POST /accounts/{id}/ai/run/@cf/cloudflare/clairic``.

Two things this module owns that the contract does not make obvious:

* the body is unwrapped from ``{"result": ...}`` before ``answers`` is read (the shape the watch app
  parses in ``~/dev/tiny-agent/src/pkjs/agent/cloudflare.js:253``);
* 3036 (daily allowance gone) is never retried, while 3040 (no GPU free) and 429 are retried exactly
  once. Those codes ride in ``errors[0].code``; the HTTP status alone cannot tell them apart.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Mapping
from urllib.parse import quote

from ..errors import AuthError, PlannerError, QuotaExhausted, Throttled, Transient, UnknownFieldKey, redact
from . import http

API_BASE = "https://api.cloudflare.com/client/v4/accounts/"
MODEL_PREFIX = "@cf/cloudflare/"
#: A three-field extraction took 17.1 s live on 2026-12-07, so 20 s is too tight for clairic.
TIMEOUT_S = 45.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

Post = Callable[[str, bytes, dict[str, str], float], tuple[int, dict, bytes]]
Sleep = Callable[[float], None]


def body(model: str, state: Any, fields: Mapping[str, Any], reference_date: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": model, "state": state, "fields": dict(fields)}
    if reference_date:
        payload["reference_date"] = reference_date
    return payload


def first_error(data: Any) -> str:
    if isinstance(data, dict):
        errors = data.get("errors") or []
        if errors and isinstance(errors, list):
            message = (errors[0] or {}).get("message")
            if message:
                return str(message)
    return ""


def internal_code(data: Any) -> Any:
    if isinstance(data, dict):
        errors = data.get("errors") or []
        if errors and isinstance(errors, list):
            code = (errors[0] or {}).get("code")
            if isinstance(code, str) and code.isdigit():
                return int(code)
            if isinstance(code, (int, float)):
                return int(code)
    return None


def retry_after_seconds(headers: Mapping[str, str] | None) -> float:
    if not headers:
        return 2.0
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return 2.0
    return 2.0


#: Measured on 2026-12-07 against the live endpoint: two fields came back with ``usage.passes: 9``.
#: The docs' "one pass per text field" is a floor, not the number, so the cap check uses a ceiling:
#: over-estimating refuses a call early, under-estimating spends past the cap.
ESTIMATED_PASSES_PER_FIELD = 4


def passes_for(fields: Mapping[str, Any]) -> int:
    """A conservative pass count for the spend check; the ledger records the real one."""
    return max(1, ESTIMATED_PASSES_PER_FIELD * len(fields) + 1)


def extract(
    *,
    account_id: str,
    api_token: str,
    model: str,
    state: Any,
    fields: Mapping[str, Any],
    reference_date: str | None = None,
    post: Post = http.post_json,
    sleep: Sleep = time.sleep,
    timeout_s: float = TIMEOUT_S,
) -> dict[str, Any]:
    """One extraction request, with the single documented retry. Returns the unwrapped result."""
    if not (account_id and api_token and model):
        raise AuthError("the extraction endpoint is not configured (account id, token and model are required)")
    url = f"{API_BASE}{quote(account_id, safe='')}/ai/run/{MODEL_PREFIX}{model}"
    raw = json.dumps(body(model, state, fields, reference_date), ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {api_token}",
    }

    last: PlannerError | None = None
    for attempt in range(2):
        status, response_headers, content = post(url, raw, headers, timeout_s)
        if len(content) > MAX_RESPONSE_BYTES:
            raise PlannerError(f"extraction response larger than {MAX_RESPONSE_BYTES} bytes")
        try:
            data = json.loads(content) if content else {}
        except ValueError:
            data = {}
        if status == 200 and (not isinstance(data, dict) or data.get("success") is not False):
            result = data.get("result") if isinstance(data, dict) else None
            result = result if isinstance(result, dict) else data
            if not isinstance(result, dict) or not isinstance(result.get("answers"), dict):
                raise PlannerError("clairic returned no answers")
            return result

        code = internal_code(data)
        message = first_error(data)
        if code == 3036:
            raise QuotaExhausted("Cloudflare's daily Workers AI allowance is gone; nothing was billed")
        if code == 3040 or status == 429 or status >= 500:
            last = Throttled(message or f"Cloudflare had no capacity (HTTP {status})")
        elif status in (401, 403):
            raise AuthError(f"Cloudflare rejected the token (HTTP {status})")
        elif status in (400, 422):
            raise UnknownFieldKey(f"Cloudflare rejected the field spec: {message or 'unknown field option'}")
        else:
            raise PlannerError(redact(f"Cloudflare returned HTTP {status}: {message or content[:200]!r}"))
        if attempt == 0:
            sleep(retry_after_seconds(response_headers))
    raise last or PlannerError("Cloudflare failed twice")

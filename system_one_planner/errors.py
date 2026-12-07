"""Typed exceptions the planner maps to fall-through or refusal. Nothing here is an answer."""

from __future__ import annotations

import re

#: A token-shaped run: long enough that no word or path segment is caught by accident, and drawn from
#: the alphabet every credential we have seen (Cloudflare, Ollama, Liquid) uses.
_TOKEN = re.compile(r"[A-Za-z0-9_\-]{24,}")
REDACTED = "[REDACTED]"


def redact(text: str, secrets: tuple[str, ...] | list[str] = ()) -> str:
    """Strip credentials from anything that may reach a log or a user.

    Two passes, because they fail differently: an exact secret we were given is replaced even when
    short, and a token-shaped run is replaced even when we were not told about it.
    """
    out = str(text)
    for secret in secrets:
        if secret and len(str(secret)) >= 8:
            out = out.replace(str(secret), REDACTED)
    return _TOKEN.sub(REDACTED, out)


class PlannerError(Exception):
    """Base for every failure the planner is allowed to swallow and fall back from."""


class AuthError(PlannerError):
    """The provider rejected the key. Not retried."""


class Throttled(PlannerError):
    """Rate limited. One retry, then fall through."""


class Transient(PlannerError):
    """No capacity or a 5xx. One retry, then fall through."""


class QuotaExhausted(PlannerError):
    """Workers AI 3036: the daily allowance is gone. Never retried."""


class TooManyOptions(PlannerError):
    """The choice question exceeded the model's undocumented option cap."""


class UnknownFieldKey(PlannerError):
    """Clairic rejected a field spec key. A derivation bug, never retried."""


class CapExceeded(PlannerError):
    """A spend cap would be crossed. Nothing was sent."""

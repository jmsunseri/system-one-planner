"""Typed exceptions the planner maps to fall-through or refusal. Nothing here is an answer."""

from __future__ import annotations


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

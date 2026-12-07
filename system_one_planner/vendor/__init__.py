"""Vendor calls. One module per contract; the planner never imports a vendor directly.

``systemone`` speaks the System One contract (``/v1/systemone``) used by clef on Ollama Cloud.
``cloudflare`` speaks Workers AI REST, used by clairic for extraction.
"""

from ..errors import (
    AuthError,
    PlannerError,
    QuotaExhausted,
    Throttled,
    Transient,
    UnknownFieldKey,
)
from . import cloudflare, http, systemone

__all__ = [
    "AuthError",
    "PlannerError",
    "QuotaExhausted",
    "Throttled",
    "Transient",
    "UnknownFieldKey",
    "cloudflare",
    "http",
    "systemone",
]

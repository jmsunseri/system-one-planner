"""Settings, read per call so a change in Settings takes effect on the next turn.

Two independent blocks by design: the decision model and the extraction model are different classes of
model from different vendors, with their own price, so they get their own keys. They share one ledger.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

DEFAULT_CREDENTIALS_FILE = "~/.config/system-one-planner/credentials.json"
DEFAULT_OVERRIDES_FILE = "~/.config/system-one-planner/tools.json"

CONFIG_KEYS = (
    "decision_base_url",
    "decision_model",
    "decision_usd_per_mtok",
    "decision_api_key",
    "credentials_file",
    "overrides_file",
    "extraction_account_id",
    "extraction_api_token",
    "extraction_model",
    "extraction_usd_per_mtok",
    "extraction_vendor",
    "liquid_base_url",
    "liquid_model",
    "liquid_api_key",
    "liquid_usd_per_mtok",
    "total_cap_usd",
    "daily_cap_usd",
    "per_call_cap_usd",
    "max_iterations",
    "state_max_results",
    "state_max_tool_chars",
    "p_null_threshold",
    "min_confidence",
    "clarify_with",
)


@dataclass(frozen=True)
class DecisionConfig:
    base_url: str
    model: str
    usd_per_mtok: float
    api_key: str

    @property
    def usable(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)


@dataclass(frozen=True)
class ExtractionConfig:
    account_id: str
    model: str
    usd_per_mtok: float
    api_token: str
    vendor: str = "clairic"
    base_url: str = "https://api.liquid.ai"
    api_key: str = ""

    @property
    def usable(self) -> bool:
        if self.vendor == "liquid":
            return bool(self.base_url and self.model and self.api_key)
        return bool(self.account_id and self.model and self.api_token)

    @property
    def passes(self) -> int:
        """One state pass for Liquid; clairic's measured ceiling comes from its own module."""
        return 1 if self.vendor == "liquid" else 0


@dataclass(frozen=True)
class Settings:
    decision: DecisionConfig
    extraction: ExtractionConfig
    total_cap_usd: float
    daily_cap_usd: float
    per_call_cap_usd: float
    max_iterations: int
    state_max_results: int
    state_max_tool_chars: int
    p_null_threshold: float
    min_confidence: float
    clarify_with: str
    overrides_file: str

    @property
    def caps(self) -> tuple[float, float, float]:
        return (self.total_cap_usd, self.daily_cap_usd, self.per_call_cap_usd)


def _text(cfg: Mapping[str, Any], key: str, default: str = "") -> str:
    value = cfg.get(key)
    return default if value is None else str(value).strip()


def _num(cfg: Mapping[str, Any], key: str, default: float) -> float:
    value = cfg.get(key)
    try:
        return default if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return default


def _int(cfg: Mapping[str, Any], key: str, default: int) -> int:
    return int(_num(cfg, key, float(default)))


def read_credentials(path: str | Path) -> dict[str, Any]:
    """The tiny-agent credentials shape (``cloudflareAccountId`` / ``cloudflareToken``).

    Missing, unreadable or malformed is ``{}`` — a credentials file must never break a turn.
    """
    try:
        with open(Path(path).expanduser(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def from_mapping(
    cfg: Mapping[str, Any],
    secret: Callable[[str], str],
    credentials: Mapping[str, Any] | None = None,
) -> Settings:
    """Pure parse: a mapping, a secret resolver and an optional credentials file.

    Precedence for the extraction block is plugin setting > environment/secret scope > file, so an
    operator who exports a token never has it silently overridden by a file left on disk.
    """
    creds = dict(credentials or {})
    decision_key = _text(cfg, "decision_api_key") or secret("SYSTEM_ONE_API_KEY")
    account_id = (
        _text(cfg, "extraction_account_id")
        or secret("CLOUDFLARE_ACCOUNT_ID")
        or str(creds.get("cloudflareAccountId") or "").strip()
    )
    extraction_token = (
        _text(cfg, "extraction_api_token")
        or secret("CLOUDFLARE_API_TOKEN")
        or str(creds.get("cloudflareToken") or "").strip()
    )
    liquid_key = _text(cfg, "liquid_api_key") or secret("LIQUID_API_KEY")
    clarify_mode = _text(cfg, "clarify_with", "auto").lower()
    clarify_mode = {"template": "tool", "renderer": "prose"}.get(clarify_mode, clarify_mode)
    if clarify_mode not in ("auto", "tool", "prose"):
        clarify_mode = "auto"
    vendor = (_text(cfg, "extraction_vendor", "clairic") or "clairic").lower()
    if vendor not in ("clairic", "liquid"):
        vendor = "clairic"  # a typo must degrade to the working vendor, not disable extraction
    extraction = (
        ExtractionConfig(
            account_id=account_id,
            model=_text(cfg, "liquid_model"),
            usd_per_mtok=_num(cfg, "liquid_usd_per_mtok", 0.0),
            api_token=extraction_token,
            vendor="liquid",
            base_url=_text(cfg, "liquid_base_url", "https://api.liquid.ai"),
            api_key=liquid_key,
        )
        if vendor == "liquid"
        else ExtractionConfig(
            account_id=account_id,
            model=_text(cfg, "extraction_model", "clairic"),
            usd_per_mtok=_num(cfg, "extraction_usd_per_mtok", 0.10),
            api_token=extraction_token,
            vendor="clairic",
            base_url=_text(cfg, "liquid_base_url", "https://api.liquid.ai"),
            api_key=liquid_key,
        )
    )
    return Settings(
        decision=DecisionConfig(
            base_url=_text(cfg, "decision_base_url", "https://ollama.com"),
            model=_text(cfg, "decision_model", "clef:27b"),
            usd_per_mtok=_num(cfg, "decision_usd_per_mtok", 0.042),
            api_key=decision_key,
        ),
        extraction=extraction,
        total_cap_usd=_num(cfg, "total_cap_usd", 5.0),
        daily_cap_usd=_num(cfg, "daily_cap_usd", 0.5),
        per_call_cap_usd=_num(cfg, "per_call_cap_usd", 0.05),
        max_iterations=_int(cfg, "max_iterations", 6),
        state_max_results=_int(cfg, "state_max_results", 6),
        state_max_tool_chars=_int(cfg, "state_max_tool_chars", 2000),
        p_null_threshold=_num(cfg, "p_null_threshold", 0.15),
        min_confidence=_num(cfg, "min_confidence", 0.50),
        clarify_with=clarify_mode,
        overrides_file=_text(cfg, "overrides_file", DEFAULT_OVERRIDES_FILE),
    )


def _secret_from_env(name: str) -> str:
    """Hermes' secret scope first, the process environment second, empty last."""
    try:
        from agent.secret_scope import get_secret

        return str(get_secret(name) or "")
    except Exception:
        import os

        return os.environ.get(name, "")


def load(ctx: Any) -> Settings:
    path = ctx.get_config("credentials_file", DEFAULT_CREDENTIALS_FILE) or DEFAULT_CREDENTIALS_FILE
    return from_mapping(
        {key: ctx.get_config(key, None) for key in CONFIG_KEYS},
        _secret_from_env,
        read_credentials(path),
    )

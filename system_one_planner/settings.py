"""Settings, read per call so a change in Settings takes effect on the next turn.

Two independent blocks by design: the decision model and the extraction model are different classes of
model from different vendors, with their own price, so they get their own keys. They share one ledger.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from . import echo

MIN_TOOL_CONFIDENCE = 0.15

CONFIG_KEYS = (
    "decision_base_url",
    "decision_model",
    "decision_usd_per_mtok",
    "decision_api_key",
    "tool_overrides",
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
    "extract_state_chars",
    "echo_answer",
    "echo_max_chars",
    "p_null_threshold",
    "min_confidence",
    "min_tool_confidence",
    "synthesise_only_echoable",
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
    extract_state_chars: int
    echo_answer: bool
    echo_max_chars: int
    p_null_threshold: float
    min_confidence: float
    min_tool_confidence: float
    synthesise_only_echoable: bool
    clarify_with: str
    tool_overrides: Mapping[str, Any]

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


def _bool(cfg: Mapping[str, Any], key: str, default: bool) -> bool:
    value = cfg.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "on", "1"}:
            return True
        if text in {"false", "no", "off", "0"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _table(cfg: Mapping[str, Any], key: str) -> dict[str, Any]:
    """A ``type: dict`` setting; anything else is ignored rather than trusted."""
    value = cfg.get(key)
    return dict(value) if isinstance(value, Mapping) else {}


def from_mapping(cfg: Mapping[str, Any], secret: Callable[[str], str]) -> Settings:
    """Pure parse: the plugin's settings mapping plus a resolver for env-backed credentials.

    Two sources and no third: a value set in ``plugins.entries.<id>.settings`` wins, then the
    credential the manifest declares (``type: secret`` with an ``env:`` name, stored in the profile's
    ``.env``). Nothing is read from a file: credentials belong to Hermes' own settings, so there is one
    place to look, one place to back up, and no copy of a secret in a directory that outlives a plugin.
    """
    decision_key = _text(cfg, "decision_api_key") or secret("SYSTEM_ONE_API_KEY")
    account_id = _text(cfg, "extraction_account_id") or secret("CLOUDFLARE_ACCOUNT_ID")
    extraction_token = _text(cfg, "extraction_api_token") or secret("CLOUDFLARE_API_TOKEN")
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
        extract_state_chars=_int(cfg, "extract_state_chars", 2000),
        echo_answer=_bool(cfg, "echo_answer", False),
        echo_max_chars=_int(cfg, "echo_max_chars", echo.ECHO_MAX_CHARS),
        p_null_threshold=_num(cfg, "p_null_threshold", 0.15),
        min_confidence=_num(cfg, "min_confidence", 0.50),
        # Confidence in *which* tool. A 20-way choice is calibrated far lower than a yes/no judge:
        # clef answers 0.20 for an obvious "what time is it" -> terminal, so a floor of 0.5 would
        # silence the planner on every turn. Extraction keeps its own, much stricter floor.
        min_tool_confidence=_num(cfg, "min_tool_confidence", MIN_TOOL_CONFIDENCE),
        # Act only where the turn can end without the model. See _would_interrupt.
        synthesise_only_echoable=_bool(cfg, "synthesise_only_echoable", True),
        clarify_with=clarify_mode,
        tool_overrides=_table(cfg, "tool_overrides"),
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
    return from_mapping(
        {key: ctx.get_config(key, None) for key in CONFIG_KEYS},
        _secret_from_env,
    )

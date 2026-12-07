"""Registration: the planner middleware, the gate, the subagent hooks and the ``/planner`` command."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .decisions import Decision, DecisionLog
from .gate import REFUSAL, Gate
from .ledger import Caps, Ledger
from .modes import OFF, ON, Modes
from .planner import make_llm_execution

logger = logging.getLogger(__name__)

PLUGIN = "system-one-planner"

USAGE = "`/planner` receipt · `/planner on` · `/planner off` · `/planner status`"


def _ledger_path() -> Path:
    try:
        from plugins.plugin_storage import plugin_data_dir

        base = Path(plugin_data_dir(PLUGIN))
    except Exception:  # outside Hermes (tests, scripts): keep it beside the plugin
        base = Path(__file__).resolve().parents[1] / "plugin-data"
    return base / "spend.sqlite"


def make_planner_command(decisions: DecisionLog, ledger: Ledger, ctx: Any, modes: Modes):
    """``/planner [on|off|status]`` — one conversation's switch, or the receipt for it."""

    def handler(raw: str = "", **context: Any) -> str:
        from . import settings as settings_mod

        session = str(context.get("session_id") or "")
        argument = str(raw or "").strip().lower()
        caps = None
        cfg = None
        try:
            cfg = settings_mod.load(ctx)
            caps = (cfg.total_cap_usd, cfg.daily_cap_usd, cfg.per_call_cap_usd)
        except Exception as error:
            logger.debug("system-one-planner: settings unreadable for /planner (%s)", error)

        if argument in (ON, OFF):
            mode = modes.set(session, argument)
            if mode == OFF:
                return (
                    "System One planner **off** for this conversation. Hermes answers on its own "
                    "here; other conversations keep whatever they set. `/planner on` to return."
                )
            return (
                "System One planner **on** for this conversation. Every turn's tool choice is decided "
                "by the decision model first, and subagents started from here inherit it."
            )
        if argument == "status":
            return _status(decisions, ledger, cfg, modes, session, caps)
        if argument:
            return f"Unknown option `{argument}`.\n{USAGE}"
        return decisions.render(session, spend=ledger.spent(), caps=caps)

    return handler


def _status(
    decisions: DecisionLog, ledger: Ledger, cfg: Any, modes: Modes, session: str, caps: Any
) -> str:
    """What would happen on the next turn in this conversation, and why."""
    lines = [f"**System One planner — {modes.get(session)}** in this conversation"]
    if modes.explicit().get(session) is None:
        lines.append(f"_No choice recorded here, so the default ({modes.default}) applies._")
    if cfg is None:
        lines.append("Settings: **unreadable** — every turn falls through to stock Hermes.")
    else:
        lines.append(
            f"Decision: `{cfg.decision.model}` @ `{cfg.decision.base_url}` — "
            f"{'usable' if cfg.decision.usable else '**unusable** (no key)'}"
        )
        account = "account set" if cfg.extraction.account_id else "**no account**"
        token = "token set" if cfg.extraction.api_token else "**no token**"
        model = cfg.extraction.model
        named = cfg.extraction.vendor if model in ("", cfg.extraction.vendor) else (
            f"{cfg.extraction.vendor} `{model}`"
        )
        lines.append(f"Extraction: `{named}` — {account}, {token}")
        overrides = ", ".join(sorted(cfg.tool_overrides)) or "none"
        lines.append(f"Overrides: {overrides}")
        lines.append(
            f"Limits: {cfg.max_iterations} iterations, "
            f"p_null ≥ {cfg.p_null_threshold:g}, min confidence {cfg.min_confidence:g}"
        )
    spend_total, spend_today = ledger.spent()
    total, daily, _per_call = caps if caps else ("-", "-", "-")
    lines.append(
        f"Spend: ${spend_total:.6f} total (cap {total}) · ${spend_today:.6f} today (cap {daily})"
    )
    return "\n".join(lines)


def make_subagent_hooks(modes: Modes):
    """Copy a conversation's choice into the subagents it starts, and forget them when they end."""

    def on_subagent_start(parent_session_id: str = "", child_session_id: str = "", **_: Any) -> None:
        modes.inherit(str(parent_session_id or ""), str(child_session_id or ""))

    def on_subagent_stop(child_session_id: str = "", **_: Any) -> None:
        modes.forget(str(child_session_id or ""))

    return on_subagent_start, on_subagent_stop


def _overrides_loader(ctx: Any):
    """Read the exception list from the plugin's own settings, so there is no file to keep in sync."""

    def load() -> dict[str, Any]:
        from . import settings as settings_mod

        try:
            return dict(settings_mod.load(ctx).tool_overrides)
        except Exception:
            return {}

    return load


def make_tool_execution(gate: Gate):
    """Refuse a tool call the planner did not choose; allow the second try as a safety valve."""

    def on_tool_execution(tool_name: str, args: dict[str, Any], next_call, **context: Any) -> Any:
        session = str(context.get("session_id") or "")
        turn = str(context.get("turn_id") or "")
        if not gate.claimed(session, turn):
            return next_call(args)
        if gate.take(session, turn, tool_name):
            return next_call(args)
        if gate.refuse(session, turn) == 1:
            logger.debug("system-one-planner: refused %s (the planner chose no tool)", tool_name)
            return REFUSAL
        logger.warning(
            "system-one-planner: gate bypassed for '%s' — a second unauthorised call in one turn", tool_name
        )
        return next_call(args)

    return on_tool_execution


def register(ctx: Any) -> None:
    decisions = DecisionLog()
    ledger = Ledger(_ledger_path())
    gate = Gate()
    modes = Modes()
    ctx.register_middleware(
        "llm_execution",
        make_llm_execution(
            ctx, decisions=decisions, ledger=ledger, gate=gate, modes=modes,
            overrides=_overrides_loader(ctx),
        ),
    )
    ctx.register_middleware("tool_execution", make_tool_execution(gate))
    on_subagent_start, on_subagent_stop = make_subagent_hooks(modes)
    ctx.register_hook("subagent_start", on_subagent_start)
    ctx.register_hook("subagent_stop", on_subagent_stop)
    ctx.register_command(
        "planner",
        make_planner_command(decisions, ledger, ctx, modes),
        description="Turn the System One planner on or off for this conversation, or show its receipt",
        args_hint="[on|off|status]",
    )


__all__ = ["Caps", "Decision", "DecisionLog", "Ledger", "register"]

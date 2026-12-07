"""Registration: the planner middleware and the ``/planner`` command. No tools, no hooks."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .decisions import Decision, DecisionLog
from .derive import load_overrides
from .gate import REFUSAL, Gate
from .ledger import Caps, Ledger
from .planner import make_llm_execution
from .settings import DEFAULT_OVERRIDES_FILE

logger = logging.getLogger(__name__)

PLUGIN = "system-one-planner"


def _ledger_path() -> Path:
    try:
        from plugins.plugin_storage import plugin_data_dir

        base = Path(plugin_data_dir(PLUGIN))
    except Exception:  # outside Hermes (tests, scripts): keep it beside the plugin
        base = Path(__file__).resolve().parents[1] / "plugin-data"
    return base / "spend.sqlite"


def make_planner_command(decisions: DecisionLog, ledger: Ledger, ctx: Any):
    def handler(raw: str = "", **context: Any) -> str:
        from . import settings as settings_mod

        caps = None
        try:
            cfg = settings_mod.load(ctx)
            caps = (cfg.total_cap_usd, cfg.daily_cap_usd, cfg.per_call_cap_usd)
        except Exception as error:
            logger.debug("system-one-planner: settings unreadable for /planner (%s)", error)
        session = str(context.get("session_id") or "")
        return decisions.render(session, spend=ledger.spent(), caps=caps)

    return handler


def _overrides_loader(ctx: Any):
    """Re-read the exception list per turn, so adding a tool needs no restart."""

    def load() -> dict[str, Any]:
        from . import settings as settings_mod

        try:
            path = settings_mod.load(ctx).overrides_file or DEFAULT_OVERRIDES_FILE
        except Exception:
            path = DEFAULT_OVERRIDES_FILE
        return load_overrides(path)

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
    ctx.register_middleware(
        "llm_execution",
        make_llm_execution(
            ctx, decisions=decisions, ledger=ledger, gate=gate, overrides=_overrides_loader(ctx)
        ),
    )
    ctx.register_middleware("tool_execution", make_tool_execution(gate))
    ctx.register_command(
        "planner",
        make_planner_command(decisions, ledger, ctx),
        description="Show the last System One planner decisions and spend",
    )


__all__ = ["Caps", "Decision", "DecisionLog", "Ledger", "register"]

"""The loop: clef decides, clairic fills, Hermes executes, repeat.

One ``llm_execution`` frame per iteration. The frame either answers the call itself (a synthesised tool
call) or hands the turn to Hermes' normal request, never both: ``next_call`` is single-use.

Every check falls through to the LLM rather than guessing, so a broken config, an exhausted cap or a
provider outage degrades to stock Hermes instead of a wrong tool.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Iterable, Mapping

from . import clarify, echo
from . import decide as decide_mod
from . import modes as modes_mod
from . import settings as settings_mod
from .decisions import Decision, DecisionLog
from .derive import EXTRACT, FIXED, OPAQUE, PROBE, ToolPlan, plan_tools, worth_extracting
from .errors import PlannerError
from .extract import Answer, arguments, needs_llm, normalise
from .gate import Gate
from .ledger import Caps, Ledger
from .respond import assistant_response, tool_call
from .state import build_state, extract_state, wire_state
from .vendor import cloudflare, liquid, systemone

logger = logging.getLogger(__name__)

PLANNER_API_MODE = "chat_completions"
MIN_TOOL_CONFIDENCE = 0.15  # kept for callers with no settings; the live value is settings.min_tool_confidence
CHARS_PER_TOKEN = 3.5

DecideFn = Callable[[str, Mapping[str, str], settings_mod.Settings], Mapping[str, Any]]
ExtractFn = Callable[[str, Mapping[str, Any], settings_mod.Settings, str], Mapping[str, Any]]


def estimate_tokens(payload: Any) -> int:
    return max(1, int(len(json.dumps(payload, ensure_ascii=False)) / CHARS_PER_TOKEN))


def _caps(settings: settings_mod.Settings) -> Caps:
    return Caps(total=settings.total_cap_usd, daily=settings.daily_cap_usd, per_call=settings.per_call_cap_usd)


def _default_decide(state, criteria, settings) -> Mapping[str, Any]:
    return systemone.decide(
        base_url=settings.decision.base_url,
        model=settings.decision.model,
        api_key=settings.decision.api_key,
        state=state,
        questions=decide_mod.questions(criteria),
    )


def _default_extract(state, fields, settings, reference_date) -> Mapping[str, Any]:
    block = settings.extraction
    if block.vendor == "liquid":
        return liquid.extract(
            base_url=block.base_url,
            api_key=block.api_key,
            model=block.model,
            state=state,
            fields=fields,
            reference_date=reference_date,
        )
    return cloudflare.extract(
        account_id=block.account_id,
        api_token=block.api_token,
        model=block.model,
        state=state,
        fields=fields,
        reference_date=reference_date,
    )


def _can_finish(plans: Mapping[str, ToolPlan], settings: "settings_mod.Settings", *,
                can_ask: bool = False) -> bool:
    """Whether any tool this turn could be called and finished without the model.

    Read from the schemas the request carries, not from the words in the request: a call is
    synthesisable when its arguments come from settings (`FIXED`) or from the extractor
    (`worth_extracting`), and — under the shipped rule — when the tool can be the answer itself.
    """
    for name, plan in plans.items():
        if settings.synthesise_only_echoable and name not in echo.ECHO_TOOLS:
            continue
        if plan.kind == FIXED or worth_extracting(plan):
            return True
        if can_ask and plan.fields:
            return True  # the turn can end with a question to the user
    return False


def key_of(turn: "_Turn") -> str:
    """What the planner remembers a turn by: the conversation, not the frame.

    Hermes hands every LLM execution a new turn id, so keying on it made the planner forget between
    frames — it re-asked the decision model on every frame of a task it could not help with (five
    calls on one coding turn). The conversation is the unit that has a beginning: frame zero.
    """
    return turn.session or "-"


@dataclass(frozen=True)
class _Turn:
    session: str
    turn_id: str
    iteration: int
    model: str
    text: str
    state: Mapping[str, Any]

    def user_text(self) -> str:
        """Everything the user actually said this turn, newest last."""
        messages = self.state.get("messages") or []
        said = [
            str(message.get("content") or "")
            for message in messages
            if isinstance(message, Mapping) and message.get("role") == "user"
        ]
        return "\n".join(part for part in said if part.strip()) or self.text


class Planner:
    def __init__(
        self,
        *,
        load_settings: Callable[[], settings_mod.Settings],
        decisions: DecisionLog,
        ledger: Ledger | None = None,
        gate: Gate | None = None,
        modes: "modes_mod.Modes | None" = None,
        overrides: Mapping[str, Any] | Callable[[], Mapping[str, Any]] | None = None,
        decide_fn: DecideFn | None = None,
        extract_fn: ExtractFn | None = None,
        today: Callable[[], str] | None = None,
    ) -> None:
        self._driving: dict[str, bool] = {}
        self._last_call: dict[str, tuple[str, str]] = {}
        self._asked: dict[str, str] = {}
        self.load_settings = load_settings
        self.decisions = decisions
        self.ledger = ledger
        self.gate = gate
        self.modes = modes
        self._overrides = overrides if overrides is not None else {}
        self.decide_fn = decide_fn or _default_decide
        self.extract_fn = extract_fn or _default_extract
        self.today = today or (lambda: date.today().isoformat())

    def _load_overrides(self) -> Mapping[str, Any]:
        return self._overrides() if callable(self._overrides) else self._overrides

    # -- middleware ---------------------------------------------------------------------------
    def on_llm_execution(
        self, request: dict[str, Any], next_call: Callable[[dict[str, Any]], Any], **context: Any
    ) -> Any:
        if context.get("api_mode") != PLANNER_API_MODE:
            return next_call(request)
        # A conversation can opt out without unloading the plugin; the request is untouched either way.
        if self.modes is not None and self.modes.get(str(context.get("session_id") or "")) == modes_mod.OFF:
            return next_call(request)
        tools = request.get("tools") or []
        if not tools:
            return next_call(request)
        try:
            settings = self.load_settings()
        except Exception as error:  # a broken config read must never break a turn
            logger.warning("system-one-planner: settings unreadable (%s); falling through", error)
            return next_call(request)
        if not settings.decision.usable:
            return next_call(request)

        state = build_state(
            request.get("messages") or [],
            max_results=settings.state_max_results,
            max_chars=settings.state_max_tool_chars,
        )
        turn = _Turn(
            session=str(context.get("session_id") or ""),
            turn_id=str(context.get("turn_id") or ""),
            iteration=int(state.get("iteration") or 0),
            model=str(request.get("model") or ""),
            text=wire_state(state),
            state=state,
        )
        key = key_of(turn)
        asked = str(turn.state.get("request") or "")
        if self._asked.get(key) != asked:
            # A new request is what starts a turn — not the frame counter, which Hermes does not keep
            # monotone across executions. Resetting on the counter re-asked the decision mid-task:
            # three paid calls on one coding turn, all reaching the same conclusion.
            self._asked[key] = asked
            self._driving.pop(key, None)
            self._last_call.pop(key, None)
        if self._driving.get(key) is False:
            # The model chose the last tool itself, so it is working, not asking for routing. Asking
            # clef here buys nothing and costs a decision call on every step of a long tool chain.
            return self._render(next_call, request, turn, note="model is driving")

        if turn.iteration >= settings.max_iterations:
            return self._render(next_call, request, turn, note=f"iteration cap {settings.max_iterations}")

        plans = plan_tools(tools, self._load_overrides())
        askable = clarify.allowed(settings.clarify_with, clarify.find_tool(tools))
        if not _can_finish(plans, settings, can_ask=askable):
            # Nothing this turn could be answered without the model, so a decision buys nothing:
            # every tool needs arguments only the model can write. Asking anyway is what made the
            # planner slower than stock on tasks it could not help with — one paid call each.
            return self._render(next_call, request, turn, note="nothing to synthesise")
        criteria = {name: plan.question for name, plan in plans.items()}
        try:
            body, cost = self._call_decide(self._question(turn), criteria, settings)
        except PlannerError as error:
            logger.warning("system-one-planner: decide failed (%s); falling through", type(error).__name__)
            return self._render(next_call, request, turn, note=f"decide failed: {type(error).__name__}")

        decision = decide_mod.parse(body, criteria)
        if not decision.wants_tool:
            if decision.needs_tool >= decide_mod.GATE_THRESHOLD:
                # It wanted a tool but named none it was offered: an unparsed answer, not an opinion.
                return self._render(next_call, request, turn, decision=decision, cost=cost,
                                    note="no valid tool chosen")
            # "No tool" is an opinion, not a prohibition. It was once enforced by refusing the model's
            # tool calls; the measured cost was a poisoned turn every time the opinion was wrong. So it
            # renders, ungated — unless a whitelisted tool already produced the answer, in which case
            # the turn ends here with no model call at all.
            answer = self._echo(turn, settings) if settings.echo_answer else None
            if answer is not None:
                self._record(turn, decision, None, "echo", cost=cost, note="tool result is the answer")
                return assistant_response(model=turn.model, content=answer)
            return self._render(next_call, request, turn, decision=decision, cost=cost,
                                note="no tool needed")
        if decision.confidence < settings.min_tool_confidence:
            return self._render(next_call, request, turn, decision=decision, cost=cost,
                                note=f"low confidence {decision.confidence:.2f}")
        plan = plans.get(str(decision.tool))
        if plan is None:
            return self._render(next_call, request, turn, decision=decision, cost=cost,
                                note="chosen tool not offered")

        try:
            return self._act(next_call, request, turn, decision, plan, settings, cost)
        except PlannerError as error:
            logger.warning("system-one-planner: %s failed (%s); falling through", plan.name, type(error).__name__)
            return self._render(next_call, request, turn, decision=decision, plan=plan, cost=cost,
                                note=f"{type(error).__name__}")

    # -- paths --------------------------------------------------------------------------------
    def _act(self, next_call, request, turn: _Turn, decision, plan: ToolPlan,
             settings: settings_mod.Settings, cost: float) -> Any:
        if self.gate is not None:  # acting on a plan: unauthorised calls get refused from here
            self.gate.claim(turn.session, turn.turn_id)
        if plan.kind in (EXTRACT, PROBE) and plan.fields and settings.extraction.usable:
            if not worth_extracting(plan):
                return self._payload(next_call, request, turn, decision, plan, cost=cost,
                                     note="one plain string: the model writes it")
            fields = dict(plan.fields)
            if settings.extraction.vendor == "liquid":
                blocked = tuple(name for name in liquid.unsupported(fields) if name in plan.required)
                if blocked:
                    return self._payload(next_call, request, turn, decision, plan, cost=cost,
                                         note=f"liquid cannot fill {','.join(blocked)}")
            answers, extract_cost = self._call_extract(
                plan, fields, settings, extract_state(turn.state, max_chars=settings.extract_state_chars)
            )
            total = cost + extract_cost
            args, missing, _dropped = arguments(
                plan,
                answers,
                turn.text,
                p_null_threshold=settings.p_null_threshold,
                min_confidence=settings.min_confidence,
                user_text=turn.user_text(),
            )
            if not missing and self._would_interrupt(plan, settings):
                # The arguments are ready, but this tool cannot finish the turn — the model still has
                # work to do, and a call spliced into its plan makes it re-plan. Measured on a coding
                # task: six spliced calls, +26% tokens, three extra model turns. Hand it back instead.
                return self._render(next_call, request, turn, decision=decision, plan=plan, cost=total,
                                    note=f"{plan.name} would interrupt the model")
            if not missing:
                self._record(turn, decision, plan, "extract", fields=args,
                             nulls={name: answer.null_probability for name, answer in answers.items()
                                    if name in args},
                             cost=total)
                if self.gate is not None:
                    self.gate.authorise(turn.session, turn.turn_id, plan.name)
                self._driving[key_of(turn)] = True
                return assistant_response(model=turn.model, tool_calls=[tool_call(plan.name, args)])
            if not needs_llm(plan, missing):
                if clarify.allowed(settings.clarify_with, clarify.find_tool(request.get("tools") or [])):
                    self._record(turn, decision, plan, "clarify", fields=missing, cost=total,
                                 note="ask the user")
                    if self.gate is not None:
                        self.gate.authorise(turn.session, turn.turn_id, clarify.CLARIFY_TOOL)
                    return assistant_response(
                        model=turn.model,
                        tool_calls=[tool_call(clarify.CLARIFY_TOOL, clarify.payload(plan, missing, answers))],
                    )
                return self._render(next_call, request, turn, decision=decision, plan=plan, cost=total,
                                    note=f"needs {','.join(missing)}")
            return self._payload(next_call, request, turn, decision, plan, cost=total,
                                 note=f"compose {','.join(missing)}")
        if plan.kind == OPAQUE or plan.generative:
            return self._payload(next_call, request, turn, decision, plan, cost=cost, note="compose payload")
        if not plan.fields:
            args = dict(plan.fixed_args) if plan.fixed_args else {}
            if args and self._would_interrupt(plan, settings):
                return self._render(next_call, request, turn, decision=decision, plan=plan, cost=cost,
                                    note=f"{plan.name} would interrupt the model")
            if self._last_call.get(key_of(turn)) == (plan.name, json.dumps(args, sort_keys=True)):
                # The same call, again: its result is already in hand, so running it a second time
                # buys nothing and (measured) repeats until the iteration cap. Answer instead.
                answer = self._echo(turn, settings)
                if answer is not None:
                    self._record(turn, decision, plan, "echo", cost=cost,
                                 note="call repeated; result is the answer")
                    return assistant_response(model=turn.model, content=answer)
                return self._render(next_call, request, turn, decision=decision, cost=cost,
                                    note="call would repeat")
            self._last_call[key_of(turn)] = (plan.name, json.dumps(args, sort_keys=True))
            self._record(turn, decision, plan, "extract", cost=cost, fields=args)
            if self.gate is not None:
                self.gate.authorise(turn.session, turn.turn_id, plan.name)
            self._driving[key_of(turn)] = True
            return assistant_response(model=turn.model, tool_calls=[tool_call(plan.name, args)])
        return self._render(next_call, request, turn, decision=decision, plan=plan, cost=cost,
                            note="extraction unconfigured")

    def _would_interrupt(self, plan: ToolPlan, settings: settings_mod.Settings) -> bool:
        """True when acting would splice a call into work the model has to finish anyway.

        The planner earns its keep when it can *end* the turn: a tool whose own output is the answer,
        with arguments that need no model. Anywhere else the model is going to be needed regardless,
        and evidence says interrupting it costs more than the call saves.
        """
        return settings.synthesise_only_echoable and plan.name not in echo.ECHO_TOOLS

    def _echo(self, turn: _Turn, settings: settings_mod.Settings) -> str | None:
        """Answer from the tool result — but only after a call the planner itself made.

        When the model drove the tool, a short result is a progress report in the middle of work
        ("all 5 tests passed" before the code is finished), not the answer. Requiring that the last
        call was synthesised keeps the echo path to turns the planner already owns end to end.
        """
        if self._driving.get(key_of(turn)) is not True:
            return None
        return echo.echoable(turn.state, max_chars=settings.echo_max_chars)

    def _payload(self, next_call, request, turn: _Turn, decision, plan: ToolPlan, *, cost: float,
                 note: str) -> Any:
        """Hand the turn back untouched: the tool is right, but the arguments are the model's to write.

        This used to narrow ``tools`` to the chosen tool and set ``tool_choice`` to it. Forcing the
        call before the model had anything to put in it made it write empty files and loop —
        ``research-save`` spent four ``write_file`` calls of four bytes each, sixteen tool runs against
        stock's three, on a task stock finished in a third of the time. A planner that cannot fill the
        arguments has nothing to enforce, so it enforces nothing: the request goes through as it came
        in, and the turn costs one clef call.
        """
        if self.gate is not None:
            self.gate.clear_turn(turn.session, turn.turn_id)
        self._record(turn, decision, plan, "creative", cost=cost, note=note)
        return next_call(request)

    def _render(self, next_call, request, turn: _Turn, *, decision=None, plan: ToolPlan | None = None,
                cost: float = 0.0, note: str = "", keep_claim: bool = False) -> Any:
        """Hand the turn back to the model, ungated unless the planner is holding a real decision.

        A fallthrough must release the gate: an unclaimed turn is stock Hermes, while a claimed turn
        with nothing authorised refuses every tool the model tries — which is how one low-confidence
        reading turned a coding task into six "the planner did not choose a tool" replies.
        """
        self._driving[key_of(turn)] = False
        if len(self._driving) > 64:
            self._driving.pop(next(iter(self._driving)))
        if self.gate is not None and not keep_claim:
            self.gate.clear_turn(turn.session, turn.turn_id)
        self._record(turn, decision, plan, "render" if keep_claim else "fallback", cost=cost, note=note)
        return next_call(request)

    # -- vendor calls -------------------------------------------------------------------------
    def _question(self, turn: "_Turn") -> str:
        """The state plus one line of stage: a turn that already ran a tool is asked about the rest."""
        if turn.iteration < 1:
            return turn.text
        return (turn.text + "\n\nA tool has already run this turn. If the request is answered, "
                "choose no tool.")

    def _call_decide(self, state: str, criteria: Mapping[str, str],
                     settings: settings_mod.Settings) -> tuple[Mapping[str, Any], float]:
        payload = decide_mod.questions(criteria)
        estimate = estimate_tokens(payload)
        price = settings.decision.usd_per_mtok / 1_000_000
        if self.ledger:
            self.ledger.check(estimate * price, _caps(settings))
        body = self.decide_fn(state, criteria, settings)
        usage = body.get("usage") if isinstance(body, Mapping) else None
        tokens = usage.get("input_tokens") if isinstance(usage, Mapping) else None
        spent = float(tokens) if isinstance(tokens, (int, float)) else float(estimate)
        cost = spent * price
        if self.ledger:
            self.ledger.record(cost, provider="systemone", model=settings.decision.model, tag="decide")
        return body, cost

    def _call_extract(self, plan: ToolPlan, fields: Mapping[str, Any], settings: settings_mod.Settings,
                      state: str) -> tuple[dict[str, Answer], float]:
        passes = (liquid.passes_for(fields) if settings.extraction.vendor == "liquid"
                  else cloudflare.passes_for(fields))
        estimate = estimate_tokens(fields) * passes
        price = settings.extraction.usd_per_mtok / 1_000_000
        if self.ledger:
            self.ledger.check(estimate * price, _caps(settings))
        body = self.extract_fn(state, fields, settings, self.today())
        usage = body.get("usage") if isinstance(body, Mapping) else None
        tokens = usage.get("input_tokens") if isinstance(usage, Mapping) else None
        used_passes = usage.get("passes") if isinstance(usage, Mapping) else None
        if isinstance(tokens, (int, float)) and isinstance(used_passes, (int, float)):
            spent = float(tokens) * float(used_passes)
        else:
            spent = float(estimate)
        cost = spent * price
        if self.ledger:
            self.ledger.record(cost, provider=settings.extraction.vendor, model=settings.extraction.model,
                               tag="extract")
        return normalise(body), cost

    # -- receipt ------------------------------------------------------------------------------
    def _record(self, turn: _Turn, decision, plan: ToolPlan | None, path: str, *,
                fields: Iterable[str] = (), nulls: Mapping[str, float] | None = None,
                cost: float = 0.0, note: str = "") -> None:
        logger.debug(
            "system-one-planner: iteration=%d path=%s tool=%s needs_tool=%s confidence=%s%s",
            turn.iteration, path, plan.name if plan else "-",
            f"{decision.needs_tool:.2f}" if decision and decision.needs_tool is not None else "?",
            f"{decision.confidence:.2f}" if decision and decision.confidence is not None else "-",
            f" note={note}" if note else "",
        )
        self.decisions.add(
            Decision(
                session_id=turn.session,
                turn_id=turn.turn_id,
                iteration=turn.iteration,
                path=path,
                needs_tool=None if decision is None else decision.needs_tool,
                tool=None if plan is None else plan.name,
                confidence=None if decision is None else decision.confidence,
                eligibility=None if plan is None else plan.kind,
                fields=tuple(fields),
                nulls=tuple(sorted(nulls.items())) if nulls else (),
                cost_usd=cost,
                note=note,
            )
        )


def make_llm_execution(ctx: Any, *, decisions: DecisionLog, ledger: Ledger | None = None,
                       gate: Gate | None = None, modes: "modes_mod.Modes | None" = None,
                       overrides: Mapping[str, Any] | Callable[[], Mapping[str, Any]] | None = None):
    planner = Planner(
        load_settings=lambda: settings_mod.load(ctx),
        decisions=decisions,
        ledger=ledger,
        gate=gate,
        modes=modes,
        overrides=overrides,
    )
    return planner.on_llm_execution

"""The receipt behind a bug report: the last decisions, newest first.

Nothing here changes behaviour. It exists so a user whose turn went wrong can paste ``/planner`` into
an issue instead of describing a feeling.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Decision:
    session_id: str
    turn_id: str
    iteration: int
    path: str  # render | extract | creative | fallback
    needs_tool: float | None = None
    tool: str | None = None
    confidence: float | None = None
    eligibility: str | None = None
    fields: tuple[str, ...] = ()
    nulls: tuple[tuple[str, float], ...] = ()
    cost_usd: float = 0.0
    note: str = ""
    ts: float = field(default_factory=time.time)


class DecisionLog:
    def __init__(self, per_session: int = 20) -> None:
        self._limit = per_session
        self._by_session: dict[str, deque[Decision]] = {}

    def add(self, decision: Decision) -> None:
        bucket = self._by_session.setdefault(decision.session_id, deque(maxlen=self._limit))
        bucket.append(decision)

    def recent(self, session_id: str) -> list[Decision]:
        return list(reversed(self._by_session.get(session_id, ())))

    def render(self, session_id: str, *, spend: tuple[float, float] | None = None,
               caps: tuple[float, float, float] | None = None) -> str:
        rows = self.recent(session_id)
        lines = ["Planner decisions (newest first)"]
        if not rows:
            lines.append("  none yet — the planner fell through or has not run in this session")
        for row in rows:
            tool = f"{row.tool} ({row.confidence:.2f})" if row.tool and row.confidence is not None else row.tool
            gate = f"needs_tool {row.needs_tool:.2f}" if row.needs_tool is not None else "needs_tool ?"
            if row.nulls:
                fields = " fields=" + ",".join(f"{name}({p:.1e})" for name, p in row.nulls)
            elif row.fields:
                fields = f" fields={','.join(row.fields)}"
            else:
                fields = ""
            cost = f" ${row.cost_usd:.6f}" if row.cost_usd else ""
            lines.append(
                f"  #{row.iteration} {row.path:<8} {gate}  tool={tool or '-'}  class={row.eligibility or '-'}"
                f"{fields}{cost}{('  ' + row.note) if row.note else ''}"
            )
        if spend and caps:
            total, today = spend
            lines.append(
                f"Spend: ${total:.4f} total (cap {caps[0]:g}) · ${today:.4f} today (cap {caps[1]:g})"
                f" · ${caps[2]:g} per call"
            )
        return "\n".join(lines)

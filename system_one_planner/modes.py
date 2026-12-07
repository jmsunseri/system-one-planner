"""Per-conversation on/off, inherited by the subagents a turn spawns.

The plugin has two switches and they are different things. ``hermes plugins enable|disable`` decides
whether the plugin is loaded at all; this decides whether one *conversation* uses the planner. A chat
that turns it off keeps stock Hermes while another chat still gets decisions, and turning it back on
needs no reload.

Keyed by session id, because that is what the middleware and the command both see. In a messaging
thread the session id is the thread's current conversation: every iteration, retry and follow-up in
that turn shares it, and another thread has another. ``/new`` starts a new session, so the choice
returns to the default (on) rather than leaking into a conversation the user has not spoken in yet.

Subagents are spawned with session ids of their own, so they are handled explicitly: ``subagent_start``
copies the parent's choice down, ``subagent_stop`` forgets it. A child therefore never inherits a
choice from a turn that has already ended, and a chat left off does not silently plan a background job.
"""

from __future__ import annotations

from collections import OrderedDict

ON = "on"
OFF = "off"
DEFAULT = ON
MAX_SESSIONS = 256


class Modes:
    """An explicit choice per session, with a bounded memory and a stated default."""

    def __init__(self, default: str = DEFAULT, max_sessions: int = MAX_SESSIONS) -> None:
        if default not in (ON, OFF):
            raise ValueError(f"planner mode must be {ON!r} or {OFF!r}, not {default!r}")
        self.default = default
        self.max_sessions = max(1, int(max_sessions))
        self._modes: OrderedDict[str, str] = OrderedDict()

    def get(self, session: str) -> str:
        """The mode in force for *session*: its own choice, else the default."""
        mode = self._modes.get(str(session))
        if mode is None:
            return self.default
        self._modes.move_to_end(str(session))
        return mode

    def set(self, session: str, mode: str) -> str:
        """Record a choice; returns it so the command can echo exactly what was stored."""
        mode = str(mode).strip().lower()
        if mode not in (ON, OFF):
            raise ValueError(f"planner mode must be {ON!r} or {OFF!r}, not {mode!r}")
        key = str(session)
        self._modes[key] = mode
        self._modes.move_to_end(key)
        while len(self._modes) > self.max_sessions:
            self._modes.popitem(last=False)
        return mode

    def inherit(self, parent: str, child: str) -> None:
        """Give *child* the parent's choice when the parent made one; silence is not a choice."""
        mode = self._modes.get(str(parent))
        if mode is not None and child:
            self.set(child, mode)

    def forget(self, session: str) -> None:
        self._modes.pop(str(session), None)

    def explicit(self) -> dict[str, str]:
        """The choices actually made, newest last — for ``/planner status`` and tests."""
        return dict(self._modes)

    def __len__(self) -> int:
        return len(self._modes)

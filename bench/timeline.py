"""Where a turn's seconds actually went — one line per step, from the session store.

    python bench/timeline.py simple-issues on 1

Reads the profile's ``state.db`` for the session the run recorded, prints each message with the gap
since the previous one, and splits the total into model time (user/assistant spans), tool time (the
tool result that follows a tool call) and the planner's own vendor calls (a gap before a tool call the
model did not make).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {"on": "bench-on", "off": "bench-off"}


def rows(profile: str, session_id: str) -> list[tuple]:
    for base in (Path.home() / ".hermes" / "profiles" / profile, Path.home() / ".hermes"):
        db = base / "state.db"
        if not db.exists():
            continue
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            found = conn.execute(
                "SELECT role, tool_name, timestamp, substr(coalesce(content, ''), 1, 90) "
                "FROM messages WHERE session_id = ? ORDER BY timestamp",
                (session_id,),
            ).fetchall()
        if found:
            return found
    return []


def main() -> int:
    task, arm = sys.argv[1], sys.argv[2]
    repeat = sys.argv[3] if len(sys.argv) > 3 else "1"
    record = json.loads((ROOT / "bench" / "results" / f"{task}-{arm}-{repeat}.json").read_text())
    profile = PROFILES[arm]
    session = record["session_id"]
    timeline = rows(profile, session)
    if not timeline:
        print(f"no messages for {session} in {profile}")
        return 1

    start = timeline[0][2]
    previous = start
    print(f"{task} / {arm} / run {repeat} — session {session}")
    print(f"{'gap':>7}  {'at':>7}  step")
    model = tool = planner = other = 0.0
    for role, tool_name, ts, content in timeline:
        gap = float(ts) - float(previous)
        previous = float(ts)
        if role == "assistant" and tool_name is None:
            kind, bucket = "model reply", "model"
        elif role == "assistant":
            kind, bucket = f"model chose tool {tool_name}", "model"
        elif role == "tool":
            kind, bucket = f"tool ran {tool_name}", "tool"
        elif role == "user":
            kind, bucket = "user message", "other"
        else:
            kind, bucket = role, "other"
        print(f"{gap:6.2f}s  {float(ts) - start:6.2f}s  {kind:28} {content[:60]!r}")
        if bucket == "model":
            model += gap
        elif bucket == "tool":
            tool += gap
        else:
            other += gap

    total = float(timeline[-1][2]) - start
    print(f"\nturn {total:.2f}s  ·  model spans {model:.2f}s  ·  tool spans {tool:.2f}s  "
          f"·  other {other:.2f}s  ·  planner calls {record['planner_calls']} "
          f"(${record['planner_usd']:.6f})  ·  api_calls {record['api_calls']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

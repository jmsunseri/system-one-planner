"""One task, one arm, one run. Writes a JSON record; no framework, no cleverness.

    python bench/run.py --task code-fib --arm on --repeat 1

``--arm on``  uses the profile with the planner enabled; ``--arm off`` the stock profile. Everything
else is identical: same model, same toolsets, same machine, a fresh working directory per run so the
second arm cannot inherit the first arm's files.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS = json.loads((ROOT / "bench" / "tasks.json").read_text())
RESULTS = ROOT / "bench" / "results"
WORK = Path(os.environ.get("S1P_BENCH_WORK", Path.home() / ".hermes" / "cache" / "scratch" / "bench-work"))
PROFILES = {"on": "bench-on", "off": "bench-off"}
HERMES = os.environ.get("S1P_HERMES", "hermes")
PYTHON = os.environ.get("S1P_PYTHON", sys.executable)


def ledger_rows(profile: str) -> list[str]:
    """The planner's own vendor calls, if this profile has a ledger."""
    db = Path.home() / ".hermes" / "profiles" / profile / "plugin-data" / "system-one-planner" / "spend.sqlite"
    if not db.exists():
        return []
    import sqlite3

    with sqlite3.connect(db) as conn:
        return [f"{tag}:{usd:.8f}" for tag, usd in conn.execute("SELECT tag, usd FROM spend ORDER BY id")]


def session_row(profile: str, started_after: float) -> tuple[str | None, dict]:
    """The session this run created, and what it cost, straight from the store.

    ``hermes -z`` hands the prompt to the running gateway, which keeps the plugin code it loaded when
    it started — every run measured the daemon, not the working tree. ``hermes chat -q ... --oneshot``
    runs in this process and loads the plugin from disk, so the harness drives that and reads the
    numbers back from ``sessions``.
    """
    for base in (Path.home() / ".hermes" / "profiles" / profile, Path.home() / ".hermes"):
        db = base / "state.db"
        if not db.exists():
            continue
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                row = conn.execute(
                    "SELECT id, input_tokens, output_tokens, cache_read_tokens, api_call_count "
                    "FROM sessions WHERE started_at >= ? ORDER BY started_at DESC LIMIT 1",
                    (started_after - 2,),
                ).fetchone()
        except sqlite3.Error:
            continue
        if row:
            return row[0], {
                "input_tokens": row[1],
                "output_tokens": row[2],
                "cache_read_tokens": row[3],
                "api_calls": row[4],
            }
    return None, {}


def session_stats(profile: str, session_id: str | None) -> dict:
    """What the turn actually did, from the session store: span, model turns, tool runs, botched writes.

    A turn that ends with the right answer can still have taken three times the steps to get there.
    Counting them is how the suite catches a planner that makes the model flail instead of think.
    """
    blank: dict = {"turn_seconds": None, "model_turns": None, "tool_runs": None, "empty_writes": None,
                  "model_tokens": None}
    if not session_id:
        return blank
    for base in (Path.home() / ".hermes" / "profiles" / profile, Path.home() / ".hermes"):
        db = base / "state.db"
        if not db.exists():
            continue
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                spend = conn.execute(
                    "SELECT coalesce(input_tokens,0) + coalesce(output_tokens,0) "
                    "+ coalesce(cache_read_tokens,0) FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                rows = conn.execute(
                    "SELECT role, tool_name, timestamp, coalesce(content, '') FROM messages "
                    "WHERE session_id = ? ORDER BY timestamp",
                    (session_id,),
                ).fetchall()
        except sqlite3.Error:
            continue
        if not rows:
            return blank
        stamps = [float(r[2]) for r in rows if r[2]]
        empty = 0
        for role, tool_name, _ts, content in rows:
            if role != "tool" or tool_name != "write_file":
                continue
            match = re.search(r'"bytes_written"\s*:\s*(\d+)', content)
            if match and int(match.group(1)) <= 8:
                empty += 1
        return {
            "turn_seconds": round(max(stamps) - min(stamps), 2) if stamps else None,
            "model_turns": sum(1 for r in rows if r[0] == "assistant"),
            "tool_runs": sum(1 for r in rows if r[0] == "tool"),
            "empty_writes": empty,
            # Tokens are the only ungameable proof a model ran: a middleware-synthesised call still
            # increments api_call_count and writes an assistant row, but it sends nothing.
            "model_tokens": int(spend[0]) if spend else None,
        }
    return blank


def turn_span(profile: str, session_id: str | None) -> float | None:
    """How long the agent worked, without the cost of starting a Python process.

    Wall clock around the subprocess includes Hermes' own start-up — six to eight seconds of imports,
    plugin discovery and session plumbing that both arms pay identically, and which has nothing to do
    with the question being measured. The session row brackets the turn itself: from when it started
    to the last message it wrote. Report the wall clock, but summarise on this.
    """
    if not session_id:
        return None
    for base in (Path.home() / ".hermes" / "profiles" / profile, Path.home() / ".hermes"):
        db = base / "state.db"
        if not db.exists():
            continue
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                bounds = conn.execute(
                    "SELECT MIN(timestamp), MAX(timestamp) FROM messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if bounds and bounds[0] and bounds[1]:
                    return round(float(bounds[1]) - float(bounds[0]), 2)
                row = conn.execute(
                    "SELECT started_at, ended_at FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row and row[0] and row[1]:
                    return round(float(row[1]) - float(row[0]), 2)
        except sqlite3.Error:
            continue
    return None


def setup(task_id: str, workdir: Path) -> None:
    """Fixture files a task needs, created identically for both arms."""
    if task_id == "search-todos":
        target = workdir / "searchme"
        target.mkdir(parents=True, exist_ok=True)
        (target / "a.py").write_text("# TODO: tighten this loop\nprint(1)\n")
        (target / "b.py").write_text("# TODO: delete me\nx = 2\n")
        (target / "c.txt").write_text("nothing to see\n")


def outcome(task_id: str, workdir: Path, output: str) -> dict:
    """Whether the run actually did the job — asserted here, not judged later."""
    record: dict[str, object] = {"answer_chars": len(output.strip())}
    if task_id == "search-todos":
        import re

        numbers = re.findall(r"\b(\d+)\b", output)
        record["says_two"] = "2" in numbers
    if task_id == "code-fib":
        repo = workdir / "repo"
        record["artifact"] = repo.exists()
        if repo.exists():
            run = subprocess.run(
                [PYTHON, "-m", "pytest", "-q"], cwd=repo, capture_output=True, text=True, timeout=300
            )
            tail = (run.stdout + run.stderr).strip().splitlines()
            record["tests_pass"] = run.returncode == 0
            record["tests_tail"] = tail[-1] if tail else ""
    elif task_id == "research-save":
        target = workdir / "urls.md"
        record["artifact"] = target.exists()
        if target.exists():
            record["links"] = sum(1 for line in target.read_text().splitlines() if "](http" in line)
    return record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", required=True)
    parser.add_argument("--arm", required=True, choices=sorted(PROFILES))
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--profile", help="profile for the on arm (default bench-on)")
    args = parser.parse_args()

    task = next(t for t in TASKS if t["id"] == args.task)
    if args.profile and args.arm == "on":
        PROFILES["on"] = args.profile
    profile = PROFILES[args.arm]
    workdir = WORK / f"{args.task}-{args.arm}-{args.repeat}"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)

    setup(args.task, workdir)
    prompt = task["prompt"].format(dir=str(workdir))
    before = ledger_rows(profile)
    started = time.time()
    tick = time.monotonic()
    run = subprocess.run(
        [HERMES, "-p", profile, "chat", "-q", prompt, "--oneshot"],
        capture_output=True, text=True, timeout=int(os.environ.get("S1P_BENCH_TIMEOUT", "900")),
    )
    seconds = round(time.monotonic() - tick, 1)
    session_id, usage = session_row(profile, started)
    after = ledger_rows(profile)

    record = {
        "task": args.task,
        "kind": task["kind"],
        "arm": args.arm,
        "repeat": args.repeat,
        "profile": profile,
        "seconds": seconds,
        **session_stats(profile, session_id),
        "exit_code": run.returncode,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_tokens"),
        "api_calls": usage.get("api_calls"),
        "session_id": session_id,
        "planner_calls": len(after) - len(before),
        "planner_usd": round(
            sum(float(row.split(":")[1]) for row in after[len(before):]), 8
        ),
        "outcome": outcome(args.task, workdir, run.stdout),
        "stdout_tail": run.stdout.strip().splitlines()[-3:] if run.stdout.strip() else [],
        "stderr_tail": run.stderr.strip().splitlines()[-3:] if run.stderr.strip() else [],
        "workdir": str(workdir),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    target = RESULTS / f"{args.task}-{args.arm}-{args.repeat}.json"
    target.write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

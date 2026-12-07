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
    args = parser.parse_args()

    task = next(t for t in TASKS if t["id"] == args.task)
    profile = PROFILES[args.arm]
    workdir = WORK / f"{args.task}-{args.arm}-{args.repeat}"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)

    usage_path = workdir / "usage.json"
    setup(args.task, workdir)
    prompt = task["prompt"].format(dir=str(workdir))
    before = ledger_rows(profile)
    started = time.monotonic()
    run = subprocess.run(
        [HERMES, "--usage-file", str(usage_path), "-p", profile, "-z", prompt],
        capture_output=True, text=True, timeout=int(os.environ.get("S1P_BENCH_TIMEOUT", "900")),
    )
    seconds = round(time.monotonic() - started, 1)
    usage = json.loads(usage_path.read_text()) if usage_path.exists() else {}
    after = ledger_rows(profile)

    record = {
        "task": args.task,
        "kind": task["kind"],
        "arm": args.arm,
        "repeat": args.repeat,
        "profile": profile,
        "seconds": seconds,
        "turn_seconds": turn_span(profile, usage.get("session_id")),
        "exit_code": run.returncode,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_tokens"),
        "api_calls": usage.get("api_calls"),
        "session_id": usage.get("session_id"),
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

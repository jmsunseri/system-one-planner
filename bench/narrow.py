"""The narrow suite: five tasks that each catch a different way the planner can lose, and gates.

    python bench/narrow.py            # run every task, both arms, twice, then judge
    python bench/narrow.py --judge    # only re-print the verdict from the records on disk

Wall clock is not the criterion by itself — a turn that produces the right answer after three times
the steps is a failure even when it is quick. Each task states what it is for, and the gates are:

  outcome      both arms solve it (tests pass, file has links, count is right, answer non-empty)
  steps        the planner arm runs no more tool calls than stock + 2
  writes       no write_file that writes an empty payload
  time         the planner arm's turn is at most stock × 1.5 + 3 s
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench" / "results"
PYTHON = sys.executable

SUITE = [
    ("chat-explain", "a turn that needs no tool: the planner must not slow it down"),
    ("simple-time", "one ordinary string: clef only, no extraction, one model call either way"),
    ("simple-issues", "a two-step lookup where stock takes three calls: no extra iteration"),
    ("research-save", "search then write: the forced-payload loop used to write four empty files"),
    ("code-fib", "a long coding task: the planner must not add iterations it cannot fill"),
]


def run(task: str, arm: str, repeat: int) -> dict:
    subprocess.run(
        [PYTHON, str(ROOT / "bench" / "run.py"), "--task", task, "--arm", arm, "--repeat", str(repeat)],
        check=True, capture_output=True, text=True,
    )
    return json.loads((RESULTS / f"{task}-{arm}-{repeat}.json").read_text())


def outcome_ok(record: dict) -> bool:
    check = record["outcome"]
    if "tests_pass" in check:
        return bool(check["tests_pass"])
    if "links" in check:
        return check["links"] >= 2
    if "says_two" in check:
        return bool(check["says_two"])
    return int(check.get("answer_chars") or 0) > 0


def medians(task: str, arm: str, repeats: int) -> dict:
    records = [json.loads((RESULTS / f"{task}-{arm}-{n}.json").read_text()) for n in range(1, repeats + 1)]
    turn = statistics.median(r.get("turn_seconds") or r["seconds"] for r in records)
    return {
        "turn": turn,
        "model": statistics.median(r.get("model_turns") or 0 for r in records),
        "tools": statistics.median(r.get("tool_runs") or 0 for r in records),
        "empty": max(r.get("empty_writes") or 0 for r in records),
        "calls": statistics.median(r.get("planner_calls") or 0 for r in records),
        "tokens": statistics.median(r.get("model_tokens") or 0 for r in records),
        "usd": statistics.median(r.get("planner_usd") or 0 for r in records),
        "ok": all(outcome_ok(r) for r in records),
    }


def judge(repeats: int) -> int:
    print(f"{'task':16} {'off':>7} {'on':>7} {'Δ':>7}  {'steps off/on':>13} {'writes':>6} "
          f"{'planner':>16}  verdict")
    failures = 0
    for task, _why in SUITE:
        off = medians(task, "off", repeats)
        on = medians(task, "on", repeats)
        delta = on["turn"] - off["turn"]
        budget = off["turn"] * 1.5 + 3
        checks = {
            "outcome": off["ok"] and on["ok"],
            "steps": on["tools"] <= off["tools"] + 2,
            "writes": on["empty"] == 0,
            "time": on["turn"] <= budget,
        }
        bad = [name for name, ok in checks.items() if not ok]
        failures += bool(bad)
        print(
            f"{task:16} {off['turn']:6.1f}s {on['turn']:6.1f}s {delta:+6.1f}s  "
            f"{off['tools']:5.0f}/{on['tools']:<6.0f} {on['empty']:6d} "
            f"{on['calls']:6.0f} calls ${on['usd']:<7.5f} "
            f"{'PASS' if not bad else 'FAIL: ' + ','.join(bad)}"
        )
    print()
    print("PASS" if not failures else f"{failures} of {len(SUITE)} tasks outside their gates")
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if not args.judge:
        for task, why in SUITE:
            print(f"# {task}: {why}", flush=True)
            for arm in ("off", "on"):
                for repeat in range(1, args.repeats + 1):
                    record = run(task, arm, repeat)
                    print(f"  {task:16} {arm:3} {repeat}  turn {record.get('turn_seconds')}s  "
                          f"model {record.get('model_turns')} ({record.get('model_tokens')} tok)  "
                          f"tools {record.get('tool_runs')}  "
                          f"empty {record.get('empty_writes')}  ${record.get('planner_usd'):.5f}",
                          flush=True)
    return judge(args.repeats)


if __name__ == "__main__":
    raise SystemExit(main())

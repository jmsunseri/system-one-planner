"""Turn bench/results/*.json into the markdown table the README carries.

    python bench/summarise.py > bench/summary.md

Medians, not means: one network hiccup should not become a headline. Costs are the planner's own
vendor calls in USD; the main model's price is not configured in this profile, so its side is
reported in tokens and calls. Time is the turn the agent ran (`turn_seconds`: first message to last),
not the wall clock around the subprocess, which carries six to eight seconds of Hermes start-up that
both arms pay.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench" / "results"
ORDER = ["chat-explain", "simple-time", "simple-lines", "simple-todos", "simple-issues",
         "research-version", "research-save", "code-fib", "search-todos"]
ARMS = ["off", "on"]


def load() -> dict[tuple[str, str], list[dict]]:
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for path in sorted(RESULTS.glob("*.json")):
        record = json.loads(path.read_text())
        grouped[(record["task"], record["arm"])].append(record)
    return grouped


def passed(records: list[dict]) -> str:
    checks = [r["outcome"] for r in records]
    if all("tests_pass" in c for c in checks):
        return f"{sum(1 for c in checks if c['tests_pass'])}/{len(checks)} tests pass"
    if all("links" in c for c in checks):
        return f"{sum(1 for c in checks if c['links'] >= 2)}/{len(checks)} files with 2 links"
    if all("says_two" in c for c in checks):
        return f"{sum(1 for c in checks if c['says_two'])}/{len(checks)} counted both matches"
    return f"{sum(1 for c in checks if r_ok(c))}/{len(checks)} answered"


def r_ok(check: dict) -> bool:
    return int(check.get("answer_chars") or 0) > 0


def main() -> None:
    grouped = load()
    print("| task | arm | runs | median turn time | LLM calls | input tokens | output tokens | planner calls | planner cost / run | outcome |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for task in ORDER:
        for arm in ARMS:
            records = grouped.get((task, arm), [])
            if not records:
                continue
            spans = [r.get("turn_seconds") if r.get("turn_seconds") is not None else r["seconds"]
                     for r in records]
            seconds = statistics.median(spans)
            calls = statistics.median(r["api_calls"] or 0 for r in records)
            tokens_in = statistics.median(r["input_tokens"] or 0 for r in records)
            tokens_out = statistics.median(r["output_tokens"] or 0 for r in records)
            planner_calls = statistics.median(r["planner_calls"] for r in records)
            planner_usd = statistics.median(r["planner_usd"] for r in records)
            print(
                f"| {task} | {arm} | {len(records)} | {seconds:g} s | {calls:g} | {tokens_in:,.0f} | "
                f"{tokens_out:,.0f} | {planner_calls:g} | ${planner_usd:.6f} | {passed(records)} |"
            )


if __name__ == "__main__":
    main()

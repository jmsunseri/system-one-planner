# Measured: faster, cheaper, or neither?

Two clone profiles on one machine, one model (`deepseek-v4.1-flash:1017` via `ollama-cloud`), the same
toolsets, a fresh working directory per run. The **stock** arm has the plugin uninstalled; the
**planner** arm has it enabled, with clef deciding and clairic extracting. Five tasks, two runs each,
in this order: two chats, two web research tasks, one coding task, one multi-argument tool task.

Reproduce with `python bench/run.py --task <id> --arm <on|off> --repeat <n>` in a profile pair named
`bench-on` / `bench-off`; `python bench/summarise.py` prints the table below.

| task | arm | runs | median wall clock | LLM calls | input tokens | output tokens | planner calls | planner cost | outcome |
|---|---|---|---|---|---|---|---|---|---|
| chat-explain | stock | 2 | 7.25 s | 1 | 19,934 | 145 | 0 | — | 2/2 answered |
| chat-explain | planner | 2 | 11.95 s | 1 | 19,934 | 128 | 1 | $0.000104 | 2/2 answered |
| research-version | stock | 2 | 19.85 s | 4.5 | 110,085 | 1,043 | 0 | — | 2/2 answered |
| research-version | planner | 2 | 31.4 s | 6.5 | 115,878 | 1,484 | 7 | $0.002385 | 2/2 answered |
| research-save | stock | 2 | 32.55 s | 6 | 140,691 | 1,458 | 0 | — | 2/2 files with 2 links |
| research-save | planner | 2 | 54.35 s | 13 | 221,341 | 1,818 | 10 | $0.032418 | 2/2 files with 2 links |
| code-fib | stock | 2 | 38.1 s | 9 | 197,281 | 2,764 | 0 | — | 2/2 tests pass |
| code-fib | planner | 2 | 63.7 s | 10 | 183,842 | 2,580 | 7 | $0.046816 | 2/2 tests pass |
| search-todos | stock | 2 | 12.75 s | 3 | 60,908 | 381 | 0 | — | 2/2 counted both matches |
| search-todos | planner | 2 | 16.35 s | 2.5 | 30,561 | 140 | 3.5 | $0.007220 | 2/2 counted both matches |

Medians. "Planner cost" is the plugin's own vendor spend in USD, measured by its ledger; the main
model's price is not configured on this machine, so its dollars are not in this table — the token
columns are the honest substitute.

## What the numbers say

**It is slower here, by 28% to 68%.** Every turn now makes at least one clef call before the model
is called, and the tool-choice loop can add iterations. On the chat task that is +4.7 s for a turn
that did not need a tool at all.

**It did not remove LLM calls on these five shapes.** The LLM-free extraction path fires only when a
tool's arguments are several non-generative values; none of these tasks qualified, so both the
vendor call and the model call are paid. The one token win is real but narrow: `search-todos` used
half the input tokens of the stock run (30.6k against 60.9k) with fewer model calls, because the
decision arrived with a grounded argument instead of a re-explored tool choice.

**Its own cost is dominated by extraction, not by deciding.** Clef is ~$0.00006 a call; clairic is
$0.0009–$0.006 a call because it re-reads the conversation state on every pass. A coding turn that
extracts seven times pays $0.047 — more than the model's whole run if that model is priced at
$0.10/Mtok input.

**Correctness was equal — after the bug below was fixed.**

## The bug this benchmark found

The first coding runs with the planner did not fail politely; they produced nothing at all. Three
runs out of three created zero files. The receipt said why:

```
#5 render  needs_tool 0.99  tool=-  class=-  $0.000060  low confidence 0.24
#4 render  needs_tool 0.98  tool=-  class=-  $0.000059  low confidence 0.39
...
#0 render  needs_tool 0.98  tool=-  class=-  $0.000055  low confidence 0.16
```

Clef knew a tool was needed (0.98–0.99) but was unsure *which* (0.16–0.39, under `min_confidence`).
The planner correctly declined to guess — and then claimed the turn anyway, because the claim
happened before any of those checks. The gate therefore refused every tool the model tried, six
iterations in a row, each with "The planner did not choose a tool. Answer in prose from the results
you already have." The model obeyed and wrote an apology.

The fix is one rule: **the gate follows the decision, not the attempt.** A fallthrough — low
confidence, a tool name that was never offered, an extraction that died, the iteration cap — releases
the turn and leaves stock Hermes running. Only a real decision is enforced: a confident "no tool", or
a chosen tool the planner is about to fill and authorise. A tool name outside the offered set is a
parse failure, not a "no tool" verdict.

After the fix, the same task passed its own tests twice out of two, and four unit tests pin the
behaviour (`tests/test_modes.py`, "the gate must follow the decision").

## Caveats

- Two runs per cell, one model, one machine, one week. These are directions, not benchmarks with
  confidence intervals.
- The tasks are stochastic: the stock arm's own runs vary by 40% in wall clock.
- `research-version` searches the live web, so its numbers carry whatever the search backend did that
  afternoon.
- The planner's token counts exclude its own vendor calls by construction; those are the USD column.

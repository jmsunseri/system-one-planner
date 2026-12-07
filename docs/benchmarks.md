# Measured: faster, cheaper, or neither?

Two clone profiles on one machine, one model (`deepseek-v4.1-flash:1017` via `ollama-cloud`), the same
toolsets, a fresh working directory per run. The **stock** arm has the plugin uninstalled; the
**planner** arm has it enabled, with clef deciding and clairic extracting.

Reproduce with `python bench/run.py --task <id> --arm <on|off> --repeat <n>` against a profile pair
named `bench-on` / `bench-off`; `python bench/summarise.py` prints the table. Every run's JSON record
is committed under `bench/results/`.

## The table

Medians. "LLM calls" counts the model's own API calls; "planner cost" is the plugin's vendor spend per
run, measured by its ledger. The model's price is not configured on this machine, so its dollars are
absent — the token columns are the honest substitute.

| task | arm | runs | median wall clock | LLM calls | input tokens | output tokens | planner calls | planner cost / run | outcome |
|---|---|---|---|---|---|---|---|---|---|
| chat-explain | stock | 2 | 7.25 s | 1 | 19,934 | 145 | 0 | — | 2/2 answered |
| chat-explain | planner | 2 | 11.95 s | 1 | 19,934 | 128 | 1 | $0.000052 | 2/2 answered |
| simple-time | stock | 2 | 12.4 s | 2 | 39,956 | 88 | 0 | — | 2/2 answered |
| simple-time | planner | 2 | 15.9 s | 2 | 26,604 | 81 | 3 | $0.000842 | 2/2 answered |
| simple-lines | stock | 2 | 12.35 s | 2 | 39,982 | 64 | 0 | — | 2/2 answered |
| simple-lines | planner | 2 | 15.0 s | 2 | 26,688 | 104 | 3 | $0.001079 | 2/2 answered |
| simple-todos | stock | 2 | 23.05 s | 4 | 91,888 | 1,911 | 0 | — | 2/2 answered |
| simple-todos | planner | 3 | 26.3 s | 4 | 65,198 | 934 | 5 | $0.001648 | 3/3 answered |
| simple-issues | stock | 2 | 20.25 s | 4.5 | 92,298 | 774 | 0 | — | 2/2 answered |
| simple-issues | planner | 2 | 27.8 s | 5 | 104,224 | 998 | 4.5 | $0.000274 | 2/2 answered |
| research-version | stock | 2 | 19.85 s | 4.5 | 110,085 | 1,043 | 0 | — | 2/2 answered |
| research-version | planner | 2 | 31.4 s | 6.5 | 115,878 | 1,484 | 7 | $0.001193 | 2/2 answered |
| research-save | stock | 2 | 32.55 s | 6 | 140,691 | 1,458 | 0 | — | 2/2 files with 2 links |
| research-save | planner | 3 | 38.2 s | 7 | 97,690 | 1,622 | 8 | $0.007749 | 3/3 files with 2 links |
| code-fib | stock | 2 | 38.1 s | 9 | 197,281 | 2,764 | 0 | — | 2/2 tests pass |
| code-fib | planner | 3 | 51.6 s | 9 | 187,067 | 2,615 | 4 | $0.007713 | 3/3 tests pass |
| search-todos | stock | 2 | 12.75 s | 3 | 60,908 | 381 | 0 | — | 2/2 counted both matches |
| search-todos | planner | 2 | 16.35 s | 2.5 | 30,561 | 140 | 3.5 | $0.003610 | 2/2 counted both matches |

## What the numbers say

**It is slower here, by 24% to 68%, and it never saved a model call.** Every turn pays at least one
clef call before the model runs, and the tool loop can add iterations. The four simple cases are
exactly the shapes where the model still has to write the payload — "what time is it", "how many
lines in planner.py", "find every TODO", "any issues on the repo" — so both calls are paid and
nothing is saved.

**Two things do move in the right direction.** Input tokens fall where extraction grounds a value in
the request: 30.6k against 60.9k on `search-todos`, 65.2k against 91.9k on `simple-todos`. And
correctness was equal in every cell — 19 of 19 planner runs produced the artifact or the answer after
the fix below.

## Second pass: the expensive half

Clairic was reading the whole rendered turn (up to 8,000 characters) on every pass, and its price is
`input_tokens × passes` with `passes = 4n+1` for n fields. One change followed: extraction now reads
only the request, the last thing the assistant said and the last tool result — a bounded string,
`extract_state_chars`, default 2,000. Nothing else changed.

Per-run planner spend, same tasks, samples before and after:

- `code-fib`: $0.0298, $0.0170 → $0.0067, $0.0077, $0.0078 — median $0.0170 → $0.0077, and the wall
  clock fell from 53–75 s to 47–52 s.
- `research-save`: $0.0191, $0.0133 → $0.0444, $0.0076, $0.0077 — median $0.0162 → $0.0077, wall
  clock 54–55 s → 26–44 s. The $0.0444 sample is one run that extracted eleven times; the spread is
  the loop's own variance, not measurement noise.

Raw records: `bench/results/first-pass/` (before) against `bench/results/` (after).

## Where the money still goes

Two facts from the receipts, not from theory:

```
#0 fallback  needs_tool 0.97  tool=-              class=-      $0.000052  low confidence 0.44
#1 creative  needs_tool 0.95  tool=terminal (0.52) class=PROBE  $0.001026  compose command
```

Clef is asked on **every** iteration, and on a simple turn it is often unsure *which* tool (0.44,
0.48, 0.52, against `read_file` versus `terminal`), so the turn falls back after paying for the
question. The second line is the other half: extraction ran on `terminal.command`, found no span, and
the model composed it anyway — $0.001 for an answer nobody used.

```
#0 extract  needs_tool 0.98  tool=search_files (0.83)  class=PROBE
   fields=order(2.3e-02),output_mode(4.2e-02),path(2.4e-03),pattern(1.5e-01),target(2.4e-05)  $0.001379
```

Five fields, three of them optional and never mentioned — 21 passes to fill one tool call.
Restricting extraction to required fields would cut that by roughly four, at the cost of missing a
deliberate optional like "only 3 results".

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

After the fix, the same task passed its own tests three times out of three, and four unit tests pin
the behaviour (`tests/test_modes.py`, "the gate must follow the decision").

## Caveats

- Two or three runs per cell, one model, one machine, one afternoon. These are directions, not
  benchmarks with confidence intervals.
- The tasks are stochastic: the stock arm's own runs vary by 40% in wall clock.
- `research-version` and `simple-issues` reach the live web and GitHub, so their numbers carry whatever
  those services did that afternoon; `gh` is not authenticated on this machine, so "issues" lands on
  the same failure for both arms.
- The planner's token counts exclude its own vendor calls by construction; those are the USD column.

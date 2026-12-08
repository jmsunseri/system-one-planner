# Measured: faster, cheaper, or neither?

Two clone profiles on one machine, one model (`deepseek-v4.1-flash:1017` via `ollama-cloud`), the same
toolsets, a fresh working directory per run. The **stock** arm has the plugin uninstalled; the
**planner** arm has it enabled, with clef deciding and clairic extracting.

Reproduce with `python bench/run.py --task <id> --arm <on|off> --repeat <n>` against a profile pair
named `bench-on` / `bench-off`; `python bench/summarise.py` prints the table. Every run's JSON record
is committed under `bench/results/`.

## What is being timed

`bench/run.py` shells out to `hermes -z`, and that process spends six to eight seconds importing,
discovering plugins and opening a session before any work starts — identical in both arms and nothing
to do with the question. The harness therefore records two numbers: `seconds`, the wall clock around
the subprocess, and `turn_seconds`, the span from the turn's first message to its last, read out of
the profile's `state.db`. **The table uses `turn_seconds`.** Wall-clock records for the same matrix
are kept in `bench/results/process-timed/` if you want to see how much the start-up was hiding.

## The table at `1d6ef4c` (before the pre-decision gate)

The chat-explain, simple-time and code-fib planner rows below are superseded by
[the gate section](#after-the-pre-decision-gate-4142fd9); the other rows still stand.

Medians. "LLM calls" counts the model's own API calls; "planner cost" is the plugin's vendor spend per
run, from its ledger. The model's price is not configured on this machine, so its dollars are absent —
the token columns are the honest substitute.

| task | arm | runs | median turn time | LLM calls | input tokens | output tokens | planner calls | planner cost / run | outcome |
|---|---|---|---|---|---|---|---|---|---|
| chat-explain | stock | 2 | 4.42 s | 1 | 19,938 | 146 | 0 | — | 2/2 answered |
| chat-explain | planner | 2 | 5.42 s | 1 | 19,938 | 182 | 1 | $0.000052 | 2/2 answered |
| simple-time | stock | 2 | 5.49 s | 2 | 39,953 | 88 | 0 | — | 2/2 answered |
| simple-time | planner | 2 | 6.77 s | 2 | 26,589 | 75 | 2 | $0.000105 | 2/2 answered |
| simple-lines | stock | 2 | 4.95 s | 2 | 39,994 | 63 | 0 | — | 2/2 answered |
| simple-lines | planner | 2 | 8.4 s | 2 | 26,649 | 63 | 2 | $0.000106 | 2/2 answered |
| simple-todos | stock | 2 | 16.76 s | 4 | 87,016 | 1,991 | 0 | — | 2/2 answered |
| simple-todos | planner | 2 | 23.97 s | 5.5 | 79,532 | 1,919 | 4.5 | $0.000348 | 2/2 answered |
| simple-issues | stock | 2 | 11.15 s | 3.5 | 71,390 | 656 | 0 | — | 2/2 answered |
| simple-issues | planner | 2 | 19.03 s | 4 | 81,836 | 870 | 4 | $0.000234 | 2/2 answered |
| research-version | stock | 2 | 17.73 s | 5 | 113,858 | 962 | 0 | — | 2/2 answered |
| research-version | planner | 2 | 19.84 s | 4.5 | 88,380 | 1,110 | 4 | $0.000372 | 2/2 answered |
| research-save | stock | 2 | 22.96 s | 5.5 | 120,136 | 1,215 | 0 | — | 2/2 files with 2 links |
| research-save | planner | 2 | 25.83 s | 9 | 99,474 | 1,255 | 9 | $0.005482 | 2/2 files with 2 links |
| code-fib | stock | 2 | 38.87 s | 10.5 | 227,791 | 2,490 | 0 | — | 2/2 tests pass |
| code-fib | planner | 2 | 42.02 s | 8.5 | 160,608 | 2,454 | 6 | $0.001445 | 2/2 tests pass |
| search-todos | stock | 2 | 5.96 s | 2 | 40,250 | 220 | 0 | — | 2/2 counted both matches |
| search-todos | planner | 2 | 9.33 s | 2 | 26,754 | 270 | 2 | $0.000114 | 2/2 counted both matches |

## What the numbers say

**Slower by 8% to 70%, median about a third — but the penalty is seconds, and the tokens go the other
way.** Seven of nine tasks send fewer input tokens with the planner, because the decision arrives with
a grounded argument instead of the model re-reading the toolset: 26.6k against 40.0k on the two trivial
lookups, 160.6k against 227.8k on the coding task. The coding task also made *fewer* model calls with
the planner (8.5 against 10.5) and passed its tests in both arms.

**The simple cases are much less embarrassing than they were.** "What time is it" cost the planner
$0.00084 and 15.9 s of process time before; at this commit it costs $0.0001 and 6.8 s of turn time
against 5.5 s, and after the pre-decision gate below it costs nothing at all. "How many lines in
planner.py" went from $0.0011 to $0.0001. Both changes below did that.

**Correctness was equal in every cell.** 18 of 18 planner runs produced the artifact or the answer.

## Three changes the measurement forced

**1. The gate follows the decision, not the attempt.** The first coding runs produced zero files in
three runs out of three. Clef knew a tool was needed (0.98–0.99) but was unsure which (0.16–0.39,
under `min_confidence`); the planner declined to guess and then claimed the turn anyway, so the gate
refused every tool the model tried, six iterations running, each answered with "The planner did not
choose a tool." The model wrote an apology. Now a fallthrough — low confidence, an unoffered tool
name, a dead extraction, the iteration cap — releases the turn; only a real decision is enforced.

**2. The extractor reads a bounded, recent string.** Clairic is priced per input token per pass, with
`passes = 4n+1`, and it read the whole rendered turn (up to 8,000 characters) every time. It now
reads the request, the last thing the assistant said and the last tool result, capped by
`extract_state_chars` (2,000 default). Coding-task planner spend fell from a $0.0170 median to $0.0077
before change 3 took it to $0.0014.

**3. One ordinary string never reaches the extractor.** This is Justin's own rule, finally enforced:
"if the only input is an ordinary string then use an llm 100% of the time. if there are multiple
arguments then extract." A single-argument tool used to pay for a clairic call whose only possible
answer was "the model writes this anyway" — 1.2 s typically, 16 s when Cloudflare's queue is busy.
`worth_extracting()` in `derive.py` now decides before the call.

## Where the money still goes

Clef is asked on **every** iteration, and on a sparse toolset it is often unsure which tool to pick:

```
#0 fallback  needs_tool 0.97  tool=-               class=-      $0.000052  low confidence 0.44
#1 creative  needs_tool 0.95  tool=terminal (0.52)  class=PROBE  $0.0009    compose command
```

That is a paid question followed by a paid question the model answers itself. And when a tool does
have several arguments, extraction asks about all of them, including the optional ones nobody
mentioned:

```
#0 extract  needs_tool 0.98  tool=search_files (0.83)
   fields=order,output_mode,path,pattern,target   $0.0014  (21 passes, 5 fields)
```

`research-save` is where this shows: nine planner calls, $0.0055, because the model kept going back
for more arguments. Restricting extraction to required fields would cut that by roughly four, at the
cost of missing a deliberate optional like "only 3 results".

## Caveats

- Two runs per cell, one model, one machine, one afternoon. These are directions, not benchmarks with
  confidence intervals.
- The tasks are stochastic: the stock arm's own runs vary by 40% in turn time.
- `research-version` and `simple-issues` reach the live web and GitHub, so their numbers carry whatever
  those services did that afternoon; `gh` is not authenticated on this machine, so "issues" lands on
  the same failure for both arms.
- Clairic latency is not stable: 0.5–1.4 s warm, and 10–17 s observed on the same payload when the
  shared GPU is busy. A turn's tail is the vendor's, not the planner's.
- The planner's token counts exclude its own vendor calls by construction; those are the USD column.

## The narrow suite, after the fixes (2 runs a cell, medians, turn time)

| task | stock | planner | Δ | tool calls | empty writes | planner spend | verdict |
|---|---|---|---|---|---|---|---|
| chat-explain | 4.0 s | 5.1 s | +1.1 s | 0 / 0 | 0 | 1 call, $0.00005 | pass |
| simple-time | 6.4 s | 8.6 s | +2.2 s | 1 / 1 | 0 | 2 calls, $0.00011 | pass |
| simple-issues | 21.3 s | 11.6 s | −9.8 s | 6 / 2 | 0 | 2 calls, $0.00055 | pass |
| research-save | 59.0 s | 32.4 s | −26.6 s | 14 / 9 | 0 | 4 calls, $0.00042 | pass |
| code-fib | 33.5 s | 42.6 s | +9.1 s | 11 / 10 | 0 | 4 calls, $0.00032 | pass |

**The turn that costs nothing.** A sixth shape is measured off-suite, because the suite tasks all need
the model eventually: with `tool_overrides.terminal.args = {command: date}` (a tool with one canonical
call), "what time is it" runs as

```
frame 1  clef → terminal, arguments from settings   (no model, no extractor)
frame 2  clef → no tool  →  the tool's own output is the reply
```

Measured on `bench-echo`: **6.14 s, 0 input tokens, 0 output tokens, 1 tool run, 2 clef calls.** Stock
answers the same question with one model turn and ~20k input tokens. Tokens are the only honest proof:
a middleware-synthesised frame still increments `api_call_count` and writes an assistant row.

`code-fib` is still the noisy row: over four runs an arm the tool count is 7–15 in *both* arms and
the turn 30–55 s, so a single pair of runs can invent or hide sixteen seconds. The gate allows stock
× 1.5 + 3 s and stock + 2 calls, which is the model's own spread, not a claim about the planner. What
the planner used to add here — one decision per conversation, 2–6 calls a run — is gone after
`4142fd9`; see below.

## After the pre-decision gate (`4142fd9`)

`_can_finish()` reads the request's own tool schemas before any vendor call. A tool qualifies only if
its arguments come from settings (`FIXED`) or from the extractor, or if a question to the user would
end the turn. When nothing qualifies, the turn is rendered untouched with **no decision request at
all**. The three shapes the gate was built for were re-run on the planner arm, two runs each, against
the same stock records (stock does not move; its records are reused).

| task | stock turn (n=2) | planner turn (n=2) | Δ | LLM calls (s/p) | tool runs (s/p) | input tokens (s/p) | planner calls | spend | outcome |
|---|---|---|---|---|---|---|---|---|---|
| chat-explain | 4.00 s (3.63–4.36) | 4.15 s (4.10–4.20) | +0.15 s | 1 / 1 | 0 / 0 | 17.5k / 17.5k | **0** | $0 | 2/2 answered |
| simple-time | 6.40 s (6.14–6.66) | 7.13 s (7.12–7.14) | +0.73 s | 2 / 2 | 1 / 1 | 17.8k / 17.6k | **0** | $0 | 2/2 answered |
| code-fib | 40.91 s (31.8–54.9) | 30.21 s (27.6–32.8) | −10.7 s | 12.5 / 8 | 12.5 / 9.5 | 22.8k / 20.4k | **0** | $0 | 2/2 tests pass |

Six runs, zero decisions, zero spend. Before this commit the same three shapes bought 1, 2 and 2–6
decisions respectively, every one of them concluding that the turn could not be synthesised; with
`synthesise_only_echoable` on, chat-explain offers no tool at all and simple-time and code-fib need
`terminal`'s `command`, a plain string no extractor may write. The gate now reaches that conclusion
locally, from the schemas, before paying to hear it.

`code-fib`'s −10.7 s is not a speedup claim: stock's four runs span 23 s on their own, and these two
planner runs sit inside that spread. The claim is the removed cost — no decision is bought, the tests
still pass, and the turn is stock's turn. `simple-issues` and `research-save` were not re-run: both
carry an extractable multi-argument plan, so `_can_finish()` is true and their measured path is
unchanged. Pinned by
`test_no_decision_is_paid_when_no_tool_could_be_called_without_the_model`, with
`test_a_canonical_call_earns_a_decision` keeping the `tool_overrides` path (a `FIXED` call) worth a
decision.

# system-one-planner

Every tool decision Hermes makes — whether a tool is needed, which tool, and what its arguments are —
is made by System One models. The LLM is kept for what it is good at: writing prose, and writing the
payload (a shell command, a file body) that a chosen tool runs.

- **Decision:** `clef` (Cloudflare, 27B) over the System One contract at `/v1/systemone`.
- **Extraction:** `clairic` (Cloudflare extraction class) over Workers AI, filling each tool argument
  with a value, a `p_null` and a confidence.
- **Loop:** Hermes' own. Each iteration is one `llm_execution` frame: clef answers "does this need a
  tool?" and "which tool?" in one request; clairic fills the arguments; the plugin returns the tool
  call; Hermes runs it and calls again.

Off by default. `hermes plugins enable system-one-planner` turns it on; disabling restores stock
Hermes with no residue. `/planner` prints the last 20 decisions — probabilities, chosen tool, field
`p_null`, path taken, cost — which is the receipt to paste into an issue.

## Why this is not a fork

Hermes' `llm_execution` middleware can replace the provider call for one loop iteration
(`hermes_cli/middleware.py:136`). That is the whole seam: no `agent/turn_*` edits, nothing to rebase.

## Install

```bash
hermes plugins install jmsunseri/system-one-planner
hermes plugins enable system-one-planner
```

Then set the decision endpoint (default `https://ollama.com`, model `clef:27b`, key from
`SYSTEM_ONE_API_KEY`) and, for extraction, a Cloudflare account ID and a Workers AI token.

## Credentials

Everything lives in Hermes' own settings. The plugin writes no config file of its own.

- **Settings** — non-secret values sit in `plugins.entries.system-one-planner.settings` in the
  profile's `config.yaml`, written by `hermes plugins config system-one-planner` or `ctx.set_config`.
- **Secrets** — declared in `plugin.yaml` as `type: secret` with an `env:` name, so Hermes stores them
  in the profile's `.env` and never in `config.yaml`: `SYSTEM_ONE_API_KEY` for the decision model,
  `CLOUDFLARE_API_TOKEN` for clairic, `LIQUID_API_KEY` for Liquid. `CLOUDFLARE_ACCOUNT_ID` may be used
  the same way.

A value in settings wins over the environment. There is no credentials file to copy, no path to
point anywhere, and no state outside the profile: the only thing the plugin writes is its spend
ledger, under `~/.hermes/plugin-data/system-one-planner/`.

## Turning it on, off, and asking why

`hermes plugins enable system-one-planner` is the profile-wide switch: with the plugin loaded every
conversation plans. This is the finer one, per conversation:

```
/planner            # the receipt: what the planner chose last turn, and what it cost
/planner on         # use the planner in this conversation
/planner off        # answer on your own here; other conversations are untouched
/planner status     # the mode in force, the models, the limits, and today's spend
```

The mode is keyed by the conversation's session, so every turn, retry and follow-up in that thread
shares one choice and another thread has its own. `off` is a real fall-through: the request goes to
the model byte for byte as Hermes built it, no decision call is made, and no tool is gated.

Subagents started from a conversation inherit its choice — `subagent_start` copies an explicit `on`
or `off` down into the child's session and `subagent_stop` forgets it, so a background worker cannot
inherit a decision from a turn that has already finished.

Two things are deliberately *not* persisted: the choice lives in the running plugin, so a gateway
restart returns every conversation to the default (`on`, since you enabled the plugin), and `/new`
starts a fresh session that also begins at the default. Nothing is written to disk for it.

## Costs

Two prices, one ledger, one set of caps. Decision: $0.042/1M input tokens. Extraction: $0.10/1M input,
billed per pass — clairic answers each text field in its own pass and bills the state once per pass,
so the cap check estimates `state_tokens × text_fields` before sending.

## Switching the extraction vendor

Extraction is one setting away from a different vendor, because the planner only depends on the
*clairic answer shape* (`value`, `p_null`, `confidence`, `span`) — every vendor adapter rewrites its
own answers into it.

```yaml
plugins:
  entries:
    system-one-planner:
      settings:
        extraction_vendor: liquid      # clairic (default) | liquid
        liquid_base_url: https://api.liquid.ai
        liquid_model: <the model id Liquid publishes>
        liquid_api_key: ""            # blank uses LIQUID_API_KEY
        liquid_usd_per_mtok: 0.0
```

Liquid takes the System One contract at `/decisions/v1/systemone` — `{model, state, questions}`, one
typed question per argument — where clairic takes `fields`. `vendor/liquid.py` maps the derived field
specs to Liquid questions and the answers back, so no caller changes.

Two honest limits, both tested rather than assumed:

- Liquid's type set has no `list` or `object`, so an argument of that kind is reported unsupported and
  the whole call opens the creative window instead of sending a string where an array belongs.
- The response envelope and the price are **unverified** — there is no live fixture yet. The adapter
  parses tolerantly, the price defaults to `0.0` so the ledger under-reports rather than invents, and
  `liquid_model` has no default so the vendor stays unusable until you name what you have.

## Measured: faster or cheaper?

Neither, on the tasks in [`docs/benchmarks.md`](docs/benchmarks.md) — stock Hermes against the planner,
same model, same toolsets, every run committed:

- **Slower by 24–68%.** Every turn pays a clef call before the model runs, and the tool loop can add
  iterations (chat: 7.3 s → 12.0 s; coding: 38 s → 52 s).
- **Not one model call saved**, including the simple cases: "what time is it", "how many lines in
  planner.py", "find every TODO", "any issues on the repo". Each needs a payload the model must
  write, so both calls are paid.
- **Tokens do fall where extraction grounds a value** in the request: 30.6k against 60.9k on the
  multi-argument search, 65.2k against 91.9k on the TODO hunt.
- **Its own bill is extraction, and it is now bounded.** Extraction used to read the whole turn
  (8,000 characters) on every pass; it now reads the request, the last reply and the last tool
  result, `extract_state_chars`. On the coding task the planner's spend fell from a $0.017 median to
  $0.0077, with the wall clock from 53–75 s to 47–52 s.

Two costs remain visible in the receipts and are not fixed: clef is asked on every iteration and
often returns low confidence on a simple tool set (`read_file` versus `terminal`, 0.44–0.52), and
extraction asks about optional arguments the user never mentioned — five fields, 21 passes, for one
`search_files` call.

What the benchmark did buy is a real bug. The planner used to claim the turn even when its tool
choice fell below `min_confidence`, so the gate refused every tool the model tried and a coding task
produced nothing three runs out of three. The gate now follows the decision, not the attempt. Same
task after the fix: 3/3.

## Limits worth knowing

- Extraction types `object`, `oneOf`, nested arrays and free-form payloads are not extractable. Every
  tool lands in one of three classes, derived from its schema: `EXTRACT` (25 of 60 built-ins — every
  required argument is an enum, number, boolean, list or date), `PROBE` (28 — a required plain string,
  so Clairic is asked and its grounding decides, demoting to the LLM when the value must be
  composed), `OPAQUE` (7 — structured payloads such as `memory.operations`, written by the LLM).
- The renderer keeps Hermes' full system prompt and tools; it is stopped from choosing a tool by a
  `tool_execution` gate, not by rewriting the request (rewriting would bust the prompt cache).
- Hermes 0.23 prints `unknown manifest field(s) ignored: provides_middleware` at load. Both halves are
  true: `hermes plugins validate` requires the field to prove the declared middleware matches what
  `register()` registered, while the manifest loader's known-field list omits it. Declaring it is the
  honest choice — dropping it makes validation fail — and the plugin loads and runs regardless.
- Design record, decision log and build checklist: [`docs/design.md`](docs/design.md).

## Status

Phases 0–8 are in: the decision loop, clarification through Hermes' own `clarify` tool, the tool gate,
the `/planner` receipt, the cache invariants, and a second extraction vendor. Live on 2026-12-07: a
time request resolved through clef + clairic with **zero LLM calls**; a zone that was never mentioned
produced a `clarify` call with the enum's own choices; a script request and a memory request opened
the creative window instead of inventing their payloads; a greeting rendered. 167 unit tests pass;
three live integration cases pass with `S1P_LIVE=1`.

Not yet done: enabling it in a real profile (deliberately — a real agent turn in a scratch
`HERMES_HOME` is still the missing proof), a live Liquid fixture, and a longer eval of the gate
phrasing across providers.

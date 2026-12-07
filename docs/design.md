# system-one-planner Implementation Plan

> **For Hermes:** implement task-by-task with `subagent-driven-development`; tick the checklist in
> `2026-12-07_130044-system-one-planner-checklist.md` only in the PR that lands each item.

**Goal:** a Hermes plugin, off by default, in which every tool decision — whether a tool is needed,
which tool, and what its arguments are — is made by System One models (Cloudflare `clef` decides,
`clairic` extracts), with the LLM retained only to author generated payloads and prose.

**Architecture:** one `llm_execution` middleware replaces the provider call for each loop iteration.
It asks `clef` two questions in one request (`needs_tool` noul + `tool` choice over the tools already
offered in the request). On "tool": if the chosen tool's arguments are extractable, `clairic` fills
them and the plugin returns a synthetic chat-completions assistant message carrying the tool call;
Hermes executes it and loops, so the decide → extract → act → decide cycle is Hermes' own loop. If
the tool needs generated content, the plugin spends its one `next_call` forcing that tool so the LLM
authors the payload. On "no tool": the plugin returns `next_call` untouched and the LLM renders
prose; a `tool_execution` gate refuses any tool call the planner did not authorise.

**Tech Stack:** Python 3.11 (no third-party deps), Hermes plugin API v1, Cloudflare Workers AI REST
(`/accounts/<id>/ai/run/@cf/cloudflare/{clef,clairic}`), pytest.

---

## Verified facts this plan depends on

Read these before writing code; each one changes a design choice.

1. **The seam.** `llm_execution` middleware can replace the provider call outright:
   `agent/turn_api_call.py:128-146` calls `run_llm_execution_middleware(api_kwargs, _perform_api_call, ...)`,
   implemented at `hermes_cli/middleware.py:136`. Payload keys: `request`, `original_request`,
   `next_call`, `session_id`, `task_id`, `turn_id`, `api_request_id`, `platform`, `model`, `provider`,
   `base_url`, `api_mode`, `api_call_count`, `middleware_trace`.
2. **`next_call` is single-use per frame.** A second call raises `RuntimeError` (`hermes_cli/middleware.py`,
   `_run_execution_chain`). The plugin gets exactly one provider call per frame — that is why the
   creative window spends it on a forced tool instead of first "thinking" then acting.
3. **Any response shape is accepted, then normalised.** `agent/turn_truncation.py`
   `normalize_response_for_agent` turns the returned dict into the assistant message. Gate the plugin
   on `api_mode == "chat_completions"` (literal used throughout `agent/`); on any other mode the
   plugin must be inert and call `next_call`.
4. **The cache trap.** `agent/tool_history_as_text.py:32` rewrites tool calls and tool results into
   assistant text whenever `tool_choice == "none"`. So gating with `tool_choice="none"` changes the
   prompt bytes and loses the cache. Keep `tools` and `tool_choice` byte-identical and refuse the
   call in `tool_execution` instead.
5. **Hermes optimises prefix stability.** `agent/prompt_cache_boundary.py:26-55` registers the stable
   prefix of each built message and the cache planner puts a breakpoint there. Anything that rewrites
   earlier messages defeats it: history must be append-only, and a tool result is truncated once, at
   append time, never retroactively.
6. **Plugin API.** `ctx.register_middleware(kind, cb)` (`hermes_cli/plugins_context.py:812`),
   `ctx.get_config(key, default)` (`:75`), `ctx.register_command(name, fn, ...)` (`:511`) for
   `/planner`, `ctx.register_cli_command(...)` (`:496`). Secrets via manifest `type: secret` and
   `agent.secret_scope.get_secret`, exactly as `~/.hermes/plugins/system-one/__init__.py` does it.
7. **Subagents.** A child gets a narrowed `toolsets` list chosen by the parent
   (`agent/subagents/__init__.py:9`, `background.py:807`), MCP toolsets inherited by default
   (`config.py:215-217`), and its own `max_iterations`. The planner applies to children too (decision
   D17); it can choose only among tools the child was given and cannot widen that set.
8. **Cloudflare clef (decision).** `POST /accounts/<id>/ai/run/@cf/cloudflare/clef`, body
   `{model, state, questions}`; 1–64 questions; types `noul`, `choice`, `score`; no extraction; state
   is truncated to fit. `clef-flash` is the cheap variant. No documented criteria cap.
9. **Cloudflare clairic (extraction).** Body `{model, state, fields, reference_date, images, documents}`;
   no upper field limit; 65,273 input tokens; 4 images, 4 PDFs, 16 MiB body; types `text, number,
   boolean, enum, object, list, date, time, datetime, duration, compute, estimate, source_only`;
   `$0.10/M` input, no output charge; **each text field is its own pass and the state is billed once
   per pass** (`usage.passes`). Measured live on 2026-12-07: two fields returned
   `usage.passes: 9`, so the cap check estimates `4 × fields + 1` passes as a ceiling. Answers carry `value`, `p_null`, `confidence`, plus `span`/`spans` on
   text answers and `guess`/range fields on typed ones. Unknown keys per type are rejected.
10. **Liquid (second extractor, deferred).** Same `{model, state, questions}` envelope as decisions at
    `https://api.liquid.ai/decisions/v1/systemone`; extraction is extra question types (`text`,
    `number`, `date`, `spans`, `box`, `boxes`, `choice` multiple); "not found" is a null value with a
    `found`-style flag, not `p_null`; 128 questions, 4.5 MB body. Different answer metadata, so the
    neutral layer normalises it rather than sharing a wire format.
11. **Clairic's field vocabulary, established against the live endpoint on 2026-12-07.** `boolean`,
    `number` (`decimals`), `list` (`items: "text"`) and `text` work as written. `enum` takes its
    options in a key called **`enum`** — `options`, `values`, `choices` and `criteria` are all
    rejected with HTTP 422 (`unknown options [...]`), and a bare `enum` fails with "enum values are
    required". A three-field extraction took 17.1 s and four passes, so the client timeout is 45 s.
12. **The decision credential already exists on this machine and is not a Cloudflare one.**
    `~/.hermes/config.yaml` has `plugins.entries.system-one.settings` = `provider: custom`,
    `base_url: https://ollama.com`, `model_name: clef:27b`, `usd_per_mtok: 0.042`; the key is
    `SYSTEM_ONE_API_KEY` in `~/.hermes/.env` (identical to `OLLAMA_API_KEY`, 57 chars — an Ollama
    Cloud key, not a Workers AI token). `ollama.com/library/clef` confirms clef 27B ("decision cloud
    27b") served at `/v1/systemone`; `ollama.com/library/clairic` is **404** and a library search
    finds no extraction model. `~/.hermes/.env` has no `CLOUDFLARE_API_TOKEN` and no
    `CLOUDFLARE_ACCOUNT_ID`, and there is no wrangler config on disk. So: **reuse that config
    verbatim for the decision block; the extraction block needs a new credential.**
13. **Both models read one rendered string, not the state object.** Clairic rejects an object state
    ("Type mismatch of '/state', 'string' not in 'object'", HTTP 422), and clef's gate is measurably
    worse on the same content as an object: `needs_tool` 0.20 for "write a python script…" sent as a
    dict against 0.96 as text. The gate wording was chosen by measurement on 2026-12-07 over eight
    prompts and four phrasings: "Does `request` ask for an action one of the criteria tools can
    perform? Yes for any read, write, run, fetch or store action. No for chat, opinions or
    explanations." scored 8/8 with the widest margins (0.01–0.03 chat, 0.96–0.98 actions); the original
    wording scored 7/8.
14. **A missing argument is asked about, never defaulted or invented.** Clairic leaving a required
    non-generative field unusable (an enum, a date, a number) produces a synthesised `clarify` call
    with the field's own options as choices — no model involved, no default substituted. A *generative*
    field is different: the LLM writes it in the creative window, because asking a user to dictate a
    shell command defeats the purpose. With no `clarify` tool offered, or `clarify_with: prose`, the
    turn renders and the LLM asks in words.
15. **Only the creative path changes request bytes, and only `tool_choice` plus a narrowed `tools`.**
    `tests/test_cache_invariants.py` asserts the render path is byte-identical, the extract path never
    calls `next_call`, and no path mutates `messages`. The tool narrowing is the single measured cost,
    taken because forcing a tool the provider's own list no longer contains is a 400 on some
    providers.
16. **A second extractor is an adapter, not a branch.** The planner depends on the clairic *answer
    shape*, so `vendor/liquid.py` rewrites Liquid's typed questions in and its answers out; nothing
    above it changes. Liquid's smaller type set is handled by refusing the call rather than
    mistyping it: a required `list`/`object` is reported by `liquid.unsupported()` and the tool opens
    the creative window. The Liquid envelope and price are unverified, so the price default is `0.0`
    — under-reporting is recoverable, an invented price is not.
# system-one-planner Implementation Plan

> **For Hermes:** implement task-by-task with `subagent-driven-development`; tick the checklist in
> `2026-12-07_130044-system-one-planner-checklist.md` only in the PR that lands each item.

**Goal:** a Hermes plugin, off by default, in which every tool decision — whether a tool is needed,
which tool, and what its arguments are — is made by System One models (Cloudflare `clef` decides,
`clairic` extracts), with the LLM retained only to author generated payloads and prose.

**Architecture:** one `llm_execution` middleware replaces the provider call for each loop iteration.
It asks `clef` two questions in one request (`needs_tool` noul + `tool` choice over the tools already
offered in the request). On "tool": if the chosen tool's arguments are extractable, `clairic` fills
them and the plugin returns a synthetic chat-completions assistant message carrying the tool call;
Hermes executes it and loops, so the decide → extract → act → decide cycle is Hermes' own loop. If
the tool needs generated content, the plugin spends its one `next_call` forcing that tool so the LLM
authors the payload. On "no tool": the plugin returns `next_call` untouched and the LLM renders
prose; a `tool_execution` gate refuses any tool call the planner did not authorise.

**Tech Stack:** Python 3.11 (no third-party deps), Hermes plugin API v1, Cloudflare Workers AI REST
(`/accounts/<id>/ai/run/@cf/cloudflare/{clef,clairic}`), pytest.

---

## Verified facts this plan depends on

Read these before writing code; each one changes a design choice.

1. **The seam.** `llm_execution` middleware can replace the provider call outright:
   `agent/turn_api_call.py:128-146` calls `run_llm_execution_middleware(api_kwargs, _perform_api_call, ...)`,
   implemented at `hermes_cli/middleware.py:136`. Payload keys: `request`, `original_request`,
   `next_call`, `session_id`, `task_id`, `turn_id`, `api_request_id`, `platform`, `model`, `provider`,
   `base_url`, `api_mode`, `api_call_count`, `middleware_trace`.
2. **`next_call` is single-use per frame.** A second call raises `RuntimeError` (`hermes_cli/middleware.py`,
   `_run_execution_chain`). The plugin gets exactly one provider call per frame — that is why the
   creative window spends it on a forced tool instead of first "thinking" then acting.
3. **Any response shape is accepted, then normalised.** `agent/turn_truncation.py`
   `normalize_response_for_agent` turns the returned dict into the assistant message. Gate the plugin
   on `api_mode == "chat_completions"` (literal used throughout `agent/`); on any other mode the
   plugin must be inert and call `next_call`.
4. **The cache trap.** `agent/tool_history_as_text.py:32` rewrites tool calls and tool results into
   assistant text whenever `tool_choice == "none"`. So gating with `tool_choice="none"` changes the
   prompt bytes and loses the cache. Keep `tools` and `tool_choice` byte-identical and refuse the
   call in `tool_execution` instead.
5. **Hermes optimises prefix stability.** `agent/prompt_cache_boundary.py:26-55` registers the stable
   prefix of each built message and the cache planner puts a breakpoint there. Anything that rewrites
   earlier messages defeats it: history must be append-only, and a tool result is truncated once, at
   append time, never retroactively.
6. **Plugin API.** `ctx.register_middleware(kind, cb)` (`hermes_cli/plugins_context.py:812`),
   `ctx.get_config(key, default)` (`:75`), `ctx.register_command(name, fn, ...)` (`:511`) for
   `/planner`, `ctx.register_cli_command(...)` (`:496`). Secrets via manifest `type: secret` and
   `agent.secret_scope.get_secret`, exactly as `~/.hermes/plugins/system-one/__init__.py` does it.
7. **Subagents.** A child gets a narrowed `toolsets` list chosen by the parent
   (`agent/subagents/__init__.py:9`, `background.py:807`), MCP toolsets inherited by default
   (`config.py:215-217`), and its own `max_iterations`. The planner applies to children too (decision
   D17); it can choose only among tools the child was given and cannot widen that set.
8. **Cloudflare clef (decision).** `POST /accounts/<id>/ai/run/@cf/cloudflare/clef`, body
   `{model, state, questions}`; 1–64 questions; types `noul`, `choice`, `score`; no extraction; state
   is truncated to fit. `clef-flash` is the cheap variant. No documented criteria cap.
9. **Cloudflare clairic (extraction).** Body `{model, state, fields, reference_date, images, documents}`;
   no upper field limit; 65,273 input tokens; 4 images, 4 PDFs, 16 MiB body; types `text, number,
   boolean, enum, object, list, date, time, datetime, duration, compute, estimate, source_only`;
   `$0.10/M` input, no output charge; **each text field is its own pass and the state is billed once
   per pass** (`usage.passes`). Measured live on 2026-12-07: two fields returned
   `usage.passes: 9`, so the cap check estimates `4 × fields + 1` passes as a ceiling. Answers carry `value`, `p_null`, `confidence`, plus `span`/`spans` on
   text answers and `guess`/range fields on typed ones. Unknown keys per type are rejected.
10. **Liquid (second extractor, deferred).** Same `{model, state, questions}` envelope as decisions at
    `https://api.liquid.ai/decisions/v1/systemone`; extraction is extra question types (`text`,
    `number`, `date`, `spans`, `box`, `boxes`, `choice` multiple); "not found" is a null value with a
    `found`-style flag, not `p_null`; 128 questions, 4.5 MB body. Different answer metadata, so the
    neutral layer normalises it rather than sharing a wire format.
11. **Clairic's field vocabulary, established against the live endpoint on 2026-12-07.** `boolean`,
    `number` (`decimals`), `list` (`items: "text"`) and `text` work as written. `enum` takes its
    options in a key called **`enum`** — `options`, `values`, `choices` and `criteria` are all
    rejected with HTTP 422 (`unknown options [...]`), and a bare `enum` fails with "enum values are
    required". A three-field extraction took 17.1 s and four passes, so the client timeout is 45 s.
12. **The decision credential already exists on this machine and is not a Cloudflare one.**
    `~/.hermes/config.yaml` has `plugins.entries.system-one.settings` = `provider: custom`,
    `base_url: https://ollama.com`, `model_name: clef:27b`, `usd_per_mtok: 0.042`; the key is
    `SYSTEM_ONE_API_KEY` in `~/.hermes/.env` (identical to `OLLAMA_API_KEY`, 57 chars — an Ollama
    Cloud key, not a Workers AI token). `ollama.com/library/clef` confirms clef 27B ("decision cloud
    27b") served at `/v1/systemone`; `ollama.com/library/clairic` is **404** and a library search
    finds no extraction model. `~/.hermes/.env` has no `CLOUDFLARE_API_TOKEN` and no
    `CLOUDFLARE_ACCOUNT_ID`, and there is no wrangler config on disk. So: **reuse that config
    verbatim for the decision block; the extraction block needs a new credential.**
13. **Both models read one rendered string, not the state object.** Clairic rejects an object state
    ("Type mismatch of '/state', 'string' not in 'object'", HTTP 422), and clef's gate is measurably
    worse on the same content as an object: `needs_tool` 0.20 for "write a python script…" sent as a
    dict against 0.96 as text. The gate wording was chosen by measurement on 2026-12-07 over eight
    prompts and four phrasings: "Does `request` ask for an action one of the criteria tools can
    perform? Yes for any read, write, run, fetch or store action. No for chat, opinions or
    explanations." scored 8/8 with the widest margins (0.01–0.03 chat, 0.96–0.98 actions); the original
    wording scored 7/8.
14. **A missing argument is asked about, never defaulted or invented.** Clairic leaving a required
    non-generative field unusable (an enum, a date, a number) produces a synthesised `clarify` call
    with the field's own options as choices — no model involved, no default substituted. A *generative*
    field is different: the LLM writes it in the creative window, because asking a user to dictate a
    shell command defeats the purpose. With no `clarify` tool offered, or `clarify_with: prose`, the
    turn renders and the LLM asks in words.
15. **Only the creative path changes request bytes, and only `tool_choice` plus a narrowed `tools`.**
    `tests/test_cache_invariants.py` asserts the render path is byte-identical, the extract path never
    calls `next_call`, and no path mutates `messages`. The tool narrowing is the single measured cost,
    taken because forcing a tool the provider's own list no longer contains is a 400 on some
    providers.
16. **A second extractor is an adapter, not a branch.** The planner depends on the clairic *answer
    shape*, so `vendor/liquid.py` rewrites Liquid's typed questions in and its answers out; nothing
    above it changes. Liquid's smaller type set is handled by refusing the call rather than
    mistyping it: a required `list`/`object` is reported by `liquid.unsupported()` and the tool opens
    the creative window. The Liquid envelope and price are unverified, so the price default is `0.0`
    — under-reporting is recoverable, an invented price is not.
17. **Verification needs a profile, not a `HERMES_HOME`.** One host gateway serves every profile, so a
    scratch home cannot start its own and `hermes chat` there dies before serving. The working proof is
    a disposable clone profile (`hermes profile create … --clone`, no messaging channels), where a real
    turn showed one planner decision in `/planner`, and disabling it removed both the command and the
    middleware. Same reasoning as the plugin docs' scratch-home advice, with the gateway constraint on
    top.
18. **Credentials live in Hermes' settings, not in a file the plugin invents.** The manifest declares
    them — `type: secret` with an `env:` name — so secrets land in the profile's `.env` and non-secrets
    in `plugins.entries.<id>.settings`, both editable with `hermes plugins config`. An earlier build
    read a JSON credentials file; that meant a second copy of a secret on disk and a path to remember,
    and it was removed rather than documented. The plugin now writes one thing outside its own code:
    the spend ledger under `~/.hermes/plugin-data/`.
19. **On/off is per conversation, and a subagent inherits it.** Two switches with two jobs:
    `plugins.enable` decides whether the plugin is loaded, `/planner on|off` decides whether one
    conversation uses it. Keying by session id is what the middleware and the command both see; a
    messaging thread's session id *is* the conversation until `/new`. Subagents get session ids of
    their own, so inheritance is explicit through `subagent_start` / `subagent_stop` rather than
    hoped for: a child copies an explicit choice and is forgotten when it ends. Everything is
    in-memory, so a restart or `/new` returns to the default instead of surprising anyone with a
    setting they cannot see.
    Measured once, in a clone profile: a child of an `off` conversation logged no vendor calls at all
    while a child of an `on` conversation logged four decisions and four extractions inside its own
    turn, so the inheritance is the mechanism and not the default wearing its coat.
20. **The extractor reads a small, recent string.** Clairic is priced per input token per pass, and
    `passes = 4n+1`, so handing it the whole rendered turn (up to 8,000 characters) made extraction
    the expensive half of the loop. It now reads the request, the last thing the assistant said and
    the last tool result — the three things a span can come from — capped by `extract_state_chars`.
    Clef still reads the fuller state, because deciding whether work remains needs the shape of the
    turn, not just its last line.

21. **One ordinary string never reaches the extractor.** A tool whose only required input is a plain
    string goes straight to the model with the tool chosen; `worth_extracting()` decides before the
    vendor call. A single-argument plan used to spend a clairic call (1.2 s typical, 16 s when the
    shared GPU is busy) to produce a value the model then wrote itself. Several arguments, or a
    required value that is not a string, still extract.

22. **Benchmarks time the turn, not the process.** `hermes -z` spends 6–8 s importing and opening a
    session before any work happens; measuring the subprocess charges that to whichever arm ran.
    `bench/run.py` records both `seconds` and `turn_seconds` (first message to last, from
    `state.db`), and the published table uses the turn.

23. **The planner never writes text.** A generative field is not taken from the extractor even when
    clairic quotes it: the prompt "save the links, then say done" produced `write_file` with
    `content="done"`, grounded in the request and wrong, and the planner wrote a 4-byte file three
    times while the model never ran. Text the user did not dictate is the model's. Grounding a
    generative value in the user's own words was tried first and is not enough — the words are
    there, the meaning is not.

24. **A plan the model must finish is not worth extracting.** If any required field is generative the
    call can never be synthesised, so filling the rest buys nothing and is discarded on the way to
    the creative window. Skipping the extractor there took the research task from $0.011 a run to
    $0.0003 and removed the last empty writes.

25. **A copied plugin file is not a deployed plugin — and `enable` is not enough either.** The
    gateway keeps the module it loaded at start. `plugins enable` reloads *commands and hooks* (the
    CLI says so: "active in the running gateway now: gateway_commands, hooks") and never replaces a
    middleware closure, so every edit to the loop appears inert no matter how often the files are
    replaced. Plugin **settings** are snapshotted at start too: a fresh CLI reads `min_confidence:
    0.15` back while the running gateway still gates at 0.50. Deploying middleware or config needs
    `hermes gateway restart` from a shell outside the gateway — the restart guard refuses to let a
    turn kill its own host. Six iterations of benchmark numbers were the 16:40 build because only
    the files were replaced; the "stale refusal string" that survived a grep of the whole tree was
    the old module still answering.

26. **The tool-choice floor is a setting, and it belongs far below the extraction floor.** It was a
    module constant at 0.5, which no configuration could reach — and a choice among twenty tools is
    calibrated nothing like a yes/no judgement: clef answers **0.20** for an obvious "what time is
    it" → `terminal`, so the constant silenced synthesis on *every* turn and the planner never once
    produced a call. `min_tool_confidence` (default 0.15) now governs the choice; `min_confidence`
    (0.50) still governs extraction, where a wrong fill is a wrong write.

27. **A call identical to the one that just ran is answered, not repeated.** Once synthesis worked,
    `date` ran six times in a row: clef keeps answering the question as first framed ("this needs a
    tool"), so the planner asked for the same command until the iteration limit — 6 tool runs,
    7 model turns, 14.7 s for "what time is it". Two fixes: the decision for any frame after the
    first carries one line of stage ("a tool has already run this turn; if the request is answered,
    choose no tool"), and a synthesised call whose tool and arguments match the previous one returns
    the result instead of running it again.

28. **Act only where the turn can end without the model.** With the choice floor fixed, synthesis
    started firing on the coding task — six planner-made calls — and the suite got *worse*: tokens
    +26%, model turns 10→13, `research-save` 4→6. A call spliced into work the model must think
    through makes it re-plan, and the re-plan costs more than the call saved.
    `synthesise_only_echoable` (default true) restricts acting to the tools whose output can *be* the
    answer; everything else hands back to the model, which is what stock does anyway. The planner's
    value is the turn it finishes, not the call it makes.

29. **A turn can cost zero model calls, and that is the point of the project.** Two things have to
    hold: the arguments must exist without the model (`tool_overrides.<tool>.args` gives a `FIXED`
    plan) and the *answer* must be the tool's own output (`echoable` after a planner-made call).
    Proven end to end in-process: frame 1 synthesises `terminal {"command": "date"}`, frame 2 echoes
    `2026-12-07 20:44:02 CST (+0800)`, the model is never called and the extractor is never called.
    Echo is restricted to planner-made calls on purpose: after a call the *model* made, a short
    success is a progress report mid-work, not the answer.


---

## Decision log (from the design session)

| # | Decision | Effect on this plan |
|---|---|---|
| D1 | Ship as a plugin, not a fork | no `agent/turn_*` edits; everything lands in a plugin repo |
| D2 | LLM stays in the loop for prose and generated payloads | renderer path + creative window exist; System One owns decisions only |
| D3 | Tool eligibility derived from the argument schema | `derive.py`; no allowlists anywhere |
| D4 | Clairic `fields` generated from the tool's JSON Schema, per-tool override allowed | `derive.py` + optional `extraction` dict in a tool's metadata |
| D5 | Vendor-neutral, Cloudflare first, Liquid second | `vendor/` package with one adapter per contract; only Cloudflare in v1 |
| D6 | One clef request per iteration carrying gate + choice | halve round-trips; choice ignored when the gate says no |
| D7 | Creative tool chosen by clef; LLM authors one payload | forced-tool `next_call`; payload validated, never invented |
| D8 | Purpose-built, bounded state; never the system prompt | `state.py`; truncation at append time |
| D9 | Two config blocks (`decision`, `extraction`), one ledger and one cap | `plugin.yaml` schema + `ledger.py` |
| D10 | Extraction normalised to `{value, null_probability, confidence, span}`; unsupported type demotes that argument to the LLM path | `extract.py` + eligibility result per tool |
| D11 | Plugin inert unless `api_mode == "chat_completions"` | first check in the middleware |
| D12 | Renderer keeps Hermes' full prefix; tool block constant; gate in `tool_execution` | no request rewriting on the render path |
| D13 | Append-only history; truncate once | `state.py` only reads; never mutates `request["messages"]` |
| D14 | Skills are choice options; standing conventions become criteria lines | criteria builder includes `skill_view` like any tool |
| D15 | Clarify: template for one missing scalar, renderer for several; never guess a destructive arg | `clarify.py` |
| D16 | 3036 refuses (fall through to the LLM planner), 3040 retries once then falls through | `vendor/cloudflare.py` error mapping |
| D17 | Planner applies to every turn, including subagents and cron | no turn-type gate |

**Refinement to D7 (record it in the README):** a failed creative command is re-decided by clef on the
next iteration, not silently retried with the same payload. Clef sees the failure in state; if it
picks the same tool again that *is* the retry, and `/planner` shows both decisions.

---

## Repository layout

```
system-one-planner/
├── plugin.yaml                 # manifest + config_schema
├── __init__.py                 # register(ctx)
├── system_one_planner/
│   ├── __init__.py
│   ├── planner.py              # on_llm_execution: the whole decision procedure
│   ├── state.py                # request messages -> bounded structured state
│   ├── derive.py               # JSON Schema -> criteria / fields / eligibility
│   ├── decide.py               # clef request + answer parsing
│   ├── extract.py              # clairic request + normalised answers
│   ├── clarify.py              # missing/uncertain -> question text
│   ├── respond.py              # synthetic chat.completions response
│   ├── gate.py                 # tool_execution refusal + per-turn authorisation
│   ├── ledger.py               # sqlite spend ledger + caps
│   ├── decisions.py            # ring buffer of the last 20 decisions for /planner
│   └── vendor/                 # inside the package: relative imports work under any loader
│       ├── __init__.py         # neutral protocol: decide() / extract()
│       ├── http.py             # one POST, no redirects
│       ├── systemone.py        # /v1/systemone (clef via Ollama Cloud) — v1
│       ├── cloudflare.py       # Workers AI REST (clairic) — v1
│       └── liquid.py           # Liquid extraction types — phase 8, not v1
├── tests/
│   ├── conftest.py
│   ├── fixtures/               # recorded clef/clairic bodies from the docs examples
│   ├── test_derive.py
│   ├── test_state.py
│   ├── test_respond.py
│   ├── test_gate.py
│   ├── test_ledger.py
│   ├── test_planner_paths.py
│   └── test_cache_invariants.py
├── README.md
├── LICENSE                     # MIT
└── pyproject.toml              # ruff + pytest config only; no runtime deps
```

---

## Phase 0 — Scaffold and prove the seam

### Task 0.1: Manifest that Hermes accepts

**Files:** Create `plugin.yaml`.

```yaml
name: system-one-planner
version: 0.1.0
manifest_version: 2
api_version: 1
description: >-
  Every tool decision — whether a tool is needed, which tool, and what its arguments are — is made
  by System One models. Cloudflare clef decides, clairic extracts arguments. The LLM is kept for
  generated payloads and prose only.
author: jmsunseri
license: MIT
requires_hermes: ">=0.23"
tags: [system-one, routing, decision-models, cloudflare]
provides_tools: []
provides_hooks:
  - post_tool_call
provides_middleware:
  - llm_execution
  - tool_execution
config_schema:
  decision_base_url: {type: str, default: "https://ollama.com", label: Decision endpoint}
  decision_model: {type: str, default: "clef:27b", label: Decision model}
  decision_usd_per_mtok: {type: float, default: 0.042, label: Decision price (USD/1M in)}
  decision_api_key: {type: secret, env: SYSTEM_ONE_API_KEY, label: Decision key (blank = SYSTEM_ONE_API_KEY)}
  extraction_account_id: {type: str, default: "", label: Cloudflare account ID (clairic)}
  extraction_api_token: {type: secret, env: CLOUDFLARE_API_TOKEN, label: Cloudflare Workers AI token}
  extraction_model: {type: str, default: clairic, label: Extraction model}
  extraction_usd_per_mtok: {type: float, default: 0.10, label: Extraction price (USD/1M in)}
  total_cap_usd: {type: float, default: 5.0, label: Total spend cap (USD)}
  daily_cap_usd: {type: float, default: 0.5, label: Daily spend cap (USD)}
  per_call_cap_usd: {type: float, default: 0.05, label: Per-call cap (USD)}
  max_iterations: {type: int, default: 6, label: Planner iterations per turn}
  state_max_results: {type: int, default: 6, label: Tool results in state}
  state_max_tool_chars: {type: int, default: 2000, label: Characters per tool result}
  p_null_threshold: {type: float, default: 0.15, label: Extraction null threshold}
  min_confidence: {type: float, default: 0.50, label: Extraction confidence floor}
  clarify_with: {type: str, default: auto, choices: [auto, template, renderer], label: Clarify with}
```

**Verify:** `hermes plugins validate ./plugin.yaml` (read-only) reports no errors; `hermes plugins list`
shows it after copying to `$HERMES_HOME/plugins/system-one-planner` and enabling in a scratch home.

### Task 0.2: Prove a middleware can own one turn

**Files:** Create `__init__.py`, `system_one_planner/__init__.py`, `system_one_planner/planner.py` (stub).

```python
def register(ctx):
    ctx.register_middleware("llm_execution", make_llm_execution(ctx))
    ctx.register_middleware("tool_execution", make_tool_execution(ctx))
    ctx.register_command("planner", make_planner_command(), description="Show the last decisions")


def make_llm_execution(ctx):
    def on_llm_execution(request, next_call, **kw):
        if kw.get("api_mode") != "chat_completions":
            return next_call(request)
        if not configured(ctx):
            return next_call(request)
        return next_call(request)  # stub: prove the seam, decide nothing yet
    return on_llm_execution
```

**Verify (the important one):** in an isolated home (`export HERMES_HOME=$HOME/.hermes/cache/scratch/s1p-home`),
enable the plugin, run `hermes chat --query 'Reply exactly ok'`, and confirm from the log that the
middleware fired with `api_mode="chat_completions"` and that the reply is still normal. This proves
plugin enable/disable + the seam before any Cloudflare code exists.

### Task 0.3: Synthetic response the loop accepts

**Files:** `system_one_planner/respond.py`, `tests/test_respond.py`.

```python
def assistant_response(*, model: str, content: str | None = None, tool_calls: list[dict] | None = None) -> dict:
    message = {"role": "assistant", "content": content or ""}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": f"chatcmpl-s1p-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message,
                     "finish_reason": "tool_calls" if tool_calls else "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }

def tool_call(name: str, args: dict) -> dict:
    return {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
```

**Verify:** `pytest tests/test_respond.py` — the test asserts
`normalize_response_for_agent(...)` (imported from `agent.turn_truncation`) returns the same tool name
and parsed arguments, and that `usage` totals are zero (the plugin must never fabricate tokens).

---

## Phase 1 — Vendor client and ledger

### Task 1.1: Decision client — clef over `/v1/systemone`

**Files:** Create `vendor/systemone.py`, `vendor/__init__.py`, `tests/test_systemone.py`.

This is the reusable half: `POST {decision_base_url}/v1/systemone` with
`{model, state, questions}`, bearer key from `decision_api_key` falling back to the `SYSTEM_ONE_API_KEY`
secret. Same path, body and `answers` shape the installed `system-one` plugin already speaks, so the
adapter is thin: build the body, post, return `answers`, map HTTP 401/429/5xx to
`AuthError`/`Throttled`/`Transient`, run every error string through `ctx.redact_text`, no redirects,
20 s timeout. Do **not** copy the plugin's capability tables — this fork has no per-model type gating
in v1 (one known model) and must not grow a hand-maintained table.

**Verify:** `pytest tests/test_systemone.py` — a mocked transport asserts the URL is exactly
`https://ollama.com/v1/systemone`, the body is `{model, state, questions}`, the bearer header carries
the key, and a 429 raises `Throttled` exactly once.

### Task 1.2: Extraction client — clairic over Workers AI

**Files:** `vendor/cloudflare.py`, `tests/test_cloudflare.py`.

Requirements, each with a test:
- URL `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/cloudflare/{model}`,
  `Authorization: Bearer <token>`, 20 s timeout, no redirects.
- `first_error(json)` reads `errors[0].message`; `internal_code(json)` reads `errors[0].code`
  (port from `~/dev/tiny-agent/src/pkjs/agent/cloudflare.js:29-62`).
- 3036 → `QuotaExhausted` (do not retry). 3040 / 429 / 5xx → one retry after `retry-after` or 2 s,
  then `Transient`.
- 400 with a mention of options/criteria → `TooManyOptions` (the unknown option cap; see Risk R1) —
  this mapping is kept even though it currently belongs to the decision path, because the same class
  of error appears if a field spec is malformed (`UnknownFieldKey`).
- Never log the token; run error strings through `ctx.redact_text`.

**Verify:** `pytest tests/test_cloudflare.py` — one test per mapped code, plus a test asserting a
token-shaped string in a provider message comes back redacted.

### Task 1.3: Spend ledger

**Files:** `system_one_planner/ledger.py`, `tests/test_ledger.py`.

- sqlite at `plugins.plugin_storage.plugin_data_dir("system-one-planner")/spend.sqlite`.
- `estimate(tokens, passes, usd_per_mtok)`; tokens = `ceil(chars / 3.5)` over the JSON body.
- `check(cost)` raises `CapExceeded` when total, daily or per-call caps would be crossed; called
  immediately before every request.
- `record(cost, usage)` after the answer, using real `usage.input_tokens × passes`.

**Verify:** `pytest tests/test_ledger.py` — a cap set to 0 blocks every call; a call that lands
exactly on the cap passes; the ledger survives a restart.

---

## Phase 2 — Derivation from the tool schemas

### Task 2.1: Criteria for the choice question

**Files:** `system_one_planner/derive.py`, `tests/test_derive.py`.

```python
def first_sentence(text: str) -> str:
    text = " ".join((text or "").split())
    head = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return head[:180]

def tool_criteria(tools: list[dict]) -> dict[str, str]:
    """{name: first sentence of its description} for every tool offered this turn."""
    out = {}
    for tool in tools:
        fn = (tool.get("function") or tool) if isinstance(tool, dict) else {}
        name = fn.get("name")
        if name:
            out[name] = first_sentence(fn.get("description") or name)
    return out
```

**Verify:** test with a 68-tool fixture that includes the deferred bridge; every offered tool appears
exactly once, names are unchanged, no description exceeds 180 chars.

### Task 2.2: Fields and eligibility per tool

**Files:** `derive.py` (extend), `tests/test_derive.py`.

Rules, one test each:
- `string` → `text`; `string` with `enum` → `enum` (pass `options`); `string` with `format: date|date-time`
  → `date` / `datetime`.
- `integer` → `number` with `decimals: 0`; `number` → `number`.
- `boolean` → `boolean`.
- `array` of `string` → `list` with `items: "text"`; array of anything else → ineligible.
- `object`, `oneOf`, `anyOf`, `$ref` → ineligible.
- A property whose name is in `GENERATIVE_ARGS = {"command", "code", "content", "body", "text_content"}`
  or whose description starts with `Generated` → generative slot, not extractable.
- Tool is `EXTRACTABLE` when every required property is extractable and no property is generative;
  `CREATIVE` when it has any generative slot; `LLM_ONLY` when it has an ineligible property.
- Per-tool override: if the tool definition carries `"extraction": {...}` use it verbatim for the
  field map (documented escape hatch, not a list).

**Verify:** `pytest tests/test_derive.py -v` — a table test over real Hermes tool schemas in
`tests/fixtures/tools.json`, asserting `terminal` and `write_file` are `CREATIVE`, `time`-like and
`web_search`-like tools are `EXTRACTABLE`, and a nested-object tool is `LLM_ONLY`.

---

## Phase 3 — State, decision, response

### Task 3.1: Bounded state

**Files:** `system_one_planner/state.py`, `tests/test_state.py`.

```python
def build_state(messages: list[dict], *, max_results: int, max_chars: int) -> dict:
    """Only what the decision needs: the request, this turn's tool results, the last assistant text.
    Never the system prompt, never memory, never the skill index. Never mutates `messages`."""
```

Shape: `{"request": str, "assistant_said": str|None, "tool_results": [{"tool": str, "result": str}],
"iteration": int}`. Walk backwards from the last message to the last `role == "user"`; collect `role ==
"tool"` results and `tool_calls` names after it; truncate each result to `max_chars` with a `…[cut]`
marker; keep the newest `max_results`.

**Verify:** `pytest tests/test_state.py` — a 200-message history yields a state under 12 KB; the input
list is byte-identical afterwards (`json.dumps` before/after).

### Task 3.2: One clef request per iteration

**Files:** `system_one_planner/decide.py`, `tests/test_decide.py`.

```python
QUESTIONS = {
    "needs_tool": {"type": "noul", "instructions":
        "Does answering `request` require calling one of the tools in `tools`? "
        "Answer no for conversation, opinions, explanations of what was just returned, and any "
        "request that can be answered from `tool_results` alone."},
    "tool": {"type": "choice", "instructions":
        "Which single tool should run next? Pick the tool that makes progress on `request`; "
        "ignore tools that are only tangentially related.",
        "criteria": {...}},  # filled from tool_criteria()
}
```

`decide(state, tools, client) -> Decision(kind="tool"|"render"|"fallback", tool, confidence, raw)`.
Rules: `needs_tool < 0.5` → render; `tool.confidence < 0.5` → fallback (record it, hand the turn to
the LLM planner); chosen name not in the offered set → fallback.

**Verify:** `pytest tests/test_decide.py` — fixture answers for each branch; no branch raises.

### Task 3.3: The planner middleware

**Files:** `system_one_planner/planner.py`.

Order of checks, each with a test in `test_planner_paths.py`:
1. `api_mode != "chat_completions"` → `next_call(request)`.
2. Missing account id/token → `next_call`.
3. `request["tools"]` empty → `next_call`.
4. iteration count for `(session_id, turn_id)` over `max_iterations` → `next_call`.
5. `decide` says render → `next_call` (bytes untouched) and mark the turn as "render only".
6. `decide` says tool and `eligible == EXTRACTABLE` → `extract` → all required fields confident →
   `assistant_response(tool_calls=[tool_call(name, args)])`; record authorisation in `gate.py`.
7. `decide` says tool and `eligible == CREATIVE` → `next_call(request_with_forced_tool_choice)`; the
   returned message is passed through unchanged after a required-fields check.
8. Any vendor exception → `next_call` (fail-open), log the reason, never a wrong tool.

**Verify:** `pytest tests/test_planner_paths.py` — eight cases, each asserting either a synthesised
response or that `next_call` was called exactly once with a request whose `json.dumps` equals the input.

---

## Phase 4 — Extraction and clarification

### Task 4.1: Clairic call and normalisation

**Files:** `system_one_planner/extract.py`, `tests/test_extract.py`.

- Body: `{"model": extraction_model, "state": state, "fields": fields, "reference_date": today_iso}`.
- Pass count for the ledger: `max(1, number of text fields)` — Clairic runs one pass per text field
  and bills the state each pass; check the cap against that estimate before sending.
- Normalise each answer to `Answer(value, null_probability, confidence, span, raw)`:
  `null_probability = p_null` (Clairic) or `0.0 if value is not None else 1.0` (Liquid, later);
  `confidence` from `confidence` or `1 - p_null`.
- `is_usable(answer)`: `value is not None` and `null_probability <= p_null_threshold` and
  `confidence >= min_confidence`; a field may raise its own floor via the override.

**Verify:** `pytest tests/test_extract.py` — the docs' invoice fixture maps to the documented values
(`INV-2291`, date `2026-10-02`, total 1080), `po_number` is `None` and unusable, and the ledger
estimate for that body is `state_tokens × 3 passes`.

### Task 4.2: Clarification

**Files:** `system_one_planner/clarify.py`, `tests/test_clarify.py`.

- One unusable required field → template: the field's `question` if the override provides one, else
  `"What should I use for <field>?"` plus what was understood.
- Two or more → renderer: `next_call` with the missing fields appended as an instruction; the reply
  becomes the turn's answer, no tool runs.
- Never substitute a default for an unusable field.

**Verify:** one and three missing fields produce a template and a renderer call respectively; the
destructive-arg test asserts no tool call is synthesised.

---

## Phase 5 — Gate and creative window

### Task 5.1: Refuse unauthorised tool calls

**Files:** `system_one_planner/gate.py`, `tests/test_gate.py`.

- `authorise(session_id, turn_id, tool_name)` called whenever the plugin synthesises a call or forces
  one; `is_authorised(...)`, consumed once.
- `tool_execution` middleware: unauthorised call → return a short string result
  (`"The planner did not choose a tool. Answer in prose from the results you have."`) and count the
  refusal. A second unauthorised call in the same turn passes through and is logged as
  `gate.bypassed` — a safety valve, not a silent failure.

**Verify:** `pytest tests/test_gate.py` — refused once, allowed on the second attempt, authorisation
never leaks across turns.

### Task 5.2: Force the creative tool without changing bytes

**Files:** `planner.py` (extend), `tests/test_creative.py`.

```python
forced = {**request, "tool_choice": {"type": "function", "function": {"name": chosen}}}
```
`tools` and `messages` untouched; on a provider error mentioning `tool_choice`, retry once with
`tools=[that tool]` and record `creative.forced_tools_narrowed` so the cache cost is visible.

**Verify:** `test_creative.py` asserts `json.dumps({k: v for k, v in forced.items() if k != "tool_choice"})
== json.dumps({k: v for k, v in request.items() if k != "tool_choice"})`.

---

## Phase 6 — Explainability

### Task 6.1: Decision ring buffer and `/planner`

**Files:** `system_one_planner/decisions.py`, `planner.py` (extend).

- Keep the last 20 per session: timestamp, `needs_tool` probability, chosen tool + confidence,
  eligibility class, field answers with `p_null`, path taken (`extract` / `creative` / `render` /
  `fallback`), cost.
- `/planner` prints them newest-first, plus spend against each cap. This is the receipt a user pastes
  into an issue when a decision is wrong.

**Verify:** in the scratch home, three turns, then `/planner` lists three entries with the fields above.

---

## Phase 7 — Integration proof

### Task 7.1: End-to-end against the real API, gated by env

**Files:** `tests/test_integration.py` (skipped unless `CLOUDFLARE_API_TOKEN` and `S1P_ACCOUNT_ID` are set).

Cases: "what time is it there" → one clef call picks a clock tool, one clairic call or none, a tool
result, then render; "write a shell command that lists large files" → clef picks `terminal`, creative
window, command authored, refused by approval in a test harness; "hello" → render, no tool.

**Verify:** `pytest tests/test_integration.py -v -k real` passes and `/planner` shows one decision per
iteration with real probabilities.

### Task 7.2: Cache invariants

**Files:** `tests/test_cache_invariants.py`.

Three assertions: the render path calls `next_call` with a request byte-identical to its input; the
extract path never calls `next_call`; no code path mutates `request["messages"]` (deep-copy compare
after each middleware call).

---

## Config surface

| Key | Default | Meaning |
|---|---|---|
| `decision_base_url` | `https://ollama.com` | matches the existing `system-one` entry on this machine |
| `decision_model` | `clef:27b` | Cloudflare clef 27B via Ollama Cloud |
| `decision_usd_per_mtok` | `0.042` | decision price, mirrors the existing setting |
| `decision_api_key` | secret | blank falls back to `SYSTEM_ONE_API_KEY` |
| `tool_overrides` (`dict`) | `{}` | derivation exceptions keyed by tool name; a `type: dict` setting, not a file |
| `extraction_account_id` | `""` | Workers AI account (clairic only) |
| `extraction_api_token` | secret | sent only to `api.cloudflare.com` |
| `extraction_model` | `clairic` | extraction class model |
| `extraction_usd_per_mtok` | `0.10` | extraction price, billed per pass |
| `extraction_vendor` | `clairic` | `clairic` or `liquid`; unknown falls back to clairic |
| `liquid_base_url` | `https://api.liquid.ai` | Liquid's System One endpoint |
| `liquid_model` | `""` | no default: the vendor stays unusable until named |
| `liquid_api_key` | secret | `LIQUID_API_KEY` |
| `liquid_usd_per_mtok` | `0.0` | unverified price, so the ledger under-reports |
| `total_cap_usd` / `daily_cap_usd` / `per_call_cap_usd` | 5.0 / 0.5 / 0.05 | one ledger for both blocks |
| `max_iterations` | 6 | planner iterations per turn before forcing render |
| `state_max_results` / `state_max_tool_chars` | 6 / 2000 | state budget |
| `p_null_threshold` / `min_confidence` | 0.15 / 0.50 | extraction usability |
| `clarify_with` | `auto` | template vs renderer |

---

## Risks and what each one costs

- **R1 — Unknown choice-option cap on `clef`.** 68 tools in one `criteria` map may be rejected; other
  models cap at 26. Mitigation: the client maps the 400 to `TooManyOptions` and the plugin falls
  through to the LLM planner, so the failure is visible, never a wrong tool. A follow-up may add a
  grouped pre-pass, but only after a live request proves the cap exists.
- **R2 — Forced `tool_choice` portability.** OpenAI-shaped forced tool choice is not identical
  everywhere. Mitigation: narrow `tools` fallback, plus the plugin is inert outside
  `chat_completions`.
- **R3 — Subagent scope (D17).** A child under clef is a scoped executor; open-ended exploration is
  weaker. `/planner` output for children is the evidence to revisit this.
- **R4 — Cache alternation in creative turns.** Forcing a tool keeps the bytes but the *turn* has three
  different request shapes (decide is not an LLM call, creative, render). The system block still
  caches; only the tail re-prefills. Accepted cost of D2/D7.
- **R5 — Clairic per-field passes.** A ten-text-field tool is ten passes of the same state. The pass
  estimate is in the cap check, so it refuses rather than surprises.
- **R6 — No eval gate (D16/D14 answer).** Rollout relies on `/planner` receipts and user reports. A
  wrong-but-confident router produces a plausible wrong turn; the receipt is the only defence.

- **R7 — The decision model is Ollama Cloud's copy of clef, not Cloudflare's.** Availability, rate
  limits and price come from Ollama (`ollama.com/library/clef`, $0.042/M as configured), so a 429
  there is a different failure than Workers AI's 3036/3040 and must not be mapped as if it were. If
  Ollama Cloud drops or re-tags the model, the decision block fails open to the LLM planner until the
  setting is repointed — including at the Workers AI copy of clef, since the vendor seam already
  exists.

## What this does not buy

- Not a fork: no changes to `agent/` and nothing to rebase.
- Not vendor-complete: Cloudflare Workers AI ships for extraction only; the Liquid adapter is a
  separate PR (Phase 8, named successor: `vendor/liquid.py`).
- Not an eval harness: no golden set, no pass bar.
- Not skill-aware beyond the choice question: skills are options, not instructions merged into state.

## Open decisions

None. D1–D17 are settled; the four mechanics I reserved for the plan are fixed above (config keys,
state budget, `/planner` format, Cloudflare account as a setting).
 One host gateway serves every profile, so a
    scratch home cannot start its own and `hermes chat` there dies before serving. The working proof is
    a disposable clone profile (`hermes profile create … --clone`, no messaging channels), where a real
    turn showed one planner decision in `/planner`, and disabling it removed both the command and the
    middleware. Same reasoning as the plugin docs' scratch-home advice, with the gateway constraint on
    top.


---

## Decision log (from the design session)

| # | Decision | Effect on this plan |
|---|---|---|
| D1 | Ship as a plugin, not a fork | no `agent/turn_*` edits; everything lands in a plugin repo |
| D2 | LLM stays in the loop for prose and generated payloads | renderer path + creative window exist; System One owns decisions only |
| D3 | Tool eligibility derived from the argument schema | `derive.py`; no allowlists anywhere |
| D4 | Clairic `fields` generated from the tool's JSON Schema, per-tool override allowed | `derive.py` + optional `extraction` dict in a tool's metadata |
| D5 | Vendor-neutral, Cloudflare first, Liquid second | `vendor/` package with one adapter per contract; only Cloudflare in v1 |
| D6 | One clef request per iteration carrying gate + choice | halve round-trips; choice ignored when the gate says no |
| D7 | Creative tool chosen by clef; LLM authors one payload | forced-tool `next_call`; payload validated, never invented |
| D8 | Purpose-built, bounded state; never the system prompt | `state.py`; truncation at append time |
| D9 | Two config blocks (`decision`, `extraction`), one ledger and one cap | `plugin.yaml` schema + `ledger.py` |
| D10 | Extraction normalised to `{value, null_probability, confidence, span}`; unsupported type demotes that argument to the LLM path | `extract.py` + eligibility result per tool |
| D11 | Plugin inert unless `api_mode == "chat_completions"` | first check in the middleware |
| D12 | Renderer keeps Hermes' full prefix; tool block constant; gate in `tool_execution` | no request rewriting on the render path |
| D13 | Append-only history; truncate once | `state.py` only reads; never mutates `request["messages"]` |
| D14 | Skills are choice options; standing conventions become criteria lines | criteria builder includes `skill_view` like any tool |
| D15 | Clarify: template for one missing scalar, renderer for several; never guess a destructive arg | `clarify.py` |
| D16 | 3036 refuses (fall through to the LLM planner), 3040 retries once then falls through | `vendor/cloudflare.py` error mapping |
| D17 | Planner applies to every turn, including subagents and cron | no turn-type gate |

**Refinement to D7 (record it in the README):** a failed creative command is re-decided by clef on the
next iteration, not silently retried with the same payload. Clef sees the failure in state; if it
picks the same tool again that *is* the retry, and `/planner` shows both decisions.

---

## Repository layout

```
system-one-planner/
├── plugin.yaml                 # manifest + config_schema
├── __init__.py                 # register(ctx)
├── system_one_planner/
│   ├── __init__.py
│   ├── planner.py              # on_llm_execution: the whole decision procedure
│   ├── state.py                # request messages -> bounded structured state
│   ├── derive.py               # JSON Schema -> criteria / fields / eligibility
│   ├── decide.py               # clef request + answer parsing
│   ├── extract.py              # clairic request + normalised answers
│   ├── clarify.py              # missing/uncertain -> question text
│   ├── respond.py              # synthetic chat.completions response
│   ├── gate.py                 # tool_execution refusal + per-turn authorisation
│   ├── ledger.py               # sqlite spend ledger + caps
│   ├── decisions.py            # ring buffer of the last 20 decisions for /planner
│   └── vendor/                 # inside the package: relative imports work under any loader
│       ├── __init__.py         # neutral protocol: decide() / extract()
│       ├── http.py             # one POST, no redirects
│       ├── systemone.py        # /v1/systemone (clef via Ollama Cloud) — v1
│       ├── cloudflare.py       # Workers AI REST (clairic) — v1
│       └── liquid.py           # Liquid extraction types — phase 8, not v1
├── tests/
│   ├── conftest.py
│   ├── fixtures/               # recorded clef/clairic bodies from the docs examples
│   ├── test_derive.py
│   ├── test_state.py
│   ├── test_respond.py
│   ├── test_gate.py
│   ├── test_ledger.py
│   ├── test_planner_paths.py
│   └── test_cache_invariants.py
├── README.md
├── LICENSE                     # MIT
└── pyproject.toml              # ruff + pytest config only; no runtime deps
```

---

## Phase 0 — Scaffold and prove the seam

### Task 0.1: Manifest that Hermes accepts

**Files:** Create `plugin.yaml`.

```yaml
name: system-one-planner
version: 0.1.0
manifest_version: 2
api_version: 1
description: >-
  Every tool decision — whether a tool is needed, which tool, and what its arguments are — is made
  by System One models. Cloudflare clef decides, clairic extracts arguments. The LLM is kept for
  generated payloads and prose only.
author: jmsunseri
license: MIT
requires_hermes: ">=0.23"
tags: [system-one, routing, decision-models, cloudflare]
provides_tools: []
provides_hooks:
  - post_tool_call
provides_middleware:
  - llm_execution
  - tool_execution
config_schema:
  decision_base_url: {type: str, default: "https://ollama.com", label: Decision endpoint}
  decision_model: {type: str, default: "clef:27b", label: Decision model}
  decision_usd_per_mtok: {type: float, default: 0.042, label: Decision price (USD/1M in)}
  decision_api_key: {type: secret, env: SYSTEM_ONE_API_KEY, label: Decision key (blank = SYSTEM_ONE_API_KEY)}
  extraction_account_id: {type: str, default: "", label: Cloudflare account ID (clairic)}
  extraction_api_token: {type: secret, env: CLOUDFLARE_API_TOKEN, label: Cloudflare Workers AI token}
  extraction_model: {type: str, default: clairic, label: Extraction model}
  extraction_usd_per_mtok: {type: float, default: 0.10, label: Extraction price (USD/1M in)}
  total_cap_usd: {type: float, default: 5.0, label: Total spend cap (USD)}
  daily_cap_usd: {type: float, default: 0.5, label: Daily spend cap (USD)}
  per_call_cap_usd: {type: float, default: 0.05, label: Per-call cap (USD)}
  max_iterations: {type: int, default: 6, label: Planner iterations per turn}
  state_max_results: {type: int, default: 6, label: Tool results in state}
  state_max_tool_chars: {type: int, default: 2000, label: Characters per tool result}
  p_null_threshold: {type: float, default: 0.15, label: Extraction null threshold}
  min_confidence: {type: float, default: 0.50, label: Extraction confidence floor}
  clarify_with: {type: str, default: auto, choices: [auto, template, renderer], label: Clarify with}
```

**Verify:** `hermes plugins validate ./plugin.yaml` (read-only) reports no errors; `hermes plugins list`
shows it after copying to `$HERMES_HOME/plugins/system-one-planner` and enabling in a scratch home.

### Task 0.2: Prove a middleware can own one turn

**Files:** Create `__init__.py`, `system_one_planner/__init__.py`, `system_one_planner/planner.py` (stub).

```python
def register(ctx):
    ctx.register_middleware("llm_execution", make_llm_execution(ctx))
    ctx.register_middleware("tool_execution", make_tool_execution(ctx))
    ctx.register_command("planner", make_planner_command(), description="Show the last decisions")


def make_llm_execution(ctx):
    def on_llm_execution(request, next_call, **kw):
        if kw.get("api_mode") != "chat_completions":
            return next_call(request)
        if not configured(ctx):
            return next_call(request)
        return next_call(request)  # stub: prove the seam, decide nothing yet
    return on_llm_execution
```

**Verify (the important one):** in an isolated home (`export HERMES_HOME=$HOME/.hermes/cache/scratch/s1p-home`),
enable the plugin, run `hermes chat --query 'Reply exactly ok'`, and confirm from the log that the
middleware fired with `api_mode="chat_completions"` and that the reply is still normal. This proves
plugin enable/disable + the seam before any Cloudflare code exists.

### Task 0.3: Synthetic response the loop accepts

**Files:** `system_one_planner/respond.py`, `tests/test_respond.py`.

```python
def assistant_response(*, model: str, content: str | None = None, tool_calls: list[dict] | None = None) -> dict:
    message = {"role": "assistant", "content": content or ""}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": f"chatcmpl-s1p-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message,
                     "finish_reason": "tool_calls" if tool_calls else "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }

def tool_call(name: str, args: dict) -> dict:
    return {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
```

**Verify:** `pytest tests/test_respond.py` — the test asserts
`normalize_response_for_agent(...)` (imported from `agent.turn_truncation`) returns the same tool name
and parsed arguments, and that `usage` totals are zero (the plugin must never fabricate tokens).

---

## Phase 1 — Vendor client and ledger

### Task 1.1: Decision client — clef over `/v1/systemone`

**Files:** Create `vendor/systemone.py`, `vendor/__init__.py`, `tests/test_systemone.py`.

This is the reusable half: `POST {decision_base_url}/v1/systemone` with
`{model, state, questions}`, bearer key from `decision_api_key` falling back to the `SYSTEM_ONE_API_KEY`
secret. Same path, body and `answers` shape the installed `system-one` plugin already speaks, so the
adapter is thin: build the body, post, return `answers`, map HTTP 401/429/5xx to
`AuthError`/`Throttled`/`Transient`, run every error string through `ctx.redact_text`, no redirects,
20 s timeout. Do **not** copy the plugin's capability tables — this fork has no per-model type gating
in v1 (one known model) and must not grow a hand-maintained table.

**Verify:** `pytest tests/test_systemone.py` — a mocked transport asserts the URL is exactly
`https://ollama.com/v1/systemone`, the body is `{model, state, questions}`, the bearer header carries
the key, and a 429 raises `Throttled` exactly once.

### Task 1.2: Extraction client — clairic over Workers AI

**Files:** `vendor/cloudflare.py`, `tests/test_cloudflare.py`.

Requirements, each with a test:
- URL `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/cloudflare/{model}`,
  `Authorization: Bearer <token>`, 20 s timeout, no redirects.
- `first_error(json)` reads `errors[0].message`; `internal_code(json)` reads `errors[0].code`
  (port from `~/dev/tiny-agent/src/pkjs/agent/cloudflare.js:29-62`).
- 3036 → `QuotaExhausted` (do not retry). 3040 / 429 / 5xx → one retry after `retry-after` or 2 s,
  then `Transient`.
- 400 with a mention of options/criteria → `TooManyOptions` (the unknown option cap; see Risk R1) —
  this mapping is kept even though it currently belongs to the decision path, because the same class
  of error appears if a field spec is malformed (`UnknownFieldKey`).
- Never log the token; run error strings through `ctx.redact_text`.

**Verify:** `pytest tests/test_cloudflare.py` — one test per mapped code, plus a test asserting a
token-shaped string in a provider message comes back redacted.

### Task 1.3: Spend ledger

**Files:** `system_one_planner/ledger.py`, `tests/test_ledger.py`.

- sqlite at `plugins.plugin_storage.plugin_data_dir("system-one-planner")/spend.sqlite`.
- `estimate(tokens, passes, usd_per_mtok)`; tokens = `ceil(chars / 3.5)` over the JSON body.
- `check(cost)` raises `CapExceeded` when total, daily or per-call caps would be crossed; called
  immediately before every request.
- `record(cost, usage)` after the answer, using real `usage.input_tokens × passes`.

**Verify:** `pytest tests/test_ledger.py` — a cap set to 0 blocks every call; a call that lands
exactly on the cap passes; the ledger survives a restart.

---

## Phase 2 — Derivation from the tool schemas

### Task 2.1: Criteria for the choice question

**Files:** `system_one_planner/derive.py`, `tests/test_derive.py`.

```python
def first_sentence(text: str) -> str:
    text = " ".join((text or "").split())
    head = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return head[:180]

def tool_criteria(tools: list[dict]) -> dict[str, str]:
    """{name: first sentence of its description} for every tool offered this turn."""
    out = {}
    for tool in tools:
        fn = (tool.get("function") or tool) if isinstance(tool, dict) else {}
        name = fn.get("name")
        if name:
            out[name] = first_sentence(fn.get("description") or name)
    return out
```

**Verify:** test with a 68-tool fixture that includes the deferred bridge; every offered tool appears
exactly once, names are unchanged, no description exceeds 180 chars.

### Task 2.2: Fields and eligibility per tool

**Files:** `derive.py` (extend), `tests/test_derive.py`.

Rules, one test each:
- `string` → `text`; `string` with `enum` → `enum` (pass `options`); `string` with `format: date|date-time`
  → `date` / `datetime`.
- `integer` → `number` with `decimals: 0`; `number` → `number`.
- `boolean` → `boolean`.
- `array` of `string` → `list` with `items: "text"`; array of anything else → ineligible.
- `object`, `oneOf`, `anyOf`, `$ref` → ineligible.
- A property whose name is in `GENERATIVE_ARGS = {"command", "code", "content", "body", "text_content"}`
  or whose description starts with `Generated` → generative slot, not extractable.
- Tool is `EXTRACTABLE` when every required property is extractable and no property is generative;
  `CREATIVE` when it has any generative slot; `LLM_ONLY` when it has an ineligible property.
- Per-tool override: if the tool definition carries `"extraction": {...}` use it verbatim for the
  field map (documented escape hatch, not a list).

**Verify:** `pytest tests/test_derive.py -v` — a table test over real Hermes tool schemas in
`tests/fixtures/tools.json`, asserting `terminal` and `write_file` are `CREATIVE`, `time`-like and
`web_search`-like tools are `EXTRACTABLE`, and a nested-object tool is `LLM_ONLY`.

---

## Phase 3 — State, decision, response

### Task 3.1: Bounded state

**Files:** `system_one_planner/state.py`, `tests/test_state.py`.

```python
def build_state(messages: list[dict], *, max_results: int, max_chars: int) -> dict:
    """Only what the decision needs: the request, this turn's tool results, the last assistant text.
    Never the system prompt, never memory, never the skill index. Never mutates `messages`."""
```

Shape: `{"request": str, "assistant_said": str|None, "tool_results": [{"tool": str, "result": str}],
"iteration": int}`. Walk backwards from the last message to the last `role == "user"`; collect `role ==
"tool"` results and `tool_calls` names after it; truncate each result to `max_chars` with a `…[cut]`
marker; keep the newest `max_results`.

**Verify:** `pytest tests/test_state.py` — a 200-message history yields a state under 12 KB; the input
list is byte-identical afterwards (`json.dumps` before/after).

### Task 3.2: One clef request per iteration

**Files:** `system_one_planner/decide.py`, `tests/test_decide.py`.

```python
QUESTIONS = {
    "needs_tool": {"type": "noul", "instructions":
        "Does answering `request` require calling one of the tools in `tools`? "
        "Answer no for conversation, opinions, explanations of what was just returned, and any "
        "request that can be answered from `tool_results` alone."},
    "tool": {"type": "choice", "instructions":
        "Which single tool should run next? Pick the tool that makes progress on `request`; "
        "ignore tools that are only tangentially related.",
        "criteria": {...}},  # filled from tool_criteria()
}
```

`decide(state, tools, client) -> Decision(kind="tool"|"render"|"fallback", tool, confidence, raw)`.
Rules: `needs_tool < 0.5` → render; `tool.confidence < 0.5` → fallback (record it, hand the turn to
the LLM planner); chosen name not in the offered set → fallback.

**Verify:** `pytest tests/test_decide.py` — fixture answers for each branch; no branch raises.

### Task 3.3: The planner middleware

**Files:** `system_one_planner/planner.py`.

Order of checks, each with a test in `test_planner_paths.py`:
1. `api_mode != "chat_completions"` → `next_call(request)`.
2. Missing account id/token → `next_call`.
3. `request["tools"]` empty → `next_call`.
4. iteration count for `(session_id, turn_id)` over `max_iterations` → `next_call`.
5. `decide` says render → `next_call` (bytes untouched) and mark the turn as "render only".
6. `decide` says tool and `eligible == EXTRACTABLE` → `extract` → all required fields confident →
   `assistant_response(tool_calls=[tool_call(name, args)])`; record authorisation in `gate.py`.
7. `decide` says tool and `eligible == CREATIVE` → `next_call(request_with_forced_tool_choice)`; the
   returned message is passed through unchanged after a required-fields check.
8. Any vendor exception → `next_call` (fail-open), log the reason, never a wrong tool.

**Verify:** `pytest tests/test_planner_paths.py` — eight cases, each asserting either a synthesised
response or that `next_call` was called exactly once with a request whose `json.dumps` equals the input.

---

## Phase 4 — Extraction and clarification

### Task 4.1: Clairic call and normalisation

**Files:** `system_one_planner/extract.py`, `tests/test_extract.py`.

- Body: `{"model": extraction_model, "state": state, "fields": fields, "reference_date": today_iso}`.
- Pass count for the ledger: `max(1, number of text fields)` — Clairic runs one pass per text field
  and bills the state each pass; check the cap against that estimate before sending.
- Normalise each answer to `Answer(value, null_probability, confidence, span, raw)`:
  `null_probability = p_null` (Clairic) or `0.0 if value is not None else 1.0` (Liquid, later);
  `confidence` from `confidence` or `1 - p_null`.
- `is_usable(answer)`: `value is not None` and `null_probability <= p_null_threshold` and
  `confidence >= min_confidence`; a field may raise its own floor via the override.

**Verify:** `pytest tests/test_extract.py` — the docs' invoice fixture maps to the documented values
(`INV-2291`, date `2026-10-02`, total 1080), `po_number` is `None` and unusable, and the ledger
estimate for that body is `state_tokens × 3 passes`.

### Task 4.2: Clarification

**Files:** `system_one_planner/clarify.py`, `tests/test_clarify.py`.

- One unusable required field → template: the field's `question` if the override provides one, else
  `"What should I use for <field>?"` plus what was understood.
- Two or more → renderer: `next_call` with the missing fields appended as an instruction; the reply
  becomes the turn's answer, no tool runs.
- Never substitute a default for an unusable field.

**Verify:** one and three missing fields produce a template and a renderer call respectively; the
destructive-arg test asserts no tool call is synthesised.

---

## Phase 5 — Gate and creative window

### Task 5.1: Refuse unauthorised tool calls

**Files:** `system_one_planner/gate.py`, `tests/test_gate.py`.

- `authorise(session_id, turn_id, tool_name)` called whenever the plugin synthesises a call or forces
  one; `is_authorised(...)`, consumed once.
- `tool_execution` middleware: unauthorised call → return a short string result
  (`"The planner did not choose a tool. Answer in prose from the results you have."`) and count the
  refusal. A second unauthorised call in the same turn passes through and is logged as
  `gate.bypassed` — a safety valve, not a silent failure.

**Verify:** `pytest tests/test_gate.py` — refused once, allowed on the second attempt, authorisation
never leaks across turns.

### Task 5.2: Force the creative tool without changing bytes

**Files:** `planner.py` (extend), `tests/test_creative.py`.

```python
forced = {**request, "tool_choice": {"type": "function", "function": {"name": chosen}}}
```
`tools` and `messages` untouched; on a provider error mentioning `tool_choice`, retry once with
`tools=[that tool]` and record `creative.forced_tools_narrowed` so the cache cost is visible.

**Verify:** `test_creative.py` asserts `json.dumps({k: v for k, v in forced.items() if k != "tool_choice"})
== json.dumps({k: v for k, v in request.items() if k != "tool_choice"})`.

---

## Phase 6 — Explainability

### Task 6.1: Decision ring buffer and `/planner`

**Files:** `system_one_planner/decisions.py`, `planner.py` (extend).

- Keep the last 20 per session: timestamp, `needs_tool` probability, chosen tool + confidence,
  eligibility class, field answers with `p_null`, path taken (`extract` / `creative` / `render` /
  `fallback`), cost.
- `/planner` prints them newest-first, plus spend against each cap. This is the receipt a user pastes
  into an issue when a decision is wrong.

**Verify:** in the scratch home, three turns, then `/planner` lists three entries with the fields above.

---

## Phase 7 — Integration proof

### Task 7.1: End-to-end against the real API, gated by env

**Files:** `tests/test_integration.py` (skipped unless `CLOUDFLARE_API_TOKEN` and `S1P_ACCOUNT_ID` are set).

Cases: "what time is it there" → one clef call picks a clock tool, one clairic call or none, a tool
result, then render; "write a shell command that lists large files" → clef picks `terminal`, creative
window, command authored, refused by approval in a test harness; "hello" → render, no tool.

**Verify:** `pytest tests/test_integration.py -v -k real` passes and `/planner` shows one decision per
iteration with real probabilities.

### Task 7.2: Cache invariants

**Files:** `tests/test_cache_invariants.py`.

Three assertions: the render path calls `next_call` with a request byte-identical to its input; the
extract path never calls `next_call`; no code path mutates `request["messages"]` (deep-copy compare
after each middleware call).

---

## Config surface

| Key | Default | Meaning |
|---|---|---|
| `decision_base_url` | `https://ollama.com` | matches the existing `system-one` entry on this machine |
| `decision_model` | `clef:27b` | Cloudflare clef 27B via Ollama Cloud |
| `decision_usd_per_mtok` | `0.042` | decision price, mirrors the existing setting |
| `decision_api_key` | secret | blank falls back to `SYSTEM_ONE_API_KEY` |
| `tool_overrides` (`dict`) | `{}` | derivation exceptions keyed by tool name; a `type: dict` setting, not a file |
| `extraction_account_id` | `""` | Workers AI account (clairic only) |
| `extraction_api_token` | secret | sent only to `api.cloudflare.com` |
| `extraction_model` | `clairic` | extraction class model |
| `extraction_usd_per_mtok` | `0.10` | extraction price, billed per pass |
| `extraction_vendor` | `clairic` | `clairic` or `liquid`; unknown falls back to clairic |
| `liquid_base_url` | `https://api.liquid.ai` | Liquid's System One endpoint |
| `liquid_model` | `""` | no default: the vendor stays unusable until named |
| `liquid_api_key` | secret | `LIQUID_API_KEY` |
| `liquid_usd_per_mtok` | `0.0` | unverified price, so the ledger under-reports |
| `total_cap_usd` / `daily_cap_usd` / `per_call_cap_usd` | 5.0 / 0.5 / 0.05 | one ledger for both blocks |
| `max_iterations` | 6 | planner iterations per turn before forcing render |
| `state_max_results` / `state_max_tool_chars` | 6 / 2000 | state budget |
| `p_null_threshold` / `min_confidence` | 0.15 / 0.50 | extraction usability |
| `clarify_with` | `auto` | template vs renderer |

---

## Risks and what each one costs

- **R1 — Unknown choice-option cap on `clef`.** 68 tools in one `criteria` map may be rejected; other
  models cap at 26. Mitigation: the client maps the 400 to `TooManyOptions` and the plugin falls
  through to the LLM planner, so the failure is visible, never a wrong tool. A follow-up may add a
  grouped pre-pass, but only after a live request proves the cap exists.
- **R2 — Forced `tool_choice` portability.** OpenAI-shaped forced tool choice is not identical
  everywhere. Mitigation: narrow `tools` fallback, plus the plugin is inert outside
  `chat_completions`.
- **R3 — Subagent scope (D17).** A child under clef is a scoped executor; open-ended exploration is
  weaker. `/planner` output for children is the evidence to revisit this.
- **R4 — Cache alternation in creative turns.** Forcing a tool keeps the bytes but the *turn* has three
  different request shapes (decide is not an LLM call, creative, render). The system block still
  caches; only the tail re-prefills. Accepted cost of D2/D7.
- **R5 — Clairic per-field passes.** A ten-text-field tool is ten passes of the same state. The pass
  estimate is in the cap check, so it refuses rather than surprises.
- **R6 — No eval gate (D16/D14 answer).** Rollout relies on `/planner` receipts and user reports. A
  wrong-but-confident router produces a plausible wrong turn; the receipt is the only defence.

- **R7 — The decision model is Ollama Cloud's copy of clef, not Cloudflare's.** Availability, rate
  limits and price come from Ollama (`ollama.com/library/clef`, $0.042/M as configured), so a 429
  there is a different failure than Workers AI's 3036/3040 and must not be mapped as if it were. If
  Ollama Cloud drops or re-tags the model, the decision block fails open to the LLM planner until the
  setting is repointed — including at the Workers AI copy of clef, since the vendor seam already
  exists.

## What this does not buy

- Not a fork: no changes to `agent/` and nothing to rebase.
- Not vendor-complete: Cloudflare Workers AI ships for extraction only; the Liquid adapter is a
  separate PR (Phase 8, named successor: `vendor/liquid.py`).
- Not an eval harness: no golden set, no pass bar.
- Not skill-aware beyond the choice question: skills are options, not instructions merged into state.

## Open decisions

None. D1–D17 are settled; the four mechanics I reserved for the plan are fixed above (config keys,
state budget, `/planner` format, Cloudflare account as a setting).

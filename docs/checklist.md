# system-one-planner — build checklist

Companion to `2026-12-07_130044-system-one-planner.md`. Work through it in order; tick a box only in
the PR that lands the work, never ahead of it.

Status: `[ ]` not started · `[~]` in progress · `[x]` done and verified · `[!]` blocked

## Phase 0 — Scaffold and prove the seam

- [x] **W0.1** `plugin.yaml` with the config schema from the plan — verify: `hermes plugins validate` passes all 15 checks.
- [x] **W0.2** `register(ctx)` wiring the middleware and the `/planner` command — verify: `hermes plugins enable system-one-planner` succeeds in a scratch `HERMES_HOME` and `plugins list` shows it.
- [x] **W0.3** the middleware runs inside a real agent turn — verify: in a disposable clone profile, `hermes -p s1ptest chat -q "Reply exactly ok" --oneshot` replied `ok` with 0 tool calls, and `/planner` on the resumed session showed `#0 render needs_tool 0.01 $0.000051` — one live clef call inside Hermes' own loop. A scratch `HERMES_HOME` cannot do this: one host gateway serves every profile, so the proof needs a profile, not a home.
- [x] **W0.4** `respond.assistant_response()` / `tool_call()` — verify: `pytest tests/test_respond.py` passes and the response is normalized by Hermes' own `ChatCompletionsTransport`.
- [x] **W0.5** disabling leaves no residue — verify: after `hermes -p s1ptest plugins disable system-one-planner`, a fresh turn replied `ok` identically and `/planner` became "Unknown command", so the command and the middleware both unloaded. The disposable profile was deleted afterwards; the default profile was never touched.

*Phase exit:* a plugin that can be turned on and off, fires per iteration, and can emit a tool call
that Hermes executes.

## Phase 1 — Vendor client and ledger

- [x] **W1.1** `vendor/systemone.py` posting to `{decision_base_url}/v1/systemone` with the `SYSTEM_ONE_API_KEY` fallback — verify: mocked transport asserts URL, body shape and bearer header; one 429 raises `Throttled`.
- [x] **W1.2** `vendor/cloudflare.py` Workers AI POST with bearer auth, 20 s timeout, no redirects — verify: mocked tests pass including `result` unwrapping, and a live call returned 200 in 1.73 s with `usage.passes: 9`.
- [x] **W1.6** credentials come from the manifest's declared settings and secrets, never a file — verify: `test_settings.py` proves setting > environment, that `read_credentials` and `credentials_file` no longer exist, and `settings.load` reports both blocks usable from `~/.hermes/.env` through Hermes' own `get_env_value`.
- [x] **W1.3** error mapping 3036 → `QuotaExhausted`, 3040/429/5xx → one retry → `Transient`, malformed-field 400 → `UnknownFieldKey` — verify: one test per mapped code.
- [x] **W1.4** token redaction on every error string — verify: `test_redaction.py` replaces a named secret, a token-shaped run and both shipped credentials, leaves ordinary paths alone, and proves the two vendor bodies that echo a remote response are redacted before they are raised.
- [x] **W1.5** sqlite ledger with total/daily/per-call caps and `passes_for()` — verify: `pytest tests/test_ledger.py` covers cap=0 blocked, exact-cap allowed, cap persistence; `passes_for` is table-tested.

*Phase exit:* clef answers decisions through the existing Ollama credential, clairic answers fields
through Workers AI, and both are priced, capped and refused without touching the planner.

## Phase 2 — Derivation

- [x] **W2.1** `tool_criteria()` from the request's `tools` — verify: first sentence, 180-char cap, name fallback, dedupe, all tested.
- [x] **W2.2** JSON Schema → Clairic fields (string/enum/date/number/boolean/list) — verify: table test per type, and the live endpoint confirmed `boolean`, `number`, `list` and `enum` (key `enum`, not `options`).
- [x] **W2.3** eligibility classes `EXTRACT` / `PROBE` / `OPAQUE` — verify: 25 / 28 / 7 over the 60 real built-ins in `tests/test_derive_live.py`; `terminal`, `write_file`, `execute_code`, `browser_exec` are PROBE; `memory`, `todo_list`, `skill_manage`, `delegate_task` are OPAQUE.
- [x] **W2.4** per-tool override wins over derivation and is a `type: dict` setting — verify: `generative` forces PROBE, `fields` replaces the derived spec, and a non-mapping value is ignored rather than trusted.
- [x] **W2.5** optional arguments never demote a tool, and a tool whose only payload is optional-and-structured is OPAQUE — verify: `time(timezone)` is EXTRACT, `todo_list(todos)` is OPAQUE, a no-argument tool is EXTRACT with no fields.

*Phase exit:* any Hermes tool can be classified and turned into a question set with no hand-written list.

## Phase 3 — State, decision, response

- [x] **W3.1** `build_state()` bounded to `state_max_results` / `state_max_tool_chars` — verify: 200-message history yields a bounded state and `messages` is byte-identical afterwards.
- [x] **W3.2** one clef request carrying `needs_tool` + `tool` — verify: `pytest tests/test_decide.py` covers render / tool / low-confidence fallback / unknown-name fallback / empty body.
- [x] **W3.3** planner gate order from the plan — verify: `pytest tests/test_planner_paths.py` covers inert modes, no tools, no key, broken settings, gate no, low confidence, invented tool, vendor failure, iteration cap.
- [x] **W3.4** extractable path synthesises a tool call — verify: zero `next_call` calls, tool name and arguments asserted.
- [x] **W3.5** any vendor exception falls through to `next_call` — verify: a `Throttled` decide and a failing extract both produce a normal reply.
- [x] **W3.6** live round-trip with both real models — verify: "what time is it in Taipei?" produced `time {"zone": "Taipei"}` with **zero** LLM calls; the script and memory prompts opened the creative window; "thanks" rendered; receipt showed four decisions and $0.0003 total.

*Phase exit:* "what time is it there" resolves through clef + clairic with no LLM deciding anything.

## Phase 4 — Extraction and clarification

- [x] **W4.1** Clairic body builder with `reference_date` and pass-aware cost — verify: `test_cloudflare.py` covers the body, the `passes_for` ceiling and live-measured usage; the live invoice fixture returned `INV-2291` and 1080 with `p_null` under 1e-6.
- [x] **W4.2** answer normalisation to `{value, null_probability, confidence, span}` — verify: `test_extract.py` covers present, null, span and confidence-floor answers.
- [x] **W4.3** an unusable non-generative field becomes a `clarify` question — verify: `test_clarify.py` synthesises `clarify {questions:[{question, choices}]}` with the enum options, never a default.
- [x] **W4.4** without the `clarify` tool, or with `clarify_with: prose`, the turn renders instead — verify: exactly one `next_call` and no tool call.
- [x] **W4.5** a missing generative argument goes to the creative window, never to the user — verify: `test_a_missing_generative_argument_goes_to_the_creative_window_not_the_user`.

*Phase exit:* a missing argument produces a question, never a guessed value.

## Phase 5 — Gate and creative window

- [x] **W5.1** per-turn claim plus a one-per-frame refusal budget — verify: `pytest tests/test_gate.py` refuses an unchosen tool, allows the second attempt with `gate bypassed` logged, and refuses again on the next planner frame.
- [x] **W5.2** the creative window forces the chosen tool and narrows `tools` to it — verify: `test_planner_paths.py` asserts `tool_choice` is the chosen function, `tools` has one entry, and `messages` is untouched (the narrowing is the R2 fallback, documented in `docs/design.md`).
- [x] **W5.3** an unclaimed turn is never gated — verify: a fall-through frame leaves the gate empty and tool calls run untouched.
- [x] **W5.4** a `Gate` is falsy when empty because of `__len__` — verify: every call site tests `is not None`, and the regression is covered by the live gate run above.

*Phase exit:* the LLM can write a command but cannot choose which tool runs.

## Phase 6 — Explainability

- [x] **W6.1** decision ring buffer, last 20 per session — verify: `test_decisions.py` keeps the newest three of five.
- [x] **W6.2** `/planner` renders decisions plus spend against caps — verify: `test_decisions.py` asserts tool + confidence, `needs_tool`, class, `fields=zone(7.3e-08)`, path and cost; the live receipt below shows four real decisions.

*Phase exit:* a wrong turn can be explained from the session without a debugger.

## Phase 7 — Integration and invariants

- [x] **W7.1** end-to-end suite gated on `S1P_LIVE=1`, using the plugin's own settings loader so credential precedence is exercised — verify: `S1P_LIVE=1 pytest tests/test_integration.py -v` → three cases (clock, creative command, greeting) pass live in 6 s.
- [x] **W7.2** cache invariants — verify: `pytest tests/test_cache_invariants.py` proves render is byte-identical, extract never calls `next_call`, only the creative path changes bytes (`tool_choice` plus the documented `tools` narrowing), and no path mutates `messages`.

*Phase exit:* live turns work and the cache claims are tested rather than asserted.

## Phase 8 — Deferred successor (not v1)

- [x] **W8.1** `vendor/liquid.py` for Liquid's `/decisions/v1/systemone` extractor — verify: `pytest tests/test_liquid.py` maps `text`/`number`/`date` questions out and answers back into the clairic shape, so `extract.normalise` needs no change.
- [x] **W8.2** switching the vendor is one setting, and a refusal rather than a mistype when Liquid cannot fill a type — verify: `test_switching_the_setting_produces_a_liquid_request` drives the planner's own dispatch, and `test_the_planner_hands_unsupported_arguments_to_the_llm` asserts a required `list` opens the creative window with `liquid cannot fill tags` in the receipt.
- [x] **W8.3** no invented facts about an unverified vendor — verify: `liquid_model` defaults to `""` (unusable, falls through), `liquid_usd_per_mtok` defaults to `0.0` (under-reports), and both are stated in the README.

## Phase 9 — One conversation's switch

- [x] **W9.1** `/planner on`, `/planner off`, `/planner status`, and no argument still printing the
  receipt — verify: `tests/test_modes.py` drives the handler and asserts the state it left behind, so
  a reply that says "off" while the store says "on" fails.
- [x] **W9.2** the choice is per conversation and the off path costs nothing — verify: `test_off_never_calls_a_decision_model` fails the fake decision callable if it runs, and
  `test_off_hands_the_request_down_untouched` compares the request bytes `next_call` received.
- [x] **W9.3** subagents inherit the choice and are forgotten when they end — verify: unit tests cover copy, forget and silence, and a live clone-profile delegation proved both halves against the spend ledger: with the parent `off`, a child turn (15:30:30–15:30:33) wrote **zero** rows while its neighbours sat at 15:29:58 and 15:31:04; with the parent `on`, a child turn (15:31:05–15:31:18, run synchronously while the parent was blocked) wrote eight rows inside its own window — four `decide` plus four `extract`. A child's session id is a timestamp id (`20261207_153105_b0b1f4`), not the parent's `local-…`, so the hook pairing is doing real work rather than matching by accident.
  copies an explicit parent choice, `subagent_stop` removes the child, and a parent that never chose
  leaves the child on the default rather than inventing an entry.

## Phase 10 — Measured against stock Hermes

- [x] **W10.1** an A/B harness that anyone can re-run — verify: `bench/run.py` drives one task in one
  arm from a clone-profile pair and asserts the outcome itself (pytest exit code, links in the saved
  file, the count in the answer) instead of leaving it to be judged later.
- [x] **W10.2** numbers published with their protocol and their caveats — verify: `docs/benchmarks.md`
  carries the table, the "2 runs, 1 model, 1 machine" limits, and the admission that the model's own
  price is not configured, so tokens are the honest substitute.
- [x] **W10.3** the benchmark found a real defect and the defect is fixed — verify: three pre-fix
  planner runs of the coding task produced no artifact; the receipt showed `render … low confidence
  0.16–0.39`; the claim happened before the confidence check, so every model tool call was refused.
  The gate now releases on every fallthrough (`test_a_low_confidence_tool_choice_leaves_the_model_free`,
  `test_a_tool_the_planner_was_not_offered_leaves_the_model_free`,
  `test_a_vendor_failure_mid_plan_releases_the_claim`), and the same task passes 2/2.

- [x] **W10.4** the obvious cases, measured rather than hoped for — verify: `simple-time`,
  `simple-issues`, `simple-lines` and `simple-todos` in `bench/tasks.json`, two runs an arm; all four
  are slower with the planner (15.9 s vs 12.4 s, 27.8 s vs 20.3 s, 15.0 s vs 12.4 s, 26.3 s vs 23.1 s)
  and none saves a model call, because a single argument still needs the model to write it.
- [x] **W10.5** the extractor reads a bounded, recent string — verify: `extract_state()` in
  `state.py` keeps the request, the last reply and the last tool result within `extract_state_chars`
  (default 2,000); four tests in `tests/test_extract_state.py` pin it, and the coding task's planner
  spend fell from a $0.017 median to $0.0077 with the wall clock from 53–75 s to 47–52 s.

- [x] **W10.6** the harness times the turn, not the process — verify: `turn_span()` in
  `bench/run.py` reads the session's first and last message timestamps from `state.db`; the table's
  median turn time is 4.4 s where the process wall clock was 11–12 s, and both numbers are recorded
  (`seconds`, `turn_seconds`).
- [x] **W10.7** one ordinary string never reaches the extractor — verify: `worth_extracting()` in
  `derive.py`, three tests in `tests/test_derive.py` and one in `tests/test_extract_state.py`; the
  simple cases fell from $0.00084 and $0.0011 of planner spend to $0.0001 each.

## Definition of done

A user can `hermes plugins install jmsunseri/system-one-planner`, point the decision block at a
`/v1/systemone` endpoint and the extraction block at a Cloudflare account, enable it, and every tool
decision in their turns — top-level, subagent and cron — is made by clef + clairic; the LLM authors
payloads and prose; `/planner` explains each decision; disabling the plugin restores stock Hermes
with no residue.

## Blockers

- Repo `jmsunseri/system-one-planner` exists (verified empty on 2026-12-07) — no further blocker for W0.
- Extraction credential: a Cloudflare account ID and Workers AI token must exist before W1.2 and
  W7.1. The decision credential already exists (`SYSTEM_ONE_API_KEY`, verified same value as
  `OLLAMA_API_KEY`).

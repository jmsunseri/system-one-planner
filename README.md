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

The extraction half reads, in order: the plugin setting, the environment (`CLOUDFLARE_ACCOUNT_ID`,
`CLOUDFLARE_API_TOKEN`), then a credentials file — default
`~/.config/system-one-planner/credentials.json`, mode 0600:

```json
{"cloudflareAccountId": "...", "cloudflareToken": "..."}
```

That is the same shape the tiny-agent app uses, so one file can serve both. A missing or malformed
file is ignored, never an error. The decision key is never read from this file: it comes from the
setting or `SYSTEM_ONE_API_KEY`.

## Costs

Two prices, one ledger, one set of caps. Decision: $0.042/1M input tokens. Extraction: $0.10/1M input,
billed per pass — clairic answers each text field in its own pass and bills the state once per pass,
so the cap check estimates `state_tokens × text_fields` before sending.

## Limits worth knowing

- Extraction types `object`, `oneOf`, nested arrays and free-form payloads are not extractable. Every
  tool lands in one of three classes, derived from its schema: `EXTRACT` (25 of 60 built-ins — every
  required argument is an enum, number, boolean, list or date), `PROBE` (28 — a required plain string,
  so Clairic is asked and its grounding decides, demoting to the LLM when the value must be
  composed), `OPAQUE` (7 — structured payloads such as `memory.operations`, written by the LLM).
- The renderer keeps Hermes' full system prompt and tools; it is stopped from choosing a tool by a
  `tool_execution` gate, not by rewriting the request (rewriting would bust the prompt cache).
- Design record, decision log and build checklist: [`docs/design.md`](docs/design.md).

## Status

Phases 0–3: plugin scaffold, clef and clairic clients, spend ledger, derivation, and the decision
loop. Live on 2026-12-07: a time request resolved through clef + clairic with **zero LLM calls**; a
script request and a memory request opened the creative window instead of inventing their payloads;
a greeting rendered. Next: the `tool_execution` gate (Phase 5), clarification (Phase 4), and the
`/planner` receipt polish.

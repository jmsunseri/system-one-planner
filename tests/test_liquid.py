"""Liquid's extractor adapter: clairic field specs out, Liquid questions out, clairic answers back.

There is no live fixture for this vendor yet, so these tests pin the *adapter* (the mapping and the
error handling) rather than a recorded response.
"""

from __future__ import annotations

import json

import pytest

from system_one_planner.errors import AuthError, PlannerError, Throttled
from system_one_planner.settings import from_mapping
from system_one_planner.vendor import liquid

FIELDS = {
    "zone": {"type": "enum", "enum": ["Taipei", "UTC"], "instructions": "Which zone?"},
    "count": {"type": "number", "decimals": 0, "instructions": "How many?"},
    "when": {"type": "date", "instructions": "Which day?"},
    "note": {"type": "text", "instructions": "What note?"},
    "tags": {"type": "list", "instructions": "Which tags?"},
}


class Recorder:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, body, headers, timeout_s):
        self.calls.append((url, json.loads(body), dict(headers)))
        status, payload = self.responses.pop(0)
        return status, {}, json.dumps(payload).encode() if not isinstance(payload, bytes) else payload


def extract(recorder, **overrides):
    kwargs = {"base_url": "https://api.liquid.ai", "api_key": "k", "model": "liquid-extract",
              "state": "Request: what time is it in Taipei?", "fields": FIELDS, "post": recorder}
    kwargs.update(overrides)
    return liquid.extract(**kwargs)


def test_an_enum_becomes_a_choice_with_its_options():
    assert liquid.question("zone", FIELDS["zone"]) == {
        "type": "choice", "instructions": "Which zone?", "criteria": {"Taipei": "Taipei", "UTC": "UTC"}}


def test_a_number_keeps_its_decimals_and_a_date_keeps_its_type():
    assert liquid.question("count", FIELDS["count"])["type"] == "number"
    assert liquid.question("count", FIELDS["count"])["decimals"] == 0
    assert liquid.question("when", FIELDS["when"])["type"] == "date"


def test_lists_are_reported_unsupported_rather_than_sent_as_text():
    assert liquid.unsupported(FIELDS) == ("tags",)


def test_the_request_goes_to_liquids_systemone_path_with_a_bearer_key():
    recorder = Recorder([(200, {"answers": {"zone": {"type": "choice", "choice": "Taipei",
                                                      "confidence": 0.97}}})])
    out = extract(recorder)
    url, body, headers = recorder.calls[0]
    assert url == "https://api.liquid.ai/decisions/v1/systemone"
    assert headers["Authorization"] == "Bearer k"
    assert body["model"] == "liquid-extract"
    assert body["questions"]["zone"]["criteria"] == {"Taipei": "Taipei", "UTC": "UTC"}
    assert out["answers"]["zone"]["value"] == "Taipei"


def test_answers_are_rewritten_into_the_clairic_shape():
    recorder = Recorder([(200, {"answers": {
        "zone": {"type": "choice", "choice": "Taipei", "confidence": 0.97},
        "count": {"type": "number", "value": 3, "confidence": 0.9, "noul": 0.02},
    }, "usage": {"input_tokens": 120}})])
    out = extract(recorder)
    assert out["answers"]["zone"] == {"type": "choice", "value": "Taipei", "p_null": 0.0,
                                      "confidence": 0.97}
    assert out["answers"]["count"]["p_null"] == 0.02
    assert out["usage"] == {"input_tokens": 120}

    from system_one_planner.extract import normalise

    answers = normalise(out)
    assert answers["zone"].value == "Taipei"
    assert answers["zone"].null_probability == 0.0


def test_a_null_answer_keeps_its_null_probability():
    recorder = Recorder([(200, {"answers": {"zoneo": {"type": "choice", "value": None,
                                                      "confidence": 0.4}}})])
    out = extract(recorder, fields={"zoneo": FIELDS["zone"]})
    assert out["answers"]["zoneo"]["value"] is None
    assert out["answers"]["zoneo"]["p_null"] == 1.0


def test_a_rejected_key_is_an_auth_error():
    with pytest.raises(AuthError):
        extract(Recorder([(401, {"error": "bad key"})]))


def test_a_throttled_vendor_is_retried_once_then_reported():
    recorder = Recorder([(429, {"error": "slow down"}), (429, {"error": "slow down"})])
    with pytest.raises(Throttled):
        extract(recorder)
    assert len(recorder.calls) == 2


def test_a_missing_model_never_reaches_the_network():
    recorder = Recorder([])
    with pytest.raises(AuthError):
        extract(recorder, model="")
    assert recorder.calls == []


def test_a_response_without_answers_is_a_planner_error():
    with pytest.raises(PlannerError):
        extract(Recorder([(200, {"ok": True})]))


def _cfg(**overrides):
    base = {"extraction_vendor": "liquid", "liquid_model": "liquid-extract", "liquid_api_key": "lk",
            "liquid_base_url": "https://api.liquid.ai",
            # These fixtures exercise the extraction paths; the echo-only acting rule is tested elsewhere.
            "synthesise_only_echoable": False}
    base.update(overrides)
    return from_mapping(base, lambda name: "sk" if name == "SYSTEM_ONE_API_KEY" else "")


def test_the_setting_switch_selects_liquid_and_keeps_it_unusable_without_a_model():
    cfg = _cfg()
    assert cfg.extraction.vendor == "liquid"
    assert cfg.extraction.usable
    assert not _cfg(liquid_model="").extraction.usable


def test_an_unknown_vendor_falls_back_to_clairic():
    cfg = from_mapping({"extraction_vendor": "lquid"}, lambda name: "")
    assert cfg.extraction.vendor == "clairic"


def test_clairic_stays_the_default():
    assert from_mapping({}, lambda name: "").extraction.vendor == "clairic"


def test_switching_the_setting_produces_a_liquid_request():
    """W8.2: the documented one-line change, proven through the planner's own dispatch."""
    from system_one_planner import planner as planner_mod

    seen = {}

    def fake_liquid(**kwargs):
        seen.update(kwargs)
        return {"answers": {"zone": {"value": "Taipei", "p_null": 0.0, "confidence": 0.99}}}

    def fail_cloudflare(**kwargs):
        raise AssertionError("clairic must not be called when the vendor is liquid")

    original_liquid, original_cloudflare = planner_mod.liquid.extract, planner_mod.cloudflare.extract
    planner_mod.liquid.extract, planner_mod.cloudflare.extract = fake_liquid, fail_cloudflare
    try:
        out = planner_mod._default_extract(
            "Request: time in Taipei", {"zone": {"type": "text"}}, _cfg(), "2026-12-07"
        )
    finally:
        planner_mod.liquid.extract, planner_mod.cloudflare.extract = original_liquid, original_cloudflare
    assert seen["model"] == "liquid-extract"
    assert seen["base_url"] == "https://api.liquid.ai"
    assert out["answers"]["zone"]["value"] == "Taipei"


def test_the_planner_hands_unsupported_arguments_to_the_llm():
    from system_one_planner.decisions import DecisionLog
    from system_one_planner.derive import EXTRACT, plan_tool
    from system_one_planner.planner import Planner

    tool = {"type": "function", "function": {
        "name": "tag_files", "description": "Tag the files.",
        "parameters": {"type": "object",
                       "properties": {"tags": {"type": "array", "items": {"type": "string"}}},
                       "required": ["tags"]}}}
    assert plan_tool(tool).kind == EXTRACT  # clairic can fill a scalar list, Liquid cannot
    log = DecisionLog()
    planner = Planner(
        load_settings=lambda: _cfg(),
        decisions=log,
        decide_fn=lambda s, c, x: {"answers": {"needs_tool": {"noul": 0.9},
                                               "tool": {"choice": "tag_files", "confidence": 0.9}}},
    )
    request = {"model": "m", "messages": [{"role": "user", "content": "tag these files urgent"}],
               "tools": [tool]}
    seen = []
    result = planner.on_llm_execution(request, lambda req: seen.append(req) or "llm",
                                      api_mode="chat_completions", session_id="s", turn_id="t")
    assert result == "llm"
    assert "tool_choice" not in seen[0]
    assert "liquid cannot fill tags" in log.recent("s")[0].note

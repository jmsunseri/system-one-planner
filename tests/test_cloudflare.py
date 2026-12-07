"""clairic: unwrap ``result``, map 3036/3040/429/400, retry exactly once, price the passes."""

from __future__ import annotations

import json

import pytest

from system_one_planner.errors import AuthError, PlannerError, QuotaExhausted, Throttled, UnknownFieldKey
from system_one_planner.vendor import cloudflare

OK = {
    "result": {
        "answers": {
            "invoice_number": {"type": "text", "p_null": 3.8e-10, "span": [8, 16],
                               "guess": "INV-2291", "confidence": 1, "value": "INV-2291"},
            "po_number": {"type": "text", "p_null": 1, "span": [8, 16], "guess": "INV-2291",
                          "confidence": 0.9995, "value": None},
        },
        "usage": {"state_tokens": 61, "schema_tokens": 472, "input_tokens": 655, "passes": 3},
    },
    "success": True,
    "errors": [],
}

THREE_SIX = {"result": None, "success": False,
             "errors": [{"code": 3036, "message": "daily free allocation exceeded"}]}
FOUR_ZERO = {"result": None, "success": False,
             "errors": [{"code": 3040, "message": "no GPU available"}]}
BAD_FIELD = {"result": None, "success": False,
             "errors": [{"code": 1000, "message": "unknown field option: required"}]}


class Recorder:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, body, headers, timeout_s):
        self.calls.append((url, json.loads(body), dict(headers)))
        status, payload, headers_out = self.responses.pop(0)
        return status, headers_out, json.dumps(payload).encode() if not isinstance(payload, bytes) else payload


def extract(recorder, **overrides):
    kwargs = dict(
        account_id="acct-1",
        api_token="cf-token",
        model="clairic",
        state="Invoice INV-2291 from Northwind Supply",
        fields={"invoice_number": {"type": "text"}, "po_number": {"type": "text"}},
        reference_date="2026-12-07",
        post=recorder,
        sleep=lambda _s: None,
    )
    kwargs.update(overrides)
    return cloudflare.extract(**kwargs)


def test_url_body_unwrap_and_reference_date():
    recorder = Recorder([(200, OK, {})])
    result = extract(recorder)

    url, body, headers = recorder.calls[0]
    assert url == "https://api.cloudflare.com/client/v4/accounts/acct-1/ai/run/@cf/cloudflare/clairic"
    assert body["model"] == "clairic"
    assert body["fields"]["invoice_number"] == {"type": "text"}
    assert body["reference_date"] == "2026-12-07"
    assert headers["Authorization"] == "Bearer cf-token"
    assert result["answers"]["invoice_number"]["value"] == "INV-2291"
    assert result["answers"]["po_number"]["value"] is None
    assert result["usage"]["passes"] == 3


def test_3036_is_quota_and_never_retried():
    recorder = Recorder([(429, THREE_SIX, {})])
    with pytest.raises(QuotaExhausted):
        extract(recorder)
    assert len(recorder.calls) == 1


def test_3040_retries_once_then_succeeds():
    recorder = Recorder([(500, FOUR_ZERO, {"retry-after": "1"}), (200, OK, {})])
    result = extract(recorder)
    assert len(recorder.calls) == 2
    assert result["answers"]["invoice_number"]["value"] == "INV-2291"


def test_3040_twice_falls_through():
    recorder = Recorder([(500, FOUR_ZERO, {}), (500, FOUR_ZERO, {})])
    with pytest.raises(Throttled):
        extract(recorder)
    assert len(recorder.calls) == 2


def test_bad_field_key_is_terminal():
    recorder = Recorder([(400, BAD_FIELD, {})])
    with pytest.raises(UnknownFieldKey):
        extract(recorder)
    assert len(recorder.calls) == 1


def test_401_is_terminal():
    recorder = Recorder([(401, {"errors": [{"code": 10000, "message": "bad token"}]}, {})])
    with pytest.raises(AuthError):
        extract(recorder)


def test_success_false_on_200_is_not_an_answer():
    with pytest.raises(PlannerError):
        extract(Recorder([(200, {"success": False, "errors": [{"code": 1, "message": "nope"}]}, {})]))


def test_unconfigured_refused_before_sending():
    recorder = Recorder([])
    with pytest.raises(AuthError):
        extract(recorder, api_token="")
    assert recorder.calls == []


@pytest.mark.parametrize(
    "fields,passes",
    [
        ({}, 1),
        ({"a": {"type": "text"}}, 5),
        ({"a": {"type": "text"}, "b": {"type": "number"}}, 9),
        ({"a": {"type": "text"}, "b": {"type": "number"}, "c": {"type": "boolean"}}, 13),
    ],
)
def test_passes_for_is_a_ceiling(fields, passes):
    """Live measurement 2026-12-07: two fields cost nine passes, so the estimate is a ceiling."""
    assert cloudflare.passes_for(fields) == passes

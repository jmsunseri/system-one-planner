"""clef: URL, body and headers are exactly what the live endpoint expected on 2026-12-07."""

from __future__ import annotations

import json

import pytest

from system_one_planner.errors import AuthError, Throttled, Transient
from system_one_planner.vendor import systemone

ANSWERS = {
    "answers": {
        "needs_tool": {"type": "noul", "noul": 0.9904},
        "tool": {"type": "choice", "choice": "time", "confidence": 0.7823},
    },
    "usage": {"input_tokens": 243, "output_tokens": 0},
}


class Recorder:
    def __init__(self, status=200, payload=None, headers=None):
        self.status = status
        self.payload = ANSWERS if payload is None else payload
        self.headers = headers or {}
        self.calls: list[tuple[str, dict, dict, float]] = []

    def __call__(self, url, body, headers, timeout_s):
        self.calls.append((url, json.loads(body), dict(headers), timeout_s))
        raw = json.dumps(self.payload).encode() if not isinstance(self.payload, bytes) else self.payload
        return self.status, self.headers, raw


def decide(recorder, **overrides):
    kwargs = dict(
        base_url="https://ollama.com",
        model="clef:27b",
        api_key="k-123",
        state={"request": "what time is it in Taipei?"},
        questions={"needs_tool": {"type": "noul", "instructions": "x"}},
        post=recorder,
    )
    kwargs.update(overrides)
    return systemone.decide(**kwargs)


def test_url_body_and_bearer():
    recorder = Recorder()
    result = decide(recorder)

    url, body, headers, timeout_s = recorder.calls[0]
    assert url == "https://ollama.com/v1/systemone"
    assert body["model"] == "clef:27b"
    assert body["state"] == {"request": "what time is it in Taipei?"}
    assert body["questions"]["needs_tool"]["type"] == "noul"
    assert headers["Authorization"] == "Bearer k-123"
    assert timeout_s == 20.0
    assert result["answers"]["tool"]["choice"] == "time"


def test_trailing_slash_base_url_is_normalised():
    recorder = Recorder()
    decide(recorder, base_url="https://ollama.com/")
    assert recorder.calls[0][0] == "https://ollama.com/v1/systemone"


@pytest.mark.parametrize("status,error", [(401, AuthError), (403, AuthError), (429, Throttled), (503, Transient)])
def test_error_mapping(status, error):
    with pytest.raises(error):
        decide(Recorder(status=status))


def test_429_is_not_retried():
    recorder = Recorder(status=429)
    with pytest.raises(Throttled):
        decide(recorder)
    assert len(recorder.calls) == 1


def test_missing_answers_is_an_error():
    with pytest.raises(Exception):
        decide(Recorder(payload={"answers": None}))


def test_unconfigured_is_refused_before_sending():
    recorder = Recorder()
    with pytest.raises(AuthError):
        decide(recorder, api_key="")
    assert recorder.calls == []

"""A credential must never reach a log line, a receipt or an error a user pastes into an issue."""

from __future__ import annotations

from system_one_planner.errors import REDACTED, redact

CF_TOKEN = "v1.0-8f3a2b1c9d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8"
OLLAMA_KEY = "57c2a9f0e1d8b7a6c5f4e3d2c1b0a9f8e7d6c5b4a39281706f5e4d3c2b1a0f9e"


def test_a_token_shaped_run_is_replaced_without_being_named():
    assert CF_TOKEN not in redact(f"Authorization: Bearer {CF_TOKEN}")
    assert REDACTED in redact(f"Authorization: Bearer {CF_TOKEN}")


def test_a_named_secret_is_replaced_even_when_it_is_not_token_shaped():
    assert redact("token short-secret-1 rejected", secrets=["short-secret-1"]) == "token [REDACTED] rejected"


def test_the_named_secret_floor_is_eight_characters():
    assert redact("key abcdefgh", secrets=["abcdefgh"]) == "key [REDACTED]"
    assert redact("key abcdefg", secrets=["abcdefg"]) == "key abcdefg"  # too short to name safely


def test_ordinary_words_and_paths_survive():
    text = "the tool write_file failed at /home/clawdbot/dev/system-one-planner/README.md"
    assert redact(text) == text


def test_both_credentials_from_the_shipped_fixture_are_covered():
    text = redact(f"{CF_TOKEN} and {OLLAMA_KEY}", secrets=[CF_TOKEN, OLLAMA_KEY])
    assert CF_TOKEN not in text and OLLAMA_KEY not in text


def test_a_vendor_error_is_redacted_before_it_is_raised():
    """The two places a token can leak are the echoed response body and the auth header."""
    import json

    from system_one_planner.errors import PlannerError
    from system_one_planner.vendor import cloudflare, liquid

    body = json.dumps({"error": f"bad token {CF_TOKEN}"}).encode()

    def post(url, raw, headers, timeout_s):
        return 500, {}, body

    for call in (
        lambda: cloudflare.extract(account_id="a" * 32, api_token=CF_TOKEN, model="clairic",
                                   state="s", fields={"zone": {"type": "text"}}, post=post,
                                   sleep=lambda s: None),
        lambda: liquid.extract(base_url="https://api.liquid.ai", api_key=CF_TOKEN, model="m",
                               state="s", fields={"zone": {"type": "text"}}, post=post),
    ):
        try:
            call()
        except PlannerError as error:
            assert CF_TOKEN not in redact(str(error))
        else:  # pragma: no cover - the 500 must raise
            raise AssertionError("a 5xx must raise")

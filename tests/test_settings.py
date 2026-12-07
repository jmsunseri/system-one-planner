"""Settings: one parse for both blocks, secrets resolved last, defaults matching this machine."""

from __future__ import annotations

from system_one_planner.settings import from_mapping


def secrets(mapping):
    return lambda name: mapping.get(name, "")


def test_defaults_match_the_existing_system_one_entry():
    cfg = from_mapping({}, secrets({"SYSTEM_ONE_API_KEY": "sk-ollama"}))
    assert cfg.decision.base_url == "https://ollama.com"
    assert cfg.decision.model == "clef:27b"
    assert cfg.decision.usd_per_mtok == 0.042
    assert cfg.decision.api_key == "sk-ollama"
    assert cfg.decision.usable


def test_extraction_needs_its_own_credential():
    cfg = from_mapping({"extraction_account_id": "acct-1"}, secrets({"SYSTEM_ONE_API_KEY": "sk"}))
    assert cfg.extraction.api_token == ""
    assert not cfg.extraction.usable


def test_extraction_configured_from_secret():
    cfg = from_mapping(
        {"extraction_account_id": "acct-1"},
        secrets({"SYSTEM_ONE_API_KEY": "sk", "CLOUDFLARE_API_TOKEN": "cf"}),
    )
    assert cfg.extraction.usable
    assert cfg.extraction.model == "clairic"
    assert cfg.extraction.usd_per_mtok == 0.10


def test_explicit_key_wins_over_the_secret():
    cfg = from_mapping({"decision_api_key": "explicit"}, secrets({"SYSTEM_ONE_API_KEY": "sk"}))
    assert cfg.decision.api_key == "explicit"


def test_numbers_are_coerced_and_garbage_falls_back():
    cfg = from_mapping({"max_iterations": "4", "p_null_threshold": "junk"}, secrets({}))
    assert cfg.max_iterations == 4
    assert cfg.p_null_threshold == 0.15


def test_caps_triple_is_in_one_place():
    cfg = from_mapping({"total_cap_usd": 2, "daily_cap_usd": 0.2, "per_call_cap_usd": 0.01}, secrets({}))
    assert cfg.caps == (2.0, 0.2, 0.01)

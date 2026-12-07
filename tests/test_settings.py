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


CREDS = {"cloudflareAccountId": "acct-from-file", "cloudflareToken": "token-from-file"}


def test_credentials_file_supplies_both_halves():
    cfg = from_mapping({}, secrets({"SYSTEM_ONE_API_KEY": "sk"}), CREDS)
    assert cfg.extraction.account_id == "acct-from-file"
    assert cfg.extraction.api_token == "token-from-file"
    assert cfg.extraction.usable


def test_setting_beats_the_credentials_file():
    cfg = from_mapping({"extraction_account_id": "explicit", "extraction_api_token": "explicit-token"},
                       secrets({}), CREDS)
    assert cfg.extraction.account_id == "explicit"
    assert cfg.extraction.api_token == "explicit-token"


def test_environment_beats_the_credentials_file():
    cfg = from_mapping(
        {},
        secrets({"CLOUDFLARE_API_TOKEN": "env-token", "CLOUDFLARE_ACCOUNT_ID": "env-acct"}),
        CREDS,
    )
    assert cfg.extraction.account_id == "env-acct"
    assert cfg.extraction.api_token == "env-token"


def test_read_credentials_tolerates_missing_and_broken_files(tmp_path):
    from system_one_planner.settings import read_credentials

    assert read_credentials(tmp_path / "nope.json") == {}
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert read_credentials(broken) == {}
    good = tmp_path / "good.json"
    good.write_text('{"cloudflareAccountId": "a", "cloudflareToken": "t"}')
    assert read_credentials(good) == {"cloudflareAccountId": "a", "cloudflareToken": "t"}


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

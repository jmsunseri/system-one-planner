"""Caps are checked before the request: 0 blocks everything, -1 means no cap, an exact cap passes."""

from __future__ import annotations

import pytest

from system_one_planner.errors import CapExceeded
from system_one_planner.ledger import Caps, Ledger


def test_zero_per_call_cap_blocks_everything(tmp_path):
    ledger = Ledger(tmp_path / "spend.sqlite")
    with pytest.raises(CapExceeded):
        ledger.check(0.00001, Caps(total=-1, daily=-1, per_call=0))


def test_exact_cap_is_allowed(tmp_path):
    ledger = Ledger(tmp_path / "spend.sqlite")
    ledger.record(0.001, provider="cloudflare", model="clairic")
    ledger.check(0.004, Caps(total=0.005, daily=-1, per_call=-1))


def test_total_cap_is_crossed_by_the_estimate(tmp_path):
    ledger = Ledger(tmp_path / "spend.sqlite")
    ledger.record(0.004)
    with pytest.raises(CapExceeded):
        ledger.check(0.002, Caps(total=0.005, daily=-1, per_call=-1))


def test_daily_cap_applies_to_today_only(tmp_path):
    ledger = Ledger(tmp_path / "spend.sqlite")
    ledger.record(0.4)
    with pytest.raises(CapExceeded):
        ledger.check(0.2, Caps(total=-1, daily=0.5, per_call=-1))


def test_minus_one_is_no_cap(tmp_path):
    ledger = Ledger(tmp_path / "spend.sqlite")
    ledger.record(100.0)
    ledger.check(1.0, Caps(total=-1, daily=-1, per_call=-1))


def test_spend_survives_reopen(tmp_path):
    path = tmp_path / "spend.sqlite"
    Ledger(path).record(0.25, provider="ollama", model="clef:27b")
    total, today = Ledger(path).spent()
    assert total == pytest.approx(0.25)
    assert today == pytest.approx(0.25)

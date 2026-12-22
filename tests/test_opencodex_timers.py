"""Время сброса в OpenCodex приходит в секундах, миллисекундах или ISO."""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtWidgets import QLabel

from aibar.geoblock import GeoBlockGuard
from aibar.polling import poll_all
from aibar.providers import opencodex
from aibar.ui.dashboard import ProviderCard
from aibar.ui.tiles import soonest_countdown


@pytest.mark.parametrize("provider,cli_name", [("Claude", "anthropic"), ("Grok", "xai")])
def test_opencodex_timers_reach_panel_and_widget(monkeypatch, provider, cli_name):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    five = now + timedelta(hours=2)
    week = now + timedelta(days=3, hours=4)
    quota = {"weeklyPercent": 62, "weeklyResetAt": int(week.timestamp() * 1000)}
    if provider == "Claude":
        quota.update(fiveHourPercent=33, fiveHourResetAt=int(five.timestamp() * 1000))
    row = {"id": "test", "provider": cli_name, "active": True, "quota": quota}
    monkeypatch.setattr(opencodex, "_client_command", lambda: ("ocx",))
    monkeypatch.setattr(opencodex, "_read", lambda *args: {"accounts": [row]})
    snap, = poll_all({"providers": [provider]}, GeoBlockGuard(lambda _: 200), {})
    assert snap.source == "OpenCodex"
    card = ProviderCard()
    card.update_snapshot(snap)
    assert sum("↺" in label.text() for label in card.findChildren(QLabel)) == len(snap.windows)
    assert soonest_countdown(snap.windows, now) == ("2ч 0м" if provider == "Claude" else "3д 4ч")
    assert [w.resets_at for w in snap.windows] == ([five, week] if provider == "Claude" else [week])


@pytest.mark.parametrize("value", [1798761600, 1798761600000, "1798761600000",
                                   "1798761600", "2027-01-01T03:00:00+03:00"])
def test_reset_formats_and_extra_windows(value):
    windows = opencodex.quota_windows({
        "shortPercent": 32, "shortResetAt": value,
        "customWindows": [{"label": "Extra", "percent": 41, "resetAt": value}],
    }, codex=True)
    assert [w.resets_at for w in windows] == [datetime(2027, 1, 1, tzinfo=timezone.utc)] * 2


@pytest.mark.parametrize("value", [None, -1, 0, True, {}, "not a date", 10**500, "nan", float("inf")])
def test_unknown_reset_keeps_usage_without_inventing_a_clock(value):
    window, = opencodex.quota_windows({"weeklyPercent": 45, "weeklyResetAt": value})
    assert window.used_percent == 45 and window.resets_at is None


def test_offline_grok_cache_milliseconds(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODEX_HOME", str(tmp_path))
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    rows = {"xai\0one": {"updatedAt": int(time.time()*1000), "weeklyPercent": 45,
                          "weeklyResetAt": 1798761600000}}
    (tmp_path / "provider-account-quota-cache.json").write_text(
        json.dumps({"version": 1, "rows": rows}), encoding="utf-8")
    snap = opencodex.fetch({"Grok"})["Grok"]
    assert snap.windows[0].resets_at == datetime(2027, 1, 1, tzinfo=timezone.utc)

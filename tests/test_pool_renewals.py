"""Оплата дополнительных аккаунтов OpenCodex в настройках и на карточке."""

import json
import os
import time
from datetime import date, datetime, timezone

import pytest
from PySide6.QtWidgets import QDialog, QLabel, QTabWidget

from aibar import config
from aibar.geoblock import GeoBlockGuard
from aibar.polling import poll_all
from aibar.providers import codex_pool, opencodex
from aibar.ui.dashboard import ProviderCard
from aibar.ui.settings import SettingsDialog


POOL = "Codex Пул"
FIRST, SECOND = "account-key-a", "account-key-b"


def rows(*ids):
    return [dict(provider="openai", id=key, label=f"Demo {key[-1]}",
                 active=key == FIRST, quota={"weeklyPercent": 44, "resetCredits": 0})
            for key in ("__main__", *ids)]


@pytest.fixture
def roster(tmp_path, monkeypatch):
    data = rows(FIRST, SECOND)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setenv("OPENCODEX_HOME", str(tmp_path))
    monkeypatch.setattr(opencodex, "_client_command", lambda: ("ocx",))
    monkeypatch.setattr(opencodex, "_read", lambda *args: {"accounts": data})
    return data


def poll(cfg):
    return poll_all(cfg, GeoBlockGuard(lambda _: 200), {})[0]


def edit_two():
    cfg = {"providers": [POOL], "codex_pool_seen": True}
    snap = poll(cfg)
    dialog = SettingsDialog(cfg, pool_accounts=snap.pool_accounts)
    tabs = dialog.findChild(QTabWidget)
    assert POOL in [tabs.tabText(i) for i in range(tabs.count())]
    fields = list(dialog.pool.fields.values())
    assert len(fields) == 2
    for (date_edit, period), text, cycle in zip(fields, ("31.01.2090", "07.05.2091"), ("quarter", "year")):
        date_edit.setText(text)
        assert [period.itemData(i) for i in range(period.count())] == ["month", "quarter", "year"]
        period.setCurrentIndex(period.findData(cycle))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.apply_to(cfg)
    config.save(cfg)
    return config.load()


def test_live_bindings_survive_restart_reorder_and_clear(roster):
    cfg = edit_two()
    data = json.dumps(cfg["codex_pool_renewals"])
    assert FIRST not in data and SECOND not in data and "Demo" not in data
    roster[:] = rows(SECOND, FIRST)
    snap = poll(cfg)
    assert snap.extra["Выбран"] == "Аккаунт 3"
    assert snap.extra["Продление · Аккаунт 2"] == "07.05.2091"
    assert snap.extra["Продление · Аккаунт 3"] == "31.01.2090"
    card = ProviderCard()
    card.update_snapshot(snap)
    for text in ("07.05.2091", "31.01.2090"):
        assert any(text in l.text() for l in card.findChildren(QLabel))
    dialog = SettingsDialog(cfg, pool_accounts=snap.pool_accounts)
    fields = list(dialog.pool.fields.values())
    assert [(d.text(), p.currentData()) for d, p in fields] == [
        ("07.05.2091", "year"), ("31.01.2090", "quarter")]
    fields[0][0].clear()
    dialog.apply_to(cfg)
    snap = poll(cfg)
    assert "Продление · Аккаунт 2" not in snap.extra
    assert snap.extra["Продление · Аккаунт 3"] == "31.01.2090"


def test_offline_pool_and_unavailable_accounts(tmp_path, roster, monkeypatch):
    cfg = edit_two()
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    quotas = {r["id"]: r["quota"] for r in rows(SECOND)}
    (tmp_path / codex_pool.QUOTA_CACHE).write_text(json.dumps({"quotas": quotas}), encoding="utf-8")
    snap = poll(cfg)
    assert snap.source == "Кэш OpenCodex"
    assert snap.extra == {"Продление · Аккаунт 2": "07.05.2091"}
    dialog = SettingsDialog(cfg, pool_accounts=snap.pool_accounts)
    dialog.apply_to(cfg)
    assert len(cfg["codex_pool_renewals"]) == 2
    assert len(codex_pool.discover()) == 1
    (tmp_path / codex_pool.QUOTA_CACHE).unlink()
    assert codex_pool.discover() == []


def test_changed_billing_with_stale_quota_follows_last_good_account_order(roster, monkeypatch):
    cfg = edit_two()
    history = {}
    guard = GeoBlockGuard(lambda _: 200)
    before, = poll_all(cfg, guard, history)
    dialog = SettingsDialog(cfg, pool_accounts=before.pool_accounts)
    fields = list(dialog.pool.fields.values())
    fields[0][0].clear()
    fields[1][0].setText("01.12.2092")
    dialog.apply_to(cfg)
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    stale, = poll_all(cfg, guard, history)
    assert stale.stale and stale.windows == before.windows
    assert stale.pool_accounts == before.pool_accounts
    assert "Продление · Аккаунт 2" not in stale.extra
    assert stale.extra["Продление · Аккаунт 3"] == "01.12.2092"
    assert before.extra["Продление · Аккаунт 2"] == "31.01.2090"


def test_broken_optional_billing_config_does_not_block_other_settings(roster):
    cfg = {"providers": [POOL], "codex_pool_renewals": ["wrong type"]}
    snap = poll(cfg)
    dialog = SettingsDialog(cfg, pool_accounts=snap.pool_accounts)
    dialog.apply_to(cfg)
    assert cfg["codex_pool_renewals"] == {}
    assert snap.windows and not snap.error


def test_new_cache_not_rejected_by_windows_timestamp_precision(tmp_path, roster, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(codex_pool, "datetime", Clock)
    path = tmp_path / codex_pool.QUOTA_CACHE
    path.write_text(json.dumps({"quotas": {FIRST: {"weeklyPercent": 17}}}), encoding="utf-8")
    ns = 1798761600 * 10**9 + 900
    os.utime(path, ns=(ns, ns))
    assert codex_pool.fetch().session_percent == 17
    for delta in (60, -7 * 3600):
        future_or_expired = ns + delta * 10**9
        os.utime(path, ns=(future_or_expired, future_or_expired))
        assert not codex_pool.fetch().windows


def test_same_plan_displays_distinct_hints_without_persisting_email(roster):
    for i, row in enumerate(roster):
        row.update(plan="plus", label="plus", email=f"user{i}@example.org")
    cfg = edit_two()
    accounts = poll(cfg).pool_accounts
    assert accounts[0].hint != accounts[1].hint
    assert "@example.org" not in json.dumps(cfg)


def test_empty_pool_tab_discovery_and_disabled_checkbox(qt_session, roster):
    roster.clear()
    dialog = SettingsDialog({"providers": []})
    dialog.tabs.setCurrentWidget(dialog.pool)
    dialog.show()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not dialog.pool.refresh.isEnabled():
        qt_session[0].processEvents()
        time.sleep(.005)
    assert dialog.pool.refresh.isEnabled()
    assert not dialog.pool.fields and "OpenCodex" in dialog.pool.message.text()
    assert POOL not in dialog.apply_to({})["providers"]
    dialog.close()


def test_invalid_input_blocks_save_cancel_keeps_previous_value(roster):
    cfg = edit_two()
    before = json.dumps(cfg)
    dialog = SettingsDialog(cfg, pool_accounts=poll(cfg).pool_accounts)
    date_field, _ = next(iter(dialog.pool.fields.values()))
    date_field.setText("31.02.2028")
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "дат" in dialog.pool.message.text().lower()
    dialog.reject()
    assert json.dumps(cfg) == before


def test_refresh_lists_unavailable_accounts_without_losing_edits(qt_session, roster):
    app, _ = qt_session
    cfg = {"providers": [POOL]}
    roster[-1]["quota"] = None
    dialog = SettingsDialog(cfg)
    dialog.pool.refresh.click()
    def finish():
        end = time.monotonic() + 4
        while time.monotonic() < end and not dialog.pool.refresh.isEnabled():
            app.processEvents()
            time.sleep(.005)
        assert dialog.pool.refresh.isEnabled()
    finish()
    assert len(dialog.pool.fields) == 2
    date_field, _ = next(iter(dialog.pool.fields.values()))
    date_field.setText("01.01.2099")
    roster[:] = rows(SECOND, FIRST)
    dialog.pool.refresh.click()
    finish()
    assert list(dialog.pool.fields.values())[1][0].text() == "01.01.2099"
    dialog.apply_to(cfg)
    assert poll(cfg).extra["Продление · Аккаунт 3"] == "01.01.2099"


@pytest.mark.parametrize("start,period,today,expected", [
    ("31.01.2026", "month", date(2026, 2, 1), "28.02.2026"),
    ("31.01.2026", "month", date(2026, 3, 1), "31.03.2026"),
    ("31.01.2026", "quarter", date(2026, 2, 1), "30.04.2026"),
    ("29.02.2024", "year", date(2025, 2, 28), "28.02.2025"),
    ("12.12.2026", "month", date(2026, 12, 12), "12.12.2026"),
    ("", "month", date(2026, 3, 1), ""),
    ("wrong", "month", date(2026, 3, 1), ""),
])
def test_pool_cycles(start, period, today, expected):
    from aibar.providers.pool_billing import next_renewal
    assert next_renewal(start, period, today) == expected

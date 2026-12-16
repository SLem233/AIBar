"""Integration regressions. All provider responses are synthetic."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from aibar import config, main
from aibar.geoblock import GeoBlockGuard
from aibar.polling import poll_all
from aibar.providers import claude, codex, copilot, grok, openai_api, opencode, opencodex, zai
from aibar.providers.base import PoolAccount, ProviderSnapshot, RateWindow, grant_count
from aibar.ui import reset_action
from aibar.ui.dashboard import ProviderCard
from aibar.ui.settings import SettingsDialog


def coupon(token, start, end):
    now = datetime.now(timezone.utc)
    return {"tokenId": token, "validityStart": (now + timedelta(days=start)).isoformat(),
            "validityEnd": (now + timedelta(days=end)).isoformat()}


def test_grok_counts_only_live_and_binds_next_coupon(monkeypatch):
    tokens = [coupon("past", -3, -2), coupon("later", 1, 3),
              coupon("first", -1, 1), coupon("second", -1, 3)]
    data = {"accountId": "slot", "remaining": len(tokens), "tokens": tokens}
    monkeypatch.setattr(opencodex, "_read", lambda *_: data)
    monkeypatch.setattr(opencodex, "_client_command", lambda: ("ocx",))
    ticket = opencodex._ticket_summary(("ocx",), "xai", {"id": "slot"}, {})
    assert ticket.count == 2 and ticket.account_ref == "slot"
    assert ticket.target_digest == opencodex.target_digest("first")
    assert opencodex.prepare_grok_reset("slot") == (("ocx",), "first")
    tokens[2]["validityStart"] = "unknown"
    assert opencodex._ticket_summary(("ocx",), "xai", {"id": "slot"}, {}) is None
    assert opencodex.prepare_grok_reset("slot") is None


@pytest.mark.parametrize("provider", ["Grok", "Codex Пул"])
def test_changed_identity_between_display_and_preflight_cannot_dispatch(monkeypatch, provider):
    original = "uai1_" + "a" * 64
    row = {"id": "slot", "upstreamAccountKey": original}
    monkeypatch.setattr(opencodex, "_read", lambda *_: {
        "accountId": "slot", "tokens": [coupon("first", -2, 3)]})
    ticket = opencodex._ticket_summary(("ocx",), "xai" if provider == "Grok" else "openai",
                                      row, {"resetCredits": 1})
    assert ticket.account_ref == "slot" and ticket.target_digest
    assert original not in repr(ticket)
    sent, shown, refreshed = [], [], []
    action = reset_action.ResetAction(None)
    action.refresh_requested.connect(lambda: refreshed.append(True))
    monkeypatch.setattr(reset_action, "_busy", True)
    monkeypatch.setattr(reset_action, "_message",
                        lambda icon, *a, **kw: shown.append(icon) or QMessageBox.Yes)
    monkeypatch.setattr(action, "_run", lambda *a: sent.append(a))
    action._confirm(ticket, (("ocx",), "uai1_" + "b" * 64), provider)
    assert not sent and QMessageBox.Question not in shown
    assert refreshed and not reset_action._busy


@pytest.mark.parametrize("client, row", [
    (("ocx",), {"id": "slot"}),
    (("ocx",), {"id": "slot", "paused": True, "upstreamAccountKey": "uai1_" + "a" * 64}),
    (("ocx.cmd",), {"id": "slot", "upstreamAccountKey": "uai1_" + "a" * 64}),
])
def test_unverified_or_paused_slot_is_display_only(client, row):
    ticket = opencodex._ticket_summary(client, "openai", row, {"resetCredits": 1})
    assert ticket.count == 1 and not ticket.account_ref


@pytest.mark.parametrize("spend", [opencodex.spend_reset, opencodex.spend_grok_reset])
def test_uncertain_transport_result_preserves_operation_not_token(monkeypatch, spend):
    calls = []
    monkeypatch.setattr(opencodex, "_read", lambda *args: calls.append(args) or {})
    result = spend((("ocx",), "do-not-echo"), "slot")
    assert len(calls) == 1 and result["code"] == "unconfirmed"
    assert result["operationId"] == calls[0][-1]
    assert UUID(result["operationId"]).version == 4 and "do-not-echo" not in repr(result)


def test_codex_five_hour_only_and_nested_inventory(monkeypatch):
    window, = opencodex.quota_windows({"fiveHourPercent": 32, "fiveHourResetAt": 1798761600}, codex=True)
    assert window.used_percent == 32 and window.resets_at.timestamp() == 1798761600
    monkeypatch.setattr(codex.requests, "get", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"rate_limit_reset_credits": {"available_count": 3}}))
    assert codex._available_tickets({}, {}) == 3


def test_claude_excludes_held_and_unusable_grants_not_unknown_as_zero():
    program = {"eligible": True, "atLimit": False, "grants": [
        {"usableNow": True, "resetsLeft": 4, "paused": True},
        {"usableNow": True, "resetsLeft": 2, "useRequiresLimit": True},
        {"usableNow": True, "resetsLeft": 1},
    ]}
    assert grant_count(program, cli=True) == 1
    program["atLimit"] = True
    assert grant_count(program, cli=True) == 3
    assert grant_count({"eligible": True, "grants": [{"usable_now": True}]}) is None


def test_zai_fallback_does_not_claim_api_key_inventory():
    card = ProviderCard()
    card.update_snapshot(ProviderSnapshot("Z.ai", source="OpenCodex"))
    assert card.ticket_button.text() == "🎟 ? / ?"
    assert "API-ключу" not in card.ticket_button.toolTip()


def test_zai_new_quota_type_cannot_overwrite_tools(monkeypatch):
    data = {"success": True, "code": 200, "data": {"limits": [
        {"type": "TIME_LIMIT", "percentage": 8},
        {"type": "UNKNOWN", "percentage": 99},
    ]}}
    monkeypatch.setattr(zai.requests, "get", lambda *a, **k: SimpleNamespace(
        status_code=200, content=b"{}", json=lambda: data))
    window, = zai.fetch({"zai_api_key": "test-key-only"}).windows
    assert window.used_percent == 8


def test_dates_survive_initial_failure_and_settings_change_during_pause():
    now = date.today()
    cfg = {"providers": ["Claude"], "claude_renewal_date": now.isoformat()}
    registry = {"Claude": lambda _: ProviderSnapshot("Claude", error="HTTP 500")}
    failed, = poll_all(cfg, GeoBlockGuard(lambda _: 200), {}, registry)
    assert failed.extra["Продление"] == now.strftime("%d.%m.%Y")
    card = ProviderCard()
    card.update_snapshot(failed, renewal_priority=True)
    assert card.footer_rows.count() == 2
    history = {"Claude": ProviderSnapshot("Claude", windows=[RateWindow("5h", 30)],
                                        extra={"Продление": "01.01.2020"})}
    stale, = poll_all(cfg, GeoBlockGuard(lambda _: 200), history, registry)
    assert stale.stale and stale.extra == failed.extra
    cfg["claude_renewal_date"] = (now + timedelta(days=1)).isoformat()
    paused, = poll_all(cfg, GeoBlockGuard(lambda _: 403), history, registry)
    assert paused.paused and paused.extra != stale.extra
    cfg["claude_renewal_date"] = ""
    cleared, = poll_all(cfg, GeoBlockGuard(lambda _: 403), history, registry)
    assert not cleared.extra and history["Claude"].extra == {"Продление": "01.01.2020"}


def test_pool_dates_follow_local_account_bindings_on_pause():
    pool = ProviderSnapshot("Codex Пул", pool_accounts=[PoolAccount("key", "Аккаунт 2")])
    cfg = {"providers": [pool.provider], "codex_pool_renewals": {"key": {"date": "31.01.2090"}}}
    paused, = poll_all(cfg, GeoBlockGuard(lambda _: 403), {pool.provider: pool}, {pool.provider: None})
    assert paused.extra["Продление · Аккаунт 2"] == "31.01.2090" and not pool.extra


def test_many_refreshes_do_not_leave_grid_rows_behind():
    card = ProviderCard()
    snap = ProviderSnapshot("Grok", windows=[RateWindow("5h", 0), RateWindow("weekly", 33)],
                            extra={"Продление": "01.03.2090"})
    for _ in range(20):
        card.update_snapshot(snap)
    assert (card.rows.rowCount(), card.footer_rows.rowCount()) == (2, 1)


def test_bad_renewal_cannot_silently_disable_alerts():
    settings = SettingsDialog({"zai_region": "unknown"})
    assert settings.zai_region.currentData() == "global"
    settings.claude_renewal_date.setText("31.02.2099")
    settings.accept()
    assert settings.result() != QDialog.Accepted and settings.tabs.currentWidget() == settings._billing_page
    settings.claude_renewal_date.setText("28.02.2099")
    settings.accept()
    assert settings.result() == QDialog.Accepted


def test_worker_recovers_after_an_unexpected_failure(monkeypatch):
    poller = main.UsagePoller({"providers": ["Claude"]})
    results = []
    poller.snapshots_ready.connect(results.append)
    monkeypatch.setattr(main.threading.Thread, "start", lambda thread: thread.run())
    monkeypatch.setattr(main, "poll_all", Mock(side_effect=[RuntimeError("private-details"), []]))
    poller.poll()
    poller.poll()
    assert results[0][0].error and "private-details" not in results[0][0].error
    assert results[1] == [] and not poller._busy


def test_no_active_quota_replaces_previous_tray_icon():
    app = Mock()
    main.AIBarApp.on_snapshots(app, [ProviderSnapshot("Claude", error="HTTP 500")])
    app.tray.setIcon.assert_called_once()
    icon = app.tray.setIcon.call_args.args[0].pixmap(64, 64).toImage()
    assert icon.pixelColor(icon.width() // 2, icon.height() // 2).alpha() > 0


def test_bad_config_falls_back_and_failed_save_keeps_previous_file(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    monkeypatch.setenv("OPENCODEX_HOME", str(tmp_path))
    path.write_text("[]")
    assert config.load()["providers"] == config.DEFAULTS["providers"]
    config.save({"claude_billing_day": "bad", "providers": ["Claude", {}, "Claude"],
                 "refresh_seconds": "bad", "widget_geometry": [3, 4, 5, "bad"]})
    original = path.read_bytes()
    cfg = config.load()
    assert cfg["providers"] == ["Claude"] and cfg["widget_geometry"] is None
    assert cfg["refresh_seconds"] == config.DEFAULTS["refresh_seconds"]
    with pytest.raises(TypeError):
        config.save({"invalid": object()})
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


def test_claude_changed_login_does_not_reuse_previous_plan(monkeypatch):
    monkeypatch.setattr(claude, "_profile_cache", None)

    def profile(url, headers, **kwargs):
        tier = "max_5x" if headers["Authorization"] == "first" else "max_20x"
        return SimpleNamespace(status_code=200, json=lambda: {"organization": {"rate_limit_tier": tier}})

    monkeypatch.setattr(claude.requests, "get", profile)
    snap = ProviderSnapshot("Claude")
    claude._apply_profile(snap, {"Authorization": "first"})
    assert snap.plan == "Max 5x"
    claude._apply_profile(snap, {"Authorization": "second"})
    assert snap.plan == "Max 20x"


@pytest.mark.parametrize("usage", [
    {"weeklyUsage": {"usagePercent": 0, "resetInSec": 0}},
    {"rollingUsage": {"usagePercent": 0, "resetInSec": 0}},
])
def test_opencode_zero_usage_and_weekly_only_are_data(monkeypatch, usage):
    monkeypatch.setattr(opencode, "_server_get", lambda *_: json.dumps(usage))
    snap = opencode.fetch({"opencode_workspace": "example", "opencode_cookie": "auth=example"})
    assert snap.session_percent == 0 and snap.windows[0].resets_at is not None


def test_copilot_does_not_report_unknown_remaining_as_exhausted():
    assert copilot._snapshot_window("chat", {"entitlement": 10}, None) is None
    assert copilot._snapshot_window("chat", {"entitlement": 10, "remaining": 0}, None).used_percent == 100


def test_grok_uses_bounded_tail_even_in_a_large_log(tmp_path, monkeypatch):
    log = tmp_path / "unified.jsonl"
    entry = {"msg": "billing: fetched credits config", "ctx": {"config": {"creditUsagePercent": 33}}}
    log.write_text("x" * 300000 + '\n["fetched credits config"]\n' + json.dumps(entry))
    monkeypatch.setattr(type(log), "read_bytes", lambda *_: pytest.fail("unbounded file read"))
    assert grok._latest_credits_from_log(log) == entry["ctx"]


def test_costs_never_report_a_partial_or_repeated_page(monkeypatch):
    calls = []

    def request(*args, **kwargs):
        calls.append(kwargs["params"].get("page"))
        return SimpleNamespace(status_code=200, json=lambda: {"has_more": True, "next_page": "page-two",
                               "data": [{"start_time": 12, "results": [{"amount": {"value": 4}}]}]})

    monkeypatch.setattr(openai_api.requests, "get", request)
    snap = openai_api.fetch({"openai_admin_key": "test-key-not-real"})
    assert calls == [None, "page-two"] and snap.error and not snap.extra

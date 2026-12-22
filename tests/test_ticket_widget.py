from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from aibar.main import UsagePoller
from aibar.providers.base import ProviderSnapshot, ResetTickets
from aibar.ui import dashboard, reset_action
from aibar.ui.widget import DesktopWidget


def test_hover_badge_routes_live_pool_but_never_stale(monkeypatch):
    captured = []
    monkeypatch.setattr(dashboard, "reset_controller", lambda: SimpleNamespace(choose=lambda *args: captured.append(args)))
    widget = DesktopWidget()
    widget.panel.ticket_actions = True
    snapshot = ProviderSnapshot("Codex Пул", reset_tickets=[ResetTickets(2, "Аккаунт 2", "example-acct")])
    widget.update_snapshots([snapshot])
    card = widget.panel._cards[snapshot.provider]
    assert not card.ticket_button.isHidden()
    card.ticket_button.click()
    assert captured == [(snapshot.reset_tickets, snapshot.provider)]
    snapshot.stale = True
    widget.update_snapshots([snapshot])
    assert card.ticket_button.isHidden() and card.tickets.isHidden()


def test_zai_open_help_not_consume_and_unknown_not_zero(monkeypatch):
    opened = []
    monkeypatch.setattr(dashboard.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    card = dashboard.ProviderCard()
    card.update_snapshot(ProviderSnapshot("Z.ai", reset_tickets=[
        ResetTickets(0, "5 часов"), ResetTickets(None, "Неделя"),
    ]))
    assert card.ticket_button.text() == "🎟 0 / ?"
    assert "API-ключу" in card.ticket_button.toolTip()
    card.ticket_button.click()
    assert opened == ["https://zcode.z.ai/en/docs/usage-stats"]


def test_confirmation_cancel_and_already_running_do_not_redeem(monkeypatch):
    action = reset_action.ResetAction(None)
    ready = []
    seen = []
    monkeypatch.setattr(reset_action, "_busy", False)
    monkeypatch.setattr(reset_action, "_BLOCKED", set())
    monkeypatch.setattr(action, "_run", lambda fn, callback, *args: ready.append((fn, callback, args)))
    ticket = ResetTickets(1, "Аккаунт 2", "target-only")

    def confirm(*args, **kwargs):
        seen.append(args)
        action.choose([ticket], "Codex Пул")  # nested Qt modal loop must not open a second action
        return QMessageBox.No

    monkeypatch.setattr(reset_action, "_message", confirm)
    action.choose([ticket], "Codex Пул")
    assert ready[0][2] == ("target-only",)
    ready[0][1]((("ocx",), "a-receipt"))
    assert len(ready) == 1 and seen and "Аккаунт 2" in seen[0][1]


def test_confirmed_reset_repolls_after_inflight_snapshot(monkeypatch):
    poller = UsagePoller({})
    hit, snapshots = [], []
    monkeypatch.setattr(poller, "poll", lambda: hit.append(True))
    poller.snapshots_ready.connect(snapshots.append)
    poller._busy = True
    poller.refresh_after_reset()
    assert not hit
    poller._deliver(0, [1])
    assert hit and not snapshots

"""Выключатель расходования билетов действует независимо от сортировки."""

from types import SimpleNamespace

import pytest

from aibar import config
from aibar.main import AIBarApp
from aibar.providers.base import ProviderSnapshot, ResetTickets
from aibar.ui import dashboard
from aibar.ui.settings import SettingsDialog
from aibar.ui.widget import DesktopWidget


def test_defaults_preserve_read_only_and_separate_controls():
    assert config.DEFAULTS["ticket_actions"] is False
    dialog = SettingsDialog({})
    assert not dialog.ticket_actions.isChecked()
    dialog.ticket_actions.setChecked(True)
    cfg = dialog.apply_to({})
    assert cfg["ticket_actions"] and not cfg["renewal_priority"]
    reopened = SettingsDialog(cfg)
    assert reopened.ticket_actions.isChecked()
    reopened.ticket_actions.setChecked(False)
    reopened.renewal_priority.setChecked(True)
    reopened.apply_to(cfg)
    assert not cfg["ticket_actions"] and cfg["renewal_priority"]


@pytest.mark.parametrize("provider", ["Codex Пул", "Grok"])
def test_toggle_gates_both_panels_even_for_programmatic_click(monkeypatch, provider):
    hits = []
    monkeypatch.setattr(dashboard, "reset_controller", lambda: SimpleNamespace(
        choose=lambda rows, name: hits.append(name)))
    bar = SimpleNamespace(cfg={}, dashboard=dashboard.DashboardWindow(), widget=DesktopWidget())
    snap = ProviderSnapshot(provider, reset_tickets=[ResetTickets(2, "Test", "slot", "digest")])
    for enabled in (False, True, False):
        bar.cfg.update(renewal_priority=True, ticket_actions=enabled)
        AIBarApp._apply_display_options(bar)
        bar.dashboard.update_snapshots([snap])
        bar.widget.update_snapshots([snap])
        hits.clear()
        for panel in (bar.widget.panel, bar.dashboard):
            card = panel._cards[provider]
            assert card.ticket_button.isHidden() == (not enabled)
            assert card.tickets.isHidden() == enabled
            card.ticket_button.click()
        assert hits == ([provider, provider] if enabled else [])

"""The installed version must be visible in the dashboard and hover panel."""

import pytest
from PySide6.QtWidgets import QApplication

from aibar import __version__
from aibar.providers.base import ProviderSnapshot, RateWindow, ResetTickets
from aibar.ui.dashboard import DashboardWindow, ProviderCard
from aibar.ui.widget import DesktopWidget


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def snap():
    return ProviderSnapshot(provider="Claude", windows=[RateWindow("Сессия (5ч)", 10.0)])


def test_dashboard_footer_shows_version(app):
    dashboard = DashboardWindow()
    dashboard.update_snapshots([snap()])
    assert f"v{__version__}" in dashboard.footer.text()


def test_hover_panel_footer_shows_version(app):
    widget = DesktopWidget()
    widget.update_snapshots([snap()])
    assert f"v{__version__}" in widget.panel.footer.text()


def test_dashboard_renders_zero_and_hides_unknown_tickets(app):
    card = ProviderCard()
    snapshot = snap()
    snapshot.reset_tickets = [ResetTickets(0, "Аккаунт 1"), ResetTickets(2, "Аккаунт 2")]
    card.update_snapshot(snapshot)
    assert not card.tickets.isHidden()
    assert card.tickets.text() == "🎟 0 / 2"
    assert "Аккаунт 2: 2" in card.tickets.toolTip()
    snapshot.reset_tickets = []
    card.update_snapshot(snapshot)
    assert card.tickets.isHidden()
